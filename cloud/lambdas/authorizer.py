"""WebSocket $connect authorizer for the relay (wss://relay.cloud.scorereaders.com/?bridge=sb-xxxxxxxxxxxx).

ScoreReader sends `Authorization: Bearer sbc_...`. The connection is allowed only when the token exists, isn't
revoked or expired, has the relay scope, lists this bridge (or all of the owner's bridges), and the bridge is
paired to the same account as the token. Every refusal is logged and counted (alarm: RelayAuthDenied).
"""

import common


def _deny(reason: str, event: dict):
    common.log("relay_auth_denied", reason=reason, ip=_ip(event))
    common.metric("RelayAuthDenied")
    return _policy("anonymous", "Deny", event["methodArn"], {})


def _ip(event):
    return ((event.get("requestContext") or {}).get("identity") or {}).get("sourceIp")


def _policy(principal, effect, arn, context):
    return {"principalId": principal,
            "policyDocument": {"Version": "2012-10-17",
                               "Statement": [{"Action": "execute-api:Invoke", "Effect": effect, "Resource": arn}]},
            "context": context}


def handler(event, _ctx=None):
    token = common.bearer(event.get("headers"))
    bridge = ((event.get("queryStringParameters") or {}).get("bridge") or "").strip().lower()
    if not token.startswith(common.TOKEN_PREFIX) or len(token) > 100:
        return _deny("no token", event)
    if not common.valid_thing(bridge):
        return _deny("bad bridge id", event)
    h = common.token_hash(token)
    tok = common.table("tokens").get_item(Key={"tokenHash": h}).get("Item")
    if not tok or tok.get("revoked"):
        return _deny("unknown or revoked token", event)
    if tok.get("expiresAt") and int(tok["expiresAt"]) < common.now():
        return _deny("expired token", event)
    if "relay" not in (tok.get("scopes") or ["relay"]):
        return _deny("token has no relay scope", event)
    allowed = tok.get("bridges") or ["*"]
    if "*" not in allowed and bridge not in allowed:
        return _deny("token not valid for this bridge", event)
    br = common.table("bridges").get_item(Key={"thing": bridge}).get("Item")
    if not br or br.get("owner") != tok["owner"]:
        return _deny("bridge not paired to this account", event)
    try:
        common.table("tokens").update_item(Key={"tokenHash": h}, UpdateExpression="SET lastUsed = :n",
                                           ExpressionAttributeValues={":n": common.now()})
    except Exception as e:
        common.log("token_touch_failed", error=str(e))
    common.log("relay_auth_ok", owner=tok["owner"], bridge=bridge, tokenId=tok.get("tokenId"), ip=_ip(event))
    return _policy(tok["owner"], "Allow", event["methodArn"],
                   {"owner": tok["owner"], "bridge": bridge, "tokenId": tok.get("tokenId", "")})
