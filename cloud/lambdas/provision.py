"""Factory provisioning (invoked by cloud/tools/provision_bridge.py with the factory IAM role, never from the web).

Input:  {"mac": "A8:03:2A:12:34:56", "csr": "-----BEGIN CERTIFICATE REQUEST-----...", "fw": "1.2.0",
         "replace": false, "new_code": false}
Output: {"thing": "sb-a8032a123456", "certificate": "<PEM>", "endpoint": "devices.cloud.scorereaders.com",
         "pair_code": "ABCDE-12345" (only when a new code was made), "replaced": n}

The private key was made on the bridge and never leaves it: AWS signs the bridge's CSR. A bridge that is already
provisioned is refused unless replace=true (a re-flashed board): its old certificates are then revoked, and its
owner and pairing code stay unless new_code=true.
"""

import os
import re

import boto3

import common

_MAC_RE = re.compile(r"^[0-9a-f]{12}$")
_iot = None


def iot():
    global _iot
    if _iot is None:
        _iot = boto3.client("iot")
    return _iot


def reset_clients():
    global _iot
    _iot = None


def endpoint() -> str:
    return os.environ.get("DEVICE_ENDPOINT") or iot().describe_endpoint(endpointType="iot:Data-ATS")["endpointAddress"]


def handler(event, _ctx=None):
    mac = re.sub(r"[^0-9a-f]", "", str(event.get("mac") or "").lower())
    csr = str(event.get("csr") or "")
    if not _MAC_RE.match(mac) or mac in ("000000000000", "ffffffffffff"):
        return {"error": "bad MAC address"}
    if "BEGIN CERTIFICATE REQUEST" not in csr or len(csr) > 4000:
        return {"error": "bad CSR"}
    thing = common.THING_PREFIX + mac
    replace, new_code = bool(event.get("replace")), bool(event.get("new_code"))
    c = iot()

    exists = True
    try:
        c.describe_thing(thingName=thing)
    except c.exceptions.ResourceNotFoundException:
        exists = False
    revoked = 0
    if exists:
        principals = c.list_thing_principals(thingName=thing).get("principals", [])
        if principals and not replace:
            return {"error": f"{thing} is already provisioned (pass replace to give it a new certificate)"}
        for arn in principals:
            c.detach_thing_principal(thingName=thing, principal=arn)
            cert_id = arn.rsplit("/", 1)[-1]
            c.detach_policy(policyName=os.environ["DEVICE_POLICY"], target=arn)
            c.update_certificate(certificateId=cert_id, newStatus="REVOKED")
            revoked += 1
    else:
        c.create_thing(thingName=thing, thingTypeName=os.environ["THING_TYPE"],
                       attributePayload={"attributes": {"mac": mac, "fw": str(event.get("fw") or "")[:20]}})

    cert = c.create_certificate_from_csr(certificateSigningRequest=csr, setAsActive=True)
    c.attach_policy(policyName=os.environ["DEVICE_POLICY"], target=cert["certificateArn"])
    c.attach_thing_principal(thingName=thing, principal=cert["certificateArn"])

    t = common.table("bridges")
    item = t.get_item(Key={"thing": thing}).get("Item")
    code = None
    if item is None or new_code or not item.get("pairHash"):
        code = common.new_pair_code()
        if item is None:
            t.put_item(Item={"thing": thing, "mac": mac, "pairHash": common.pair_hash(code),
                             "createdAt": common.now(), "fw": str(event.get("fw") or "")[:20], "online": False})
        else:
            t.update_item(Key={"thing": thing}, UpdateExpression="SET pairHash = :h",
                          ExpressionAttributeValues={":h": common.pair_hash(code)})
    common.audit("factory", "bridge_provisioned", thing=thing, certificateId=cert["certificateId"],
                 replaced=revoked or None, newCode=bool(code))
    out = {"thing": thing, "certificate": cert["certificatePem"], "endpoint": endpoint(), "replaced": revoked}
    if code:
        out["pair_code"] = code
    return out
