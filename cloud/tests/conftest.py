import os
import sys

import pytest

moto = pytest.importorskip("moto")
import boto3  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lambdas"))
sys.path.insert(0, os.path.join(HERE, ".."))

TABLES = {
    "bridges": ("thing", None, [("owner-index", "owner", None), ("pair-index", "pairHash", None)]),
    "tokens": ("tokenHash", None, [("owner-index", "owner", None)]),
    "connections": ("connectionId", None, [("bridge-index", "bridge", None), ("token-index", "tokenId", None)]),
    "audit": ("owner", "sk", []),
    "limits": ("key", None, []),
}


class FakeApiGw:
    """Stands in for the API Gateway management API (post_to_connection / delete_connection)."""

    class exceptions:
        class GoneException(Exception):
            pass

    def __init__(self):
        self.sent: list[tuple[str, bytes]] = []
        self.deleted: list[str] = []
        self.gone: set[str] = set()

    def post_to_connection(self, ConnectionId, Data):
        if ConnectionId in self.gone:
            raise self.exceptions.GoneException()
        self.sent.append((ConnectionId, Data))

    def delete_connection(self, ConnectionId):
        self.deleted.append(ConnectionId)


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with moto.mock_aws():
        ddb = boto3.client("dynamodb")
        for name, (pk, sk, gsis) in TABLES.items():
            attrs = {pk: "S"}
            if sk:
                attrs[sk] = "S"
            for _, k, _s in gsis:
                attrs[k] = "S"
            kw = {"TableName": f"t-{name}", "BillingMode": "PAY_PER_REQUEST",
                  "KeySchema": [{"AttributeName": pk, "KeyType": "HASH"}] + (
                      [{"AttributeName": sk, "KeyType": "RANGE"}] if sk else []),
                  "AttributeDefinitions": [{"AttributeName": a, "AttributeType": t} for a, t in attrs.items()]}
            if gsis:
                kw["GlobalSecondaryIndexes"] = [{"IndexName": n, "KeySchema": [{"AttributeName": k, "KeyType": "HASH"}],
                                                 "Projection": {"ProjectionType": "ALL"}} for n, k, _s in gsis]
            ddb.create_table(**kw)
            monkeypatch.setenv(f"TABLE_{name.upper()}", f"t-{name}")
        arn = boto3.client("secretsmanager").create_secret(Name="pepper", SecretString="p" * 48)["ARN"]
        monkeypatch.setenv("PEPPER_SECRET_ARN", arn)
        monkeypatch.setenv("WS_ENDPOINT", "https://example.execute-api.us-east-1.amazonaws.com/live")
        import common
        import relay
        import provision
        common.reset_clients()
        relay.reset_clients()
        provision.reset_clients()
        fake = FakeApiGw()
        monkeypatch.setattr(relay, "_apigw", fake)
        yield fake
        common.reset_clients()
        relay.reset_clients()
        provision.reset_clients()
