"""The live relay: ScoreBridge -> AWS IoT Core -> (IoT rule) -> fanout() -> API Gateway WebSocket -> ScoreReader.

Wire format to ScoreReader (JSON text frames, so nothing depends on API Gateway's binary handling):
  {"t":"raw","boot":<u32>,"seq":<u32>,"d":"<base64 console bytes>"}   console data, in the bridge's order
  {"t":"hello","bridge":"sb-...","online":true,"fw":"1.2.0","last_seen":<unix>}   answer to {"t":"hello"}
  {"t":"pong"}                                                          answer to {"t":"ping"}
  {"t":"bridge","online":false}                                         the bridge went off line / came back

The bridge's MQTT payload is a 12-byte header (b"SB", version 1, flags, boot id u32, sequence u32, big endian)
followed by the raw console bytes. IoT rules invoke Lambda asynchronously, so two batches can arrive out of order;
ScoreReader drops a batch whose seq is not newer than the last one for the same boot (the decoders resync).
"""

import base64
import json
import os
import struct
import time

import boto3

import common

HEADER = struct.Struct(">2sBBII")
MAX_CONNECTIONS_PER_BRIDGE = 10
CONNECTION_TTL_S = 3 * 3600  # API Gateway closes WebSocket connections after 2 hours anyway

_apigw = None
_conn_cache: dict[str, tuple[float, list[str]]] = {}
CACHE_S = 2.0


def apigw():
    global _apigw
    if _apigw is None:
        _apigw = boto3.client("apigatewaymanagementapi", endpoint_url=os.environ["WS_ENDPOINT"])
    return _apigw


def reset_clients():
    global _apigw
    _apigw = None
    _conn_cache.clear()


def parse_payload(payload: bytes):
    """-> (boot, seq, data) or None when it isn't a ScoreBridge batch."""
    if len(payload) < HEADER.size:
        return None
    magic, version, _flags, boot, seq = HEADER.unpack_from(payload)
    if magic != b"SB" or version != 1:
        return None
    return boot, seq, payload[HEADER.size:]


def connections_for(bridge: str, fresh: bool = False) -> list[str]:
    hit = _conn_cache.get(bridge)
    if hit and not fresh and time.time() - hit[0] < CACHE_S:
        return hit[1]
    t = common.table("connections")
    ids, kw = [], {"IndexName": "bridge-index", "KeyConditionExpression": "bridge = :b",
                   "ExpressionAttributeValues": {":b": bridge}}
    while True:
        r = t.query(**kw)
        ids += [i["connectionId"] for i in r.get("Items", [])]
        if "LastEvaluatedKey" not in r:
            break
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    _conn_cache[bridge] = (time.time(), ids)
    return ids


def send(connection_id: str, msg: dict) -> bool:
    """False when the connection is gone (and forgets it)."""
    try:
        apigw().post_to_connection(ConnectionId=connection_id, Data=json.dumps(msg, separators=(",", ":")).encode())
        return True
    except apigw().exceptions.GoneException:
        common.table("connections").delete_item(Key={"connectionId": connection_id})
        for b, (ts, ids) in list(_conn_cache.items()):
            if connection_id in ids:
                _conn_cache[b] = (ts, [i for i in ids if i != connection_id])
        return False


def broadcast(bridge: str, msg: dict) -> int:
    return sum(send(c, msg) for c in connections_for(bridge))


# --------------------------------------------------------------------------- IoT rule: sb/+/raw
def fanout(event, _ctx=None):
    """event (from the IoT rule): {"b64": base64 of the MQTT payload, "thing": topic(2)}."""
    thing = str(event.get("thing") or "")
    if not common.valid_thing(thing):
        return {"sent": 0}
    try:
        payload = base64.b64decode(event.get("b64") or "", validate=True)
    except ValueError:
        return {"sent": 0}
    parsed = parse_payload(payload)
    if parsed is None:
        common.log("bad_batch", thing=thing, size=len(payload))
        return {"sent": 0}
    boot, seq, data = parsed
    if not data:
        return {"sent": 0}
    msg = {"t": "raw", "boot": boot, "seq": seq, "d": base64.b64encode(data).decode()}
    return {"sent": broadcast(thing, msg)}


# --------------------------------------------------------------------------- WebSocket routes
def _ctx_of(event):
    rc = event.get("requestContext") or {}
    return rc.get("connectionId"), rc.get("authorizer") or {}


def connect(event, _ctx=None):
    cid, auth = _ctx_of(event)
    bridge, owner = auth.get("bridge"), auth.get("owner")
    if not cid or not bridge or not owner:
        return {"statusCode": 403}
    if len(connections_for(bridge, fresh=True)) >= MAX_CONNECTIONS_PER_BRIDGE:
        common.log("relay_too_many", bridge=bridge, owner=owner)
        return {"statusCode": 429}
    common.table("connections").put_item(Item={
        "connectionId": cid, "bridge": bridge, "owner": owner, "tokenId": auth.get("tokenId", ""),
        "connectedAt": common.now(), "ttl": common.now() + CONNECTION_TTL_S,
        "ip": ((event.get("requestContext") or {}).get("identity") or {}).get("sourceIp", "")})
    _conn_cache.pop(bridge, None)
    common.log("relay_connect", bridge=bridge, owner=owner, connectionId=cid)
    return {"statusCode": 200}


def disconnect(event, _ctx=None):
    cid, auth = _ctx_of(event)
    if cid:
        common.table("connections").delete_item(Key={"connectionId": cid})
        _conn_cache.pop(auth.get("bridge"), None)
    return {"statusCode": 200}


def default(event, _ctx=None):
    """Messages from ScoreReader: {"t":"ping"} keeps the connection open, {"t":"hello"} asks for the bridge state."""
    cid, auth = _ctx_of(event)
    try:
        msg = json.loads(event.get("body") or "{}")
    except ValueError:
        msg = {}
    kind = msg.get("t") if isinstance(msg, dict) else None
    if kind == "hello":
        br = common.table("bridges").get_item(Key={"thing": auth.get("bridge", "")}).get("Item") or {}
        send(cid, {"t": "hello", "bridge": auth.get("bridge"), "online": bool(br.get("online")),
                   "fw": br.get("fw", ""), "last_seen": int(br.get("lastSeen", 0))})
    else:
        send(cid, {"t": "pong"})
    return {"statusCode": 200}
