import base64
import json
import struct

import boto3
import pytest

import api
import authorizer
import common
import presence
import provision
import relay

THING = "sb-a8032a123456"
ARN = "arn:aws:execute-api:us-east-1:111111111111:abc123/live/$connect"


def call(method, resource, owner="user-1", body=None, params=None):
    ev = {"httpMethod": method, "resource": resource, "pathParameters": params,
          "requestContext": {"authorizer": {"claims": {"sub": owner}} if owner else {}},
          "body": json.dumps(body) if body is not None else None}
    r = api.handler(ev)
    return r["statusCode"], json.loads(r["body"])


def add_bridge(code="ABCDE-12345", thing=THING, **extra):
    common.table("bridges").put_item(Item={"thing": thing, "pairHash": common.pair_hash(code), **extra})


def ws_auth(token, bridge=THING):
    return authorizer.handler({"headers": {"Authorization": f"Bearer {token}"}, "methodArn": ARN,
                               "queryStringParameters": {"bridge": bridge},
                               "requestContext": {"identity": {"sourceIp": "203.0.113.9"}}})


def effect(p):
    return p["policyDocument"]["Statement"][0]["Effect"]


# --------------------------------------------------------------------------- codes and tokens
def test_pair_codes_normalize():
    c = common.new_pair_code()
    assert len(c) == 11 and c[5] == "-"
    assert common.normalize_code(c.lower()) == c.replace("-", "")
    assert common.normalize_code("abcde 12345") == "ABCDE12345"
    assert common.normalize_code("OBCDE-I2345") == "0BCDE12345"  # O read as 0, I as 1
    assert common.normalize_code("ABCDE-1234") is None
    assert common.normalize_code("ABCDE-1234U") is None  # U isn't in the alphabet


def test_bearer_and_thing():
    assert common.bearer({"authorization": "Bearer  sbc_x "}) == "sbc_x"
    assert common.bearer({"Authorization": "Basic abc"}) == ""
    assert common.valid_thing(THING)
    assert not common.valid_thing("sb-A8032A123456") and not common.valid_thing("sb-123")


# --------------------------------------------------------------------------- pairing
def test_claim_flow(aws):
    add_bridge()
    s, b = call("POST", "/v1/bridges/claim", body={"code": "abcde 12345", "name": "Main gym"})
    assert s == 200 and b["bridge"]["thing"] == THING and b["bridge"]["name"] == "Main gym"
    s, b = call("GET", "/v1/bridges")
    assert [x["thing"] for x in b["bridges"]] == [THING]
    # same account again: fine; another account: refused without saying who owns it
    assert call("POST", "/v1/bridges/claim", body={"code": "ABCDE-12345"})[0] == 200
    s, b = call("POST", "/v1/bridges/claim", owner="user-2", body={"code": "ABCDE-12345"})
    assert s == 409 and "user-1" not in json.dumps(b)
    assert call("GET", "/v1/bridges", owner="user-2")[1]["bridges"] == []
    # release, then the other account can pair it
    assert call("DELETE", "/v1/bridges/{thing}", owner="user-2", params={"thing": THING})[0] == 404
    assert call("DELETE", "/v1/bridges/{thing}", params={"thing": THING})[0] == 200
    assert call("POST", "/v1/bridges/claim", owner="user-2", body={"code": "ABCDE-12345"})[0] == 200
    actions = [e["action"] for e in call("GET", "/v1/audit")[1]["events"]]
    assert actions == ["bridge_released", "bridge_paired"]


def test_claim_unknown_code_and_rate_limit(aws):
    for _ in range(api.CLAIM_LIMIT_PER_HOUR):
        assert call("POST", "/v1/bridges/claim", body={"code": "ZZZZZ-ZZZZZ"})[0] == 404
    s, b = call("POST", "/v1/bridges/claim", body={"code": "ZZZZZ-ZZZZZ"})
    assert s == 429
    assert call("POST", "/v1/bridges/claim", owner="user-2", body={"code": "nonsense"})[0] == 400


def test_api_needs_sign_in_and_json(aws):
    assert call("GET", "/v1/bridges", owner=None)[0] == 401
    assert call("GET", "/v1/nope")[0] == 404
    ev = {"httpMethod": "POST", "resource": "/v1/tokens", "body": "[1]",
          "requestContext": {"authorizer": {"claims": {"sub": "u"}}}}
    assert api.handler(ev)["statusCode"] == 400
    assert call("POST", "/v1/bridges/claim", body={"code": "ABCDE-12345", "name": "<script>"})[0] == 400


def test_rename(aws):
    add_bridge(owner="user-1")
    assert call("PATCH", "/v1/bridges/{thing}", body={"name": "Field house"}, params={"thing": THING})[0] == 200
    assert call("GET", "/v1/bridges")[1]["bridges"][0]["name"] == "Field house"
    assert call("PATCH", "/v1/bridges/{thing}", owner="x", body={"name": "Mine"}, params={"thing": THING})[0] == 404


# --------------------------------------------------------------------------- tokens and the relay authorizer
def make_token(owner="user-1", **body):
    s, b = call("POST", "/v1/tokens", owner=owner, body={"name": "Press box", **body})
    assert s == 201, b
    return b


def test_tokens_are_stored_hashed_and_authorize(aws):
    add_bridge(owner="user-1")
    tok = make_token()
    assert tok["token"].startswith("sbc_") and len(tok["token"]) > 40
    raw = common.table("tokens").scan()["Items"]
    assert tok["token"] not in json.dumps(raw, default=str)  # only the hash is stored
    listed = call("GET", "/v1/tokens")[1]["tokens"]
    assert listed[0]["id"] == tok["id"] and "token" not in listed[0]

    p = ws_auth(tok["token"])
    assert effect(p) == "Allow" and p["context"] == {"owner": "user-1", "bridge": THING, "tokenId": tok["id"]}
    assert effect(ws_auth(tok["token"] + "x")) == "Deny"
    assert effect(ws_auth("nope")) == "Deny"
    assert effect(ws_auth(tok["token"], bridge="sb-000000000001")) == "Deny"  # not paired to this account


def test_token_for_other_accounts_bridge_is_denied(aws):
    add_bridge(owner="user-2")
    tok = make_token(owner="user-1")
    assert effect(ws_auth(tok["token"])) == "Deny"


def test_token_scoped_to_bridges(aws):
    add_bridge(owner="user-1")
    add_bridge(code="BBBBB-22222", thing="sb-a8032a000002", owner="user-1")
    tok = make_token(bridges=["sb-a8032a000002"])
    assert effect(ws_auth(tok["token"], bridge="sb-a8032a000002")) == "Allow"
    assert effect(ws_auth(tok["token"])) == "Deny"
    # can't scope a token to someone else's bridge
    add_bridge(code="CCCCC-33333", thing="sb-a8032a000003", owner="user-2")
    assert call("POST", "/v1/tokens", body={"name": "x", "bridges": ["sb-a8032a000003"]})[0] == 400


def test_revoked_and_expired_tokens(aws, monkeypatch):
    add_bridge(owner="user-1")
    tok = make_token(days=1)
    relay.connect({"requestContext": {"connectionId": "c1", "authorizer": ws_auth(tok["token"])["context"]}})
    assert call("DELETE", "/v1/tokens/{id}", params={"id": tok["id"]})[0] == 200
    assert effect(ws_auth(tok["token"])) == "Deny"
    assert aws.deleted == ["c1"]  # its live connection was closed
    assert call("GET", "/v1/tokens")[1]["tokens"] == []
    tok2 = make_token(days=1)
    monkeypatch.setattr(common, "now", lambda: 10**10)
    assert effect(ws_auth(tok2["token"])) == "Deny"


def test_token_limits(aws):
    assert call("POST", "/v1/tokens", body={"name": "x", "days": 0})[0] == 400
    assert call("POST", "/v1/tokens", body={"name": ""})[0] == 400
    for i in range(api.MAX_TOKENS):
        make_token(name=f"pc{i}")
    assert call("POST", "/v1/tokens", body={"name": "one more"})[0] == 409


# --------------------------------------------------------------------------- relay
def batch(boot, seq, data):
    return base64.b64encode(struct.pack(">2sBBII", b"SB", 1, 0, boot, seq) + data).decode()


def test_relay_fanout(aws):
    add_bridge(owner="user-1")
    tok = make_token()
    ctx = ws_auth(tok["token"])["context"]
    for cid in ("c1", "c2"):
        assert relay.connect({"requestContext": {"connectionId": cid, "authorizer": ctx}})["statusCode"] == 200
    aws.gone.add("c2")
    r = relay.fanout({"thing": THING, "b64": batch(7, 1, b"\x55\xaa\x01")})
    assert r["sent"] == 1
    cid, data = aws.sent[-1]
    msg = json.loads(data)
    assert cid == "c1" and msg["t"] == "raw" and msg["boot"] == 7 and msg["seq"] == 1
    assert base64.b64decode(msg["d"]) == b"\x55\xaa\x01"
    # the gone connection was forgotten
    assert relay.connections_for(THING, fresh=True) == ["c1"]
    # junk is ignored
    assert relay.fanout({"thing": THING, "b64": base64.b64encode(b"hello").decode()})["sent"] == 0
    assert relay.fanout({"thing": "evil", "b64": batch(1, 1, b"x")})["sent"] == 0
    relay.disconnect({"requestContext": {"connectionId": "c1", "authorizer": ctx}})
    assert relay.connections_for(THING, fresh=True) == []


def test_relay_connection_limit_and_hello(aws):
    add_bridge(owner="user-1", online=True, fw="1.2.0")
    ctx = {"owner": "user-1", "bridge": THING, "tokenId": "t"}
    for i in range(relay.MAX_CONNECTIONS_PER_BRIDGE):
        relay.connect({"requestContext": {"connectionId": f"c{i}", "authorizer": ctx}})
    assert relay.connect({"requestContext": {"connectionId": "cx", "authorizer": ctx}})["statusCode"] == 429
    assert relay.connect({"requestContext": {"connectionId": "cy", "authorizer": {}}})["statusCode"] == 403
    relay.default({"requestContext": {"connectionId": "c0", "authorizer": ctx}, "body": '{"t":"hello"}'})
    hello = json.loads(aws.sent[-1][1])
    assert hello == {"t": "hello", "bridge": THING, "online": True, "fw": "1.2.0", "last_seen": 0}
    relay.default({"requestContext": {"connectionId": "c0", "authorizer": ctx}, "body": "garbage"})
    assert json.loads(aws.sent[-1][1]) == {"t": "pong"}


def test_release_closes_connections(aws):
    add_bridge(owner="user-1")
    relay.connect({"requestContext": {"connectionId": "c1",
                                      "authorizer": {"owner": "user-1", "bridge": THING, "tokenId": "t"}}})
    assert call("DELETE", "/v1/bridges/{thing}", params={"thing": THING})[0] == 200
    assert aws.deleted == ["c1"] and relay.connections_for(THING, fresh=True) == []


# --------------------------------------------------------------------------- presence
def test_presence_and_status(aws):
    add_bridge(owner="user-1")
    relay.connect({"requestContext": {"connectionId": "c1",
                                      "authorizer": {"owner": "user-1", "bridge": THING, "tokenId": "t"}}})
    presence.lifecycle({"clientId": THING, "eventType": "connected", "ipAddress": "198.51.100.4"})
    b = common.table("bridges").get_item(Key={"thing": THING})["Item"]
    assert b["online"] is True and b["lastIp"] == "198.51.100.4"
    assert json.loads(aws.sent[-1][1]) == {"t": "bridge", "online": True}
    presence.status({"thing": THING, "fw": "1.2.0", "bytes_per_sec": 960, "evil": "x" * 9999, "input": "y" * 99})
    b = common.table("bridges").get_item(Key={"thing": THING})["Item"]
    assert b["fw"] == "1.2.0" and b["status"]["bytes_per_sec"] == 960 and "evil" not in b["status"]
    assert len(b["status"]["input"]) == 40
    # unknown devices don't create rows
    presence.lifecycle({"clientId": "sb-000000000009", "eventType": "connected"})
    presence.status({"thing": "sb-000000000009", "fw": "x"})
    assert common.table("bridges").get_item(Key={"thing": "sb-000000000009"}).get("Item") is None


# --------------------------------------------------------------------------- provisioning
@pytest.fixture
def iot_setup(aws, monkeypatch):
    iot = boto3.client("iot")
    iot.create_thing_type(thingTypeName="ScoreBridge")
    iot.create_policy(policyName="sb-device", policyDocument=json.dumps(
        {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "iot:Connect", "Resource": "*"}]}))
    monkeypatch.setenv("THING_TYPE", "ScoreBridge")
    monkeypatch.setenv("DEVICE_POLICY", "sb-device")
    monkeypatch.setenv("DEVICE_ENDPOINT", "devices.cloud.scorereaders.com")
    return iot


def make_csr(cn=THING):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    csr = x509.CertificateSigningRequestBuilder().subject_name(
        x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])).sign(key, hashes.SHA256())
    return csr.public_bytes(serialization.Encoding.PEM).decode()


def test_provision(iot_setup):
    out = provision.handler({"mac": "A8:03:2A:12:34:56", "csr": make_csr(), "fw": "1.2.0"})
    assert out["thing"] == THING and "BEGIN CERTIFICATE" in out["certificate"]
    assert out["endpoint"] == "devices.cloud.scorereaders.com" and common.normalize_code(out["pair_code"])
    principals = iot_setup.list_thing_principals(thingName=THING)["principals"]
    assert len(principals) == 1
    # the code on the label pairs it
    assert call("POST", "/v1/bridges/claim", body={"code": out["pair_code"]})[0] == 200
    # a second run is refused unless replace, which revokes the old cert and keeps owner + code
    assert "error" in provision.handler({"mac": "a8032a123456", "csr": make_csr()})
    again = provision.handler({"mac": "a8032a123456", "csr": make_csr(), "replace": True})
    assert again["replaced"] == 1 and "pair_code" not in again
    old = principals[0].rsplit("/", 1)[-1]
    assert iot_setup.describe_certificate(certificateId=old)["certificateDescription"]["status"] == "REVOKED"
    assert call("GET", "/v1/bridges")[1]["bridges"][0]["thing"] == THING
    assert provision.handler({"mac": "zz", "csr": make_csr()}) == {"error": "bad MAC address"}
    assert provision.handler({"mac": "a8032a000001", "csr": "nope"}) == {"error": "bad CSR"}
