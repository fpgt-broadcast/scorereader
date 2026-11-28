"""Account API (https://api.cloud.scorereaders.com/v1/...), behind a Cognito authorizer (sign-in needs 2FA).

  GET    /v1/bridges                  the account's bridges
  POST   /v1/bridges/claim            {"code": "ABCDE-12345", "name": "Main gym"}  pair a bridge (code on the box)
  PATCH  /v1/bridges/{thing}          {"name": "..."}
  DELETE /v1/bridges/{thing}          release it (someone else can then pair it with the code on the box)
  GET    /v1/tokens                   ScoreReader tokens (never the token itself)
  POST   /v1/tokens                   {"name": "Press box PC", "bridges": ["sb-..."] | "*", "days": 365}
                                      -> the token, shown once
  DELETE /v1/tokens/{id}              revoke
  GET    /v1/audit                    the last 100 things that happened on the account
"""

import json
import os
import re

from boto3.dynamodb.conditions import Key

import common
import relay

CLAIM_LIMIT_PER_HOUR = 10
MAX_TOKENS = 20
MAX_NAME = 60
_NAME_RE = re.compile(r"^[^\x00-\x1f<>]{1,%d}$" % MAX_NAME)


def _resp(status: int, body) -> dict:
    return {"statusCode": status,
            "headers": {"Content-Type": "application/json", "Cache-Control": "no-store",
                        "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
                        "X-Content-Type-Options": "nosniff",
                        "Access-Control-Allow-Origin": os.environ.get("PORTAL_ORIGIN", "https://cloud.scorereaders.com")},
            "body": json.dumps(body, default=lambda o: int(o) if hasattr(o, "as_integer_ratio") else str(o))}


def _err(status, msg):
    return _resp(status, {"error": msg})


def _name(v, default=""):
    v = str(v if v is not None else default).strip()
    return v if not v or _NAME_RE.match(v) else None


def _public_bridge(b: dict) -> dict:
    return {"thing": b["thing"], "name": b.get("name", ""), "online": bool(b.get("online")),
            "last_seen": int(b.get("lastSeen", 0)), "fw": b.get("fw", ""), "status": b.get("status") or {},
            "paired_at": int(b.get("claimedAt", 0))}


def _owned(owner, thing):
    if not common.valid_thing(thing):
        return None
    b = common.table("bridges").get_item(Key={"thing": thing}).get("Item")
    return b if b and b.get("owner") == owner else None


# --------------------------------------------------------------------------- bridges
def list_bridges(owner, _body, _params):
    r = common.table("bridges").query(IndexName="owner-index", KeyConditionExpression=Key("owner").eq(owner))
    return _resp(200, {"bridges": [_public_bridge(b) for b in r.get("Items", [])]})


def claim(owner, body, _params):
    if common.hit_limit(f"claim#{owner}", CLAIM_LIMIT_PER_HOUR, 3600):
        common.metric("ClaimRateLimited")
        common.audit(owner, "claim_rate_limited")
        return _err(429, "Too many pairing attempts. Try again in an hour.")
    name = _name(body.get("name"), "ScoreBridge")
    if name is None:
        return _err(400, "That name has characters that aren't allowed.")
    code = common.normalize_code(body.get("code"))
    if code is None:
        common.metric("ClaimFailed")
        return _err(400, "A pairing code is 10 letters and digits, like ABCDE-12345.")
    t = common.table("bridges")
    r = t.query(IndexName="pair-index", KeyConditionExpression=Key("pairHash").eq(common.pair_hash(code)))
    items = r.get("Items", [])
    if not items:
        common.metric("ClaimFailed")
        common.audit(owner, "claim_failed", reason="unknown code")
        return _err(404, "No ScoreBridge has that pairing code. Check the label on the box.")
    b = items[0]
    if b.get("owner") == owner:
        return _resp(200, {"bridge": _public_bridge(b)})
    try:
        t.update_item(Key={"thing": b["thing"]}, ConditionExpression="attribute_not_exists(#o)",
                      UpdateExpression="SET #o = :o, #n = :n, claimedAt = :t",
                      ExpressionAttributeNames={"#o": "owner", "#n": "name"},
                      ExpressionAttributeValues={":o": owner, ":n": name, ":t": common.now()})
    except t.meta.client.exceptions.ConditionalCheckFailedException:
        common.metric("ClaimFailed")
        common.audit(owner, "claim_failed", reason="already paired", thing=b["thing"])
        return _err(409, "That ScoreBridge is paired to another account. Its owner has to release it first.")
    common.audit(owner, "bridge_paired", thing=b["thing"], name=name)
    b.update(owner=owner, name=name, claimedAt=common.now())
    return _resp(200, {"bridge": _public_bridge(b)})


def rename_bridge(owner, body, params):
    b = _owned(owner, params.get("thing"))
    if not b:
        return _err(404, "Not one of your bridges.")
    name = _name(body.get("name"))
    if not name:
        return _err(400, "Give it a name (up to 60 characters).")
    common.table("bridges").update_item(Key={"thing": b["thing"]}, UpdateExpression="SET #n = :n",
                                        ConditionExpression="#o = :o",
                                        ExpressionAttributeNames={"#n": "name", "#o": "owner"},
                                        ExpressionAttributeValues={":n": name, ":o": owner})
    common.audit(owner, "bridge_renamed", thing=b["thing"], name=name)
    b["name"] = name
    return _resp(200, {"bridge": _public_bridge(b)})


def release_bridge(owner, _body, params):
    b = _owned(owner, params.get("thing"))
    if not b:
        return _err(404, "Not one of your bridges.")
    t = common.table("bridges")
    t.update_item(Key={"thing": b["thing"]}, ConditionExpression="#o = :o", UpdateExpression="REMOVE #o, claimedAt",
                  ExpressionAttributeNames={"#o": "owner"}, ExpressionAttributeValues={":o": owner})
    # close every live ScoreReader connection to it
    for cid in relay.connections_for(b["thing"], fresh=True):
        try:
            relay.apigw().delete_connection(ConnectionId=cid)
        except Exception:
            pass
        common.table("connections").delete_item(Key={"connectionId": cid})
    common.audit(owner, "bridge_released", thing=b["thing"])
    return _resp(200, {"released": b["thing"]})


# --------------------------------------------------------------------------- tokens
def _tokens_of(owner):
    r = common.table("tokens").query(IndexName="owner-index", KeyConditionExpression=Key("owner").eq(owner))
    return [t for t in r.get("Items", []) if not t.get("revoked")]


def list_tokens(owner, _body, _params):
    return _resp(200, {"tokens": [{"id": t["tokenId"], "name": t.get("name", ""), "bridges": t.get("bridges", ["*"]),
                                   "created": int(t.get("createdAt", 0)), "last_used": int(t.get("lastUsed", 0)),
                                   "expires": int(t.get("expiresAt", 0))} for t in _tokens_of(owner)]})


def create_token(owner, body, _params):
    name = _name(body.get("name"))
    if not name:
        return _err(400, "Give the token a name, like the computer it's for.")
    if len(_tokens_of(owner)) >= MAX_TOKENS:
        return _err(409, f"An account can have up to {MAX_TOKENS} tokens. Revoke one you don't use.")
    bridges = body.get("bridges", "*")
    if bridges == "*" or bridges == ["*"]:
        bridges = ["*"]
    elif isinstance(bridges, list) and bridges and all(_owned(owner, b) for b in bridges):
        bridges = sorted(set(bridges))
    else:
        return _err(400, "bridges must be \"*\" or a list of your bridges.")
    try:
        days = int(body.get("days", 365))
    except (TypeError, ValueError):
        return _err(400, "days must be a number")
    if not 1 <= days <= 730:
        return _err(400, "A token can last 1 to 730 days.")
    token = common.new_token()
    h = common.token_hash(token)
    item = {"tokenHash": h, "tokenId": common.token_id(h), "owner": owner, "name": name, "bridges": bridges,
            "scopes": ["relay"], "createdAt": common.now(), "expiresAt": common.now() + days * 86400}
    common.table("tokens").put_item(Item=item, ConditionExpression="attribute_not_exists(tokenHash)")
    common.audit(owner, "token_created", tokenId=item["tokenId"], name=name, bridges=bridges)
    return _resp(201, {"token": token, "id": item["tokenId"], "expires": item["expiresAt"],
                       "note": "Copy it now: it is not shown again."})


def revoke_token(owner, _body, params):
    tid = str(params.get("id") or "")
    for t in _tokens_of(owner):
        if t["tokenId"] == tid:
            common.table("tokens").update_item(Key={"tokenHash": t["tokenHash"]}, UpdateExpression="SET revoked = :t",
                                               ExpressionAttributeValues={":t": common.now()})
            # drop its live connections too
            r = common.table("connections").query(IndexName="token-index",
                                                  KeyConditionExpression=Key("tokenId").eq(tid))
            for c in r.get("Items", []):
                if c.get("owner") != owner:
                    continue
                try:
                    relay.apigw().delete_connection(ConnectionId=c["connectionId"])
                except Exception:
                    pass
                common.table("connections").delete_item(Key={"connectionId": c["connectionId"]})
            common.audit(owner, "token_revoked", tokenId=tid)
            return _resp(200, {"revoked": tid})
    return _err(404, "No such token.")


def audit_log(owner, _body, _params):
    r = common.table("audit").query(KeyConditionExpression=Key("owner").eq(owner), ScanIndexForward=False, Limit=100)
    keep = ("action", "ts", "thing", "name", "tokenId", "reason")
    return _resp(200, {"events": [{k: e[k] for k in keep if k in e} for e in r.get("Items", [])]})


ROUTES = {
    ("GET", "/v1/bridges"): list_bridges,
    ("POST", "/v1/bridges/claim"): claim,
    ("PATCH", "/v1/bridges/{thing}"): rename_bridge,
    ("DELETE", "/v1/bridges/{thing}"): release_bridge,
    ("GET", "/v1/tokens"): list_tokens,
    ("POST", "/v1/tokens"): create_token,
    ("DELETE", "/v1/tokens/{id}"): revoke_token,
    ("GET", "/v1/audit"): audit_log,
}


def handler(event, _ctx=None):
    fn = ROUTES.get((event.get("httpMethod"), event.get("resource")))
    if fn is None:
        return _err(404, "Not found")
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    owner = claims.get("sub")
    if not owner:
        return _err(401, "Sign in first.")
    body = {}
    if event.get("body"):
        if len(event["body"]) > 4096:
            return _err(413, "Request too large")
        try:
            body = json.loads(event["body"])
        except ValueError:
            return _err(400, "Body must be JSON")
        if not isinstance(body, dict):
            return _err(400, "Body must be a JSON object")
    try:
        return fn(owner, body, event.get("pathParameters") or {})
    except Exception as e:
        common.log("api_error", route=event.get("resource"), error=repr(e))
        return _err(500, "Something went wrong. It has been logged.")
