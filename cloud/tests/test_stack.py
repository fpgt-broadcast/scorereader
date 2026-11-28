"""The CDK stack synthesizes, passes the AWS Solutions security rules, and keeps the security settings we rely on."""

import json

import pytest

cdk = pytest.importorskip("aws_cdk")
from aws_cdk import assertions  # noqa: E402
from cdk_nag import AwsSolutionsChecks  # noqa: E402

from stack.nag import acknowledge  # noqa: E402
from stack.scorebridge_cloud import ScoreBridgeCloud  # noqa: E402


@pytest.fixture(scope="module")
def template():
    app = cdk.App(context={"domain": "cloud.scorereaders.com", "alertEmail": "alerts@example.com"})
    stack = ScoreBridgeCloud(app, "Test", env=cdk.Environment(account="111111111111", region="us-east-1"))
    cdk.Validations.of(app).add_plugins(AwsSolutionsChecks(app))
    acknowledge(stack)
    asm = app.synth()  # raises when a security rule fails
    report = json.load(open(f"{asm.directory}/validation-report.json"))
    assert all(r["conclusion"] == "success" for r in report["pluginReports"]), report
    return assertions.Template.from_stack(stack)


def test_device_policy_is_least_privilege(template):
    pols = template.find_resources("AWS::IoT::Policy")
    (pol,) = pols.values()
    stmts = pol["Properties"]["PolicyDocument"]["Statement"]
    actions = sorted(s["Action"] for s in stmts)
    assert actions == ["iot:Connect", "iot:Publish"]  # no subscribe/receive, no wildcards
    connect = next(s for s in stmts if s["Action"] == "iot:Connect")
    assert connect["Condition"] == {"Bool": {"iot:Connection.Thing.IsAttached": "true"}}
    assert json.dumps(connect["Resource"]).count("${iot:Connection.Thing.ThingName}") == 1
    publish = next(s for s in stmts if s["Action"] == "iot:Publish")
    assert all("${iot:Connection.Thing.ThingName}" in json.dumps(r) for r in publish["Resource"])


def test_sign_in_needs_2fa_and_no_open_sign_up(template):
    template.has_resource_properties("AWS::Cognito::UserPool", {
        "MfaConfiguration": "ON", "EnabledMfas": ["SOFTWARE_TOKEN_MFA"],
        "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
        "DeletionProtection": "ACTIVE",
    })


def test_tables_encrypted_with_own_key_and_backed_up(template):
    tables = template.find_resources("AWS::DynamoDB::GlobalTable")
    assert len(tables) == 5
    for t in tables.values():
        p = t["Properties"]
        assert p["SSESpecification"]["SSEEnabled"] is True and p["SSESpecification"]["SSEType"] == "KMS"
        assert p["Replicas"][0]["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"] is True
        assert p["Replicas"][0]["DeletionProtectionEnabled"] is True
        assert t["DeletionPolicy"] == "Retain"


def test_firewall_on_api_and_sign_in(template):
    template.resource_count_is("AWS::WAFv2::WebACLAssociation", 2)
    acl = next(iter(template.find_resources("AWS::WAFv2::WebACL").values()))
    names = [r["Name"] for r in acl["Properties"]["Rules"]]
    assert "RatePerIp" in names and "AWSManagedRulesCommonRuleSet" in names


def test_device_endpoint_tls13_custom_domain(template):
    template.has_resource_properties("AWS::IoT::DomainConfiguration", {
        "DomainName": "devices.cloud.scorereaders.com", "ServiceType": "DATA",
        "TlsConfig": {"SecurityPolicy": "IoTSecurityPolicy_TLS13_1_2_2022_10"}})


def test_rules_feed_the_relay(template):
    sql = sorted(r["Properties"]["TopicRulePayload"]["Sql"]
                 for r in template.find_resources("AWS::IoT::TopicRule").values())
    assert any("FROM 'sb/+/raw'" in s and "encode(*, 'base64')" in s for s in sql)
    assert any("$aws/events/presence/+/+" in s for s in sql)


def test_factory_can_only_invoke_provisioning(template):
    pol = next(iter(template.find_resources("AWS::IAM::ManagedPolicy").values()))
    (stmt,) = pol["Properties"]["PolicyDocument"]["Statement"]
    assert stmt["Action"] == "lambda:InvokeFunction" and "Provision" in json.dumps(stmt["Resource"])
