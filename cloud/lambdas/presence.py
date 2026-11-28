"""Bridge on line / off line (IoT lifecycle events) and its periodic status (sb/<thing>/status)."""

import relay
import common

STATUS_KEYS = {"fw": str, "input": str, "baud": int, "bytes_per_sec": int, "last_byte_ms": int, "uptime_s": int,
               "net": str, "dropped": int}


def lifecycle(event, _ctx=None):
    """event: the IoT Core presence event ($aws/events/presence/connected|disconnected/<clientId>)."""
    thing = str(event.get("clientId") or "")
    kind = event.get("eventType")
    if not common.valid_thing(thing) or kind not in ("connected", "disconnected"):
        return
    online = kind == "connected"
    reason = event.get("disconnectReason") or ""
    if reason == "DUPLICATE_CLIENT_ID":
        # two devices with the same identity: a cloned certificate, or a bridge restarting very fast
        common.metric("DuplicateClientId")
        common.log("duplicate_client_id", thing=thing, ip=event.get("ipAddress"))
    t = common.table("bridges")
    try:
        t.update_item(Key={"thing": thing}, ConditionExpression="attribute_exists(thing)",
                      UpdateExpression="SET #on = :o, lastSeen = :n, lastIp = :ip, lastReason = :r",
                      ExpressionAttributeNames={"#on": "online"},
                      ExpressionAttributeValues={":o": online, ":n": common.now(),
                                                 ":ip": event.get("ipAddress", ""), ":r": reason})
    except t.meta.client.exceptions.ConditionalCheckFailedException:
        common.log("unknown_thing_presence", thing=thing)
        return
    relay.broadcast(thing, {"t": "bridge", "online": online})


def status(event, _ctx=None):
    """event (IoT rule): the bridge's status JSON plus "thing": topic(2). Only known keys are stored."""
    thing = str(event.get("thing") or "")
    if not common.valid_thing(thing):
        return
    clean = {}
    for k, typ in STATUS_KEYS.items():
        v = event.get(k)
        if v is None:
            continue
        try:
            clean[k] = typ(v)[:40] if typ is str else max(0, min(int(v), 2**40))
        except (TypeError, ValueError):
            continue
    t = common.table("bridges")
    try:
        t.update_item(Key={"thing": thing}, ConditionExpression="attribute_exists(thing)",
                      UpdateExpression="SET #s = :s, fw = :fw, lastSeen = :n, #on = :t",
                      ExpressionAttributeNames={"#s": "status", "#on": "online"},
                      ExpressionAttributeValues={":s": clean, ":fw": clean.get("fw", ""), ":n": common.now(),
                                                 ":t": True})
    except t.meta.client.exceptions.ConditionalCheckFailedException:
        common.log("unknown_thing_status", thing=thing)
