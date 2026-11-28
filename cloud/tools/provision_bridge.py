#!/usr/bin/env python3
"""Give a new ScoreBridge its cloud identity, over USB. Run once per box, on the bench, after flashing firmware 1.2+.

    python cloud/tools/provision_bridge.py --port COM7            (Windows)
    python cloud/tools/provision_bridge.py --port /dev/ttyUSB0    (Mac/Linux)

What happens:
  1. The bridge makes its own private key (it never leaves the box) and sends a certificate request (CSR).
  2. The cloud's provisioning function (AWS credentials with the ScoreBridgeFactory policy) registers the bridge
     as an IoT thing "sb-<MAC>", signs the CSR, and makes a pairing code.
  3. The signed certificate and the device endpoint go back to the bridge, which connects to the cloud.
  4. The pairing code is printed: put it on the label on the box. The cloud only keeps a hash of it.

Needs: pip install boto3 pyserial cryptography, and AWS credentials (aws configure --profile scorebridge-factory).
Options: --replace (re-flashed board: new certificate, keeps its owner and code), --new-code, --profile, --region.
"""

import argparse
import base64
import csv
import datetime
import json
import os
import secrets
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))  # bridgecfg.py lives in the repo root

import bridgecfg  # noqa: E402


def pem_to_der_b64(pem: str) -> str:
    body = "".join(l.strip() for l in pem.strip().splitlines() if l and not l.startswith("-----"))
    base64.b64decode(body, validate=True)  # must be valid base64
    return body


def same_public_key(csr_pem: str, cert_pem: str) -> bool:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    fmt = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    a = x509.load_pem_x509_csr(csr_pem.encode()).public_key().public_bytes(*fmt)
    b = x509.load_pem_x509_certificate(cert_pem.encode()).public_key().public_bytes(*fmt)
    return a == b


def usb(port, cmd, timeout=6.0):
    return bridgecfg.usb_request(port, ("\n@SB " + cmd + "\n").encode("ascii"), timeout=timeout)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True, help="the ScoreBridge's USB serial port")
    ap.add_argument("--function", default="", help="provisioning Lambda name (stack output ProvisionFunction)")
    ap.add_argument("--profile", default=os.environ.get("AWS_PROFILE", ""))
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    ap.add_argument("--replace", action="store_true", help="already provisioned: give it a new certificate")
    ap.add_argument("--new-code", action="store_true", help="also make a new pairing code (old label stops working)")
    ap.add_argument("--labels", default="scorebridge-labels.csv",
                    help="CSV to append thing / MAC / pairing code to (keep it private: the codes pair boxes)")
    a = ap.parse_args(argv)

    import boto3

    session = boto3.Session(profile_name=a.profile or None, region_name=a.region)
    fn = a.function
    if not fn:
        outs = session.client("cloudformation").describe_stacks(StackName="ScoreBridgeCloud")["Stacks"][0]["Outputs"]
        fn = next(o["OutputValue"] for o in outs if o["OutputKey"] == "ProvisionFunction")

    info = usb(a.port, "GET")
    net = info.get("network") or {}
    mac, fw = net.get("mac", ""), net.get("version", "")
    if not mac:
        sys.exit("The bridge didn't report its MAC address. Is it running firmware 1.2 or newer?")
    thing = "sb-" + mac.replace(":", "").lower()
    print(f"ScoreBridge {mac} (firmware {fw}) -> {thing}")
    if (info.get("cloud") or {}).get("provisioned") and not a.replace:
        sys.exit("This bridge already has a cloud certificate. Use --replace to give it a new one.")

    # the request id makes a resent command (bridgecfg resends every 1.5 s) return the same CSR, not a new key
    csr = usb(a.port, f"CSR thing={thing} id={secrets.token_hex(4)}", timeout=15).get("csr", "")
    if "BEGIN CERTIFICATE REQUEST" not in csr:
        sys.exit("The bridge didn't return a certificate request.")

    res = session.client("lambda").invoke(FunctionName=fn, Payload=json.dumps(
        {"mac": mac, "csr": csr, "fw": fw, "replace": a.replace, "new_code": a.new_code}).encode())
    out = json.loads(res["Payload"].read())
    if res.get("FunctionError") or out.get("error"):
        sys.exit(f"The cloud refused: {out.get('error') or out}")
    if out["thing"] != thing:
        sys.exit(f"The cloud named it {out['thing']}, expected {thing}. Stopping.")
    if not same_public_key(csr, out["certificate"]):
        sys.exit("The certificate doesn't match the bridge's key. Stopping (nothing was installed).")

    usb(a.port, "CERT " + pem_to_der_b64(out["certificate"]), timeout=10)
    usb(a.port, f"CLOUD on=1 ep={out['endpoint']}")
    print(f"Installed. The bridge now connects to {out['endpoint']}.")

    code = out.get("pair_code")
    if code:
        new = not os.path.exists(a.labels)
        fd = os.open(a.labels, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["thing", "mac", "pair_code", "provisioned"])
            w.writerow([thing, mac, code, datetime.datetime.now().isoformat(timespec="seconds")])
        print(f"\n  Pairing code for the label:  {code}\n  (also saved to {a.labels})")
    else:
        print("Pairing code unchanged (the label on the box still works).")


if __name__ == "__main__":
    main()
