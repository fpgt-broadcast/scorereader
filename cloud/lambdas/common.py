"""Shared helpers for the ScoreBridge Cloud Lambdas: tables, tokens, pairing codes, audit log, metrics.

Everything secret is stored only as a hash: ScoreReader tokens as SHA-256 (they are 256-bit random, so a plain
hash is enough), pairing codes as HMAC-SHA256 with a pepper kept in Secrets Manager (they are only 50 bits, so
a leaked table must not be enough to brute-force them offline).
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

import boto3

# Crockford base32: no I, L, O or U, so a code read off a label can't be mistaken
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LEN = 10  # 50 bits
TOKEN_PREFIX = "sbc_"
THING_PREFIX = "sb-"
METRIC_NS = "ScoreBridgeCloud"

_ddb = None
_pepper = None


def ddb():
    global _ddb
    if _ddb is None:
        _ddb = boto3.resource("dynamodb")
    return _ddb


def table(name: str):
    """name: bridges | tokens | connections | audit | limits (env TABLE_<NAME>)."""
    return ddb().Table(os.environ[f"TABLE_{name.upper()}"])


def reset_clients():
    """For tests: forget cached boto3 clients and the pepper."""
    global _ddb, _pepper
    _ddb = None
    _pepper = None


def now() -> int:
    return int(time.time())


def pepper() -> bytes:
    global _pepper
    if _pepper is None:
        sm = boto3.client("secretsmanager")
        _pepper = sm.get_secret_value(SecretId=os.environ["PEPPER_SECRET_ARN"])["SecretString"].encode()
    return _pepper


# --------------------------------------------------------------------------- pairing codes
def new_pair_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
    return f"{raw[:5]}-{raw[5:]}"


def normalize_code(code: str) -> str | None:
    """'abcde-12345', 'ABCDE 12345', 'ABCDEI2345' (I read as 1) -> 'ABCDE12345'; None if it can't be a code."""
    s = "".join(ch for ch in str(code or "").upper() if ch not in " -_")
    s = s.translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))
    if len(s) != CODE_LEN or any(ch not in CODE_ALPHABET for ch in s):
        return None
    return s


def pair_hash(code: str) -> str:
    norm = normalize_code(code)
    if norm is None:
        raise ValueError("not a pairing code")
    return hmac.new(pepper(), norm.encode(), hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- ScoreReader tokens
def new_token() -> str:
    return TOKEN_PREFIX + base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_id(hash_hex: str) -> str:
    """Short public id shown in the token list (not enough to use the token)."""
    return hash_hex[:12]


def bearer(headers: dict | None) -> str:
    for k, v in (headers or {}).items():
        if k.lower() == "authorization" and isinstance(v, str):
            parts = v.strip().split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                return parts[1].strip()
    return ""


def valid_thing(thing: str) -> bool:
    return (isinstance(thing, str) and thing.startswith(THING_PREFIX) and len(thing) == len(THING_PREFIX) + 12
            and all(c in "0123456789abcdef" for c in thing[len(THING_PREFIX):]))


# --------------------------------------------------------------------------- rate limits
def hit_limit(key: str, limit: int, window_s: int) -> bool:
    """Count one attempt against `key` in the current window. True when the limit is already used up."""
    bucket = now() // window_s
    t = table("limits")
    try:
        t.update_item(
            Key={"key": f"{key}#{bucket}"},
            UpdateExpression="ADD #c :one SET #ttl = :ttl",
            ConditionExpression="attribute_not_exists(#c) OR #c < :limit",
            ExpressionAttributeNames={"#c": "count", "#ttl": "ttl"},
            ExpressionAttributeValues={":one": 1, ":limit": limit, ":ttl": (bucket + 2) * window_s},
        )
        return False
    except t.meta.client.exceptions.ConditionalCheckFailedException:
        return True


# --------------------------------------------------------------------------- audit log and metrics
def audit(owner: str, action: str, **detail):
    """A line in the owner's audit history (kept 400 days) and in CloudWatch Logs."""
    ts = time.time()
    item = {"owner": owner or "-", "sk": f"{ts:017.6f}#{secrets.token_hex(3)}", "action": action,
            "ts": int(ts), "ttl": int(ts) + 400 * 86400}
    item.update({k: v for k, v in detail.items() if v is not None})
    log("audit", **item)
    try:
        table("audit").put_item(Item=item)
    except Exception as e:  # the CloudWatch line above is the record of last resort
        log("audit_write_failed", error=str(e))


def log(event: str, **fields):
    print(json.dumps({"event": event, **fields}, default=str))


def metric(name: str, value: float = 1, **dims):
    """CloudWatch embedded metric format: a log line that CloudWatch turns into a metric (alarms use these)."""
    doc = {"_aws": {"Timestamp": int(time.time() * 1000),
                    "CloudWatchMetrics": [{"Namespace": METRIC_NS, "Dimensions": [list(dims)] if dims else [[]],
                                           "Metrics": [{"Name": name, "Unit": "Count"}]}]},
           name: value, **dims}
    print(json.dumps(doc))
