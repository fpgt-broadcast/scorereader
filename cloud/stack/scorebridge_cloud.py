"""ScoreBridge Cloud: everything AWS runs, as one CDK stack. See ../README.md and ../../docs/CLOUD.md.

Context values (cdk.json or -c key=value):
  domain        e.g. "cloud.scorereaders.com": adds devices./relay./api. custom domains with ACM certificates
                (DNS validation: the deploy waits until the CNAME records it prints are added at the DNS host)
  alertEmail    where security alarms are emailed (confirm the SNS subscription mail)
  deviceDefender  "true" (default) turns on IoT Device Defender audit (one per AWS account and region)
  cloudTrail    "true" (default) adds a CloudTrail trail for every API call in the account
"""

import json
import os

import aws_cdk as cdk
from aws_cdk import (
    aws_apigateway as apigw,
    aws_apigatewayv2 as apigw2,
    aws_apigatewayv2_authorizers as authz,
    aws_apigatewayv2_integrations as integ,
    aws_certificatemanager as acm,
    aws_cloudtrail as cloudtrail,
    aws_cloudwatch as cw,
    aws_cloudwatch_actions as cw_actions,
    aws_cognito as cognito,
    aws_dynamodb as ddb,
    aws_iam as iam,
    aws_iot as iot,
    aws_kms as kms,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_secretsmanager as sm,
    aws_sns as sns,
    aws_sns_subscriptions as subs,
    aws_wafv2 as waf,
)
from constructs import Construct

LAMBDA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lambdas")
THING_TYPE = "ScoreBridge"
RELAY_STAGE = "live"


def _truthy(v, default=True):
    if v is None:
        return default
    return str(v).lower() in ("1", "true", "yes", "on")


class ScoreBridgeCloud(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, **kw):
        super().__init__(scope, cid, **kw)
        domain = self.node.try_get_context("domain") or ""
        alert_email = self.node.try_get_context("alertEmail") or ""
        portal_origin = f"https://{domain}" if domain else "https://cloud.scorereaders.com"

        # ------------------------------------------------------------ encryption key and secrets
        key = kms.Key(self, "DataKey", enable_key_rotation=True, alias="alias/scorebridge-cloud",
                      description="ScoreBridge Cloud tables, secrets, logs and alarms",
                      removal_policy=cdk.RemovalPolicy.RETAIN)
        key.add_to_resource_policy(iam.PolicyStatement(
            principals=[iam.ServicePrincipal(f"logs.{self.region}.amazonaws.com")],
            actions=["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"],
            resources=["*"],
            conditions={"ArnLike": {"kms:EncryptionContext:aws:logs:arn":
                                    f"arn:aws:logs:{self.region}:{self.account}:log-group:*"}}))
        # SNS needs the key for encrypted alarm topics (CloudWatch, IoT Device Defender publish to it)
        key.add_to_resource_policy(iam.PolicyStatement(
            principals=[iam.ServicePrincipal("cloudwatch.amazonaws.com"), iam.ServicePrincipal("iot.amazonaws.com")],
            actions=["kms:Decrypt", "kms:GenerateDataKey*"], resources=["*"]))
        pepper = sm.Secret(self, "PairPepper", description="HMAC key for pairing-code hashes", encryption_key=key,
                           generate_secret_string=sm.SecretStringGenerator(password_length=64,
                                                                           exclude_punctuation=True),
                           removal_policy=cdk.RemovalPolicy.RETAIN)

        # ------------------------------------------------------------ tables
        def table(name, pk, sk=None, ttl=None, gsis=()):
            t = ddb.TableV2(self, f"{name.title()}Table",
                            partition_key=ddb.Attribute(name=pk, type=ddb.AttributeType.STRING),
                            sort_key=ddb.Attribute(name=sk, type=ddb.AttributeType.STRING) if sk else None,
                            billing=ddb.Billing.on_demand(),
                            encryption=ddb.TableEncryptionV2.customer_managed_key(key),
                            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(
                                point_in_time_recovery_enabled=True),
                            deletion_protection=True, time_to_live_attribute=ttl,
                            removal_policy=cdk.RemovalPolicy.RETAIN,
                            global_secondary_indexes=[ddb.GlobalSecondaryIndexPropsV2(
                                index_name=n, partition_key=ddb.Attribute(name=k, type=ddb.AttributeType.STRING))
                                for n, k in gsis])
            return t

        tables = {
            "bridges": table("bridges", "thing", gsis=[("owner-index", "owner"), ("pair-index", "pairHash")]),
            "tokens": table("tokens", "tokenHash", gsis=[("owner-index", "owner")]),
            "connections": table("connections", "connectionId", ttl="ttl",
                                 gsis=[("bridge-index", "bridge"), ("token-index", "tokenId")]),
            "audit": table("audit", "owner", sk="sk", ttl="ttl"),
            "limits": table("limits", "key", ttl="ttl"),
        }
        env = {f"TABLE_{n.upper()}": t.table_name for n, t in tables.items()}
        env["PEPPER_SECRET_ARN"] = pepper.secret_arn
        env["PORTAL_ORIGIN"] = portal_origin

        # ------------------------------------------------------------ Lambda functions
        code = lambda_.Code.from_asset(LAMBDA_DIR, exclude=["__pycache__", "*.pyc"])

        def fn(name, handler, memory=256, timeout=10, extra_env=None):
            lg = logs.LogGroup(self, f"{name}Logs", retention=logs.RetentionDays.ONE_YEAR, encryption_key=key,
                               removal_policy=cdk.RemovalPolicy.RETAIN)
            f = lambda_.Function(self, name, runtime=lambda_.Runtime.PYTHON_3_14,
                                 architecture=lambda_.Architecture.ARM_64, handler=handler, code=code,
                                 memory_size=memory, timeout=cdk.Duration.seconds(timeout), log_group=lg,
                                 environment={**env, **(extra_env or {})}, tracing=lambda_.Tracing.ACTIVE)
            return f

        # ------------------------------------------------------------ IoT Core: identity and policy
        iot.CfnThingType(self, "ThingType", thing_type_name=THING_TYPE, thing_type_properties=iot.CfnThingType.
                         ThingTypePropertiesProperty(thing_type_description="ScoreBridge console reader",
                                                     searchable_attributes=["mac", "fw"]))
        arn = f"arn:aws:iot:{self.region}:{self.account}"
        device_policy = iot.CfnPolicy(self, "DevicePolicy", policy_name="ScoreBridgeDevice", policy_document={
            "Version": "2012-10-17",
            "Statement": [
                {   # a certificate can only connect as the thing it is attached to, with the thing's own name
                    "Effect": "Allow", "Action": "iot:Connect",
                    "Resource": f"{arn}:client/${{iot:Connection.Thing.ThingName}}",
                    "Condition": {"Bool": {"iot:Connection.Thing.IsAttached": "true"}}},
                {   # and publish only on its own topics; nothing else (no subscribe: the cloud never commands it)
                    "Effect": "Allow", "Action": "iot:Publish",
                    "Resource": [f"{arn}:topic/sb/${{iot:Connection.Thing.ThingName}}/raw",
                                 f"{arn}:topic/sb/${{iot:Connection.Thing.ThingName}}/status"]},
            ]})

        devices_domain = relay_domain = api_domain = None
        if domain:
            devices_domain, relay_domain, api_domain = f"devices.{domain}", f"relay.{domain}", f"api.{domain}"
            cert = acm.Certificate(self, "Cert", domain_name=domain,
                                   subject_alternative_names=[devices_domain, relay_domain, api_domain],
                                   validation=acm.CertificateValidation.from_dns())
            iot.CfnDomainConfiguration(
                self, "DevicesDomain", domain_configuration_name="scorebridge-devices", domain_name=devices_domain,
                server_certificate_arns=[cert.certificate_arn], service_type="DATA",
                tls_config=iot.CfnDomainConfiguration.TlsConfigProperty(
                    security_policy="IoTSecurityPolicy_TLS13_1_2_2022_10"))

        # ------------------------------------------------------------ relay (WebSocket API)
        relay_connect = fn("RelayConnect", "relay.connect")
        relay_disconnect = fn("RelayDisconnect", "relay.disconnect")
        relay_default = fn("RelayDefault", "relay.default")
        relay_auth = fn("RelayAuthorizer", "authorizer.handler")
        ws = apigw2.WebSocketApi(
            self, "Relay", api_name="scorebridge-relay",
            connect_route_options=apigw2.WebSocketRouteOptions(
                integration=integ.WebSocketLambdaIntegration("ConnectInteg", relay_connect),
                authorizer=authz.WebSocketLambdaAuthorizer(
                    "TokenAuth", relay_auth,
                    identity_source=["route.request.header.Authorization", "route.request.querystring.bridge"])),
            disconnect_route_options=apigw2.WebSocketRouteOptions(
                integration=integ.WebSocketLambdaIntegration("DisconnectInteg", relay_disconnect)),
            default_route_options=apigw2.WebSocketRouteOptions(
                integration=integ.WebSocketLambdaIntegration("MessageInteg", relay_default)))
        ws_logs = logs.LogGroup(self, "RelayAccessLogs", retention=logs.RetentionDays.ONE_YEAR, encryption_key=key,
                                removal_policy=cdk.RemovalPolicy.RETAIN)
        stage = apigw2.WebSocketStage(
            self, "RelayStage", web_socket_api=ws, stage_name=RELAY_STAGE, auto_deploy=True,
            throttle=apigw2.ThrottleSettings(rate_limit=200, burst_limit=100))
        stage.node.default_child.access_log_settings = apigw2.CfnStage.AccessLogSettingsProperty(
            destination_arn=ws_logs.log_group_arn,
            format=json.dumps({"requestId": "$context.requestId", "ip": "$context.identity.sourceIp",
                               "time": "$context.requestTime", "route": "$context.routeKey",
                               "status": "$context.status", "connectionId": "$context.connectionId",
                               "error": "$context.authorizer.error"}))
        ws_endpoint = f"https://{ws.api_id}.execute-api.{self.region}.amazonaws.com/{RELAY_STAGE}"
        fanout = fn("RelayFanout", "relay.fanout", memory=512, extra_env={"WS_ENDPOINT": ws_endpoint})
        for f in (relay_default, fanout):
            f.add_environment("WS_ENDPOINT", ws_endpoint)
            stage.grant_management_api_access(f)
        if relay_domain:
            dn = apigw2.DomainName(self, "RelayDomain", domain_name=relay_domain, certificate=cert,
                                   security_policy=apigw2.SecurityPolicy.TLS_1_2)
            apigw2.ApiMapping(self, "RelayMapping", api=ws, domain_name=dn, stage=stage)

        # ------------------------------------------------------------ IoT rules -> Lambda
        presence_fn = fn("Presence", "presence.lifecycle", extra_env={"WS_ENDPOINT": ws_endpoint})
        status_fn = fn("BridgeStatus", "presence.status")
        stage.grant_management_api_access(presence_fn)
        rule_errors = logs.LogGroup(self, "IotRuleErrors", retention=logs.RetentionDays.ONE_YEAR,
                                    encryption_key=key, removal_policy=cdk.RemovalPolicy.RETAIN)
        rule_role = iam.Role(self, "IotRuleErrorRole", assumed_by=iam.ServicePrincipal("iot.amazonaws.com"))
        rule_errors.grant_write(rule_role)

        def rule(name, sql, target):
            r = iot.CfnTopicRule(self, name, topic_rule_payload=iot.CfnTopicRule.TopicRulePayloadProperty(
                sql=sql, aws_iot_sql_version="2016-03-23", rule_disabled=False,
                actions=[iot.CfnTopicRule.ActionProperty(
                    lambda_=iot.CfnTopicRule.LambdaActionProperty(function_arn=target.function_arn))],
                error_action=iot.CfnTopicRule.ActionProperty(cloudwatch_logs=iot.CfnTopicRule.
                                                              CloudwatchLogsActionProperty(
                                                                  log_group_name=rule_errors.log_group_name,
                                                                  role_arn=rule_role.role_arn))))
            target.add_permission(f"{name}Invoke", principal=iam.ServicePrincipal("iot.amazonaws.com"),
                                  source_arn=r.attr_arn, source_account=self.account)
            return r

        rule("RawRule", "SELECT encode(*, 'base64') AS b64, topic(2) AS thing FROM 'sb/+/raw'", fanout)
        rule("StatusRule", "SELECT *, topic(2) AS thing FROM 'sb/+/status'", status_fn)
        rule("PresenceRule", "SELECT * FROM '$aws/events/presence/+/+'", presence_fn)

        # ------------------------------------------------------------ accounts (Cognito, 2FA required)
        pool = cognito.UserPool(
            self, "Users", user_pool_name="scorebridge-cloud",
            self_sign_up_enabled=_truthy(self.node.try_get_context("allowSignUp"), default=False),
            sign_in_aliases=cognito.SignInAliases(email=True), sign_in_case_sensitive=False,
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            mfa=cognito.Mfa.REQUIRED, mfa_second_factor=cognito.MfaSecondFactor(otp=True, sms=False),
            password_policy=cognito.PasswordPolicy(min_length=12, require_digits=True, require_lowercase=True,
                                                   require_uppercase=True, require_symbols=True,
                                                   temp_password_validity=cdk.Duration.days(3)),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            feature_plan=cognito.FeaturePlan.PLUS,
            standard_threat_protection_mode=cognito.StandardThreatProtectionMode.FULL_FUNCTION,
            deletion_protection=True, removal_policy=cdk.RemovalPolicy.RETAIN)
        portal_client = pool.add_client(
            "Portal", user_pool_client_name="portal", generate_secret=False,
            auth_flows=cognito.AuthFlow(user_srp=True),
            prevent_user_existence_errors=True, enable_token_revocation=True,
            access_token_validity=cdk.Duration.hours(1), id_token_validity=cdk.Duration.hours(1),
            refresh_token_validity=cdk.Duration.days(30),
            o_auth=cognito.OAuthSettings(flows=cognito.OAuthFlows(authorization_code_grant=True),
                                         scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL],
                                         callback_urls=[f"{portal_origin}/auth/callback"],
                                         logout_urls=[f"{portal_origin}/"]))

        # ------------------------------------------------------------ account API (REST + WAF)
        api_fn = fn("AccountApi", "api.handler", extra_env={"WS_ENDPOINT": ws_endpoint})
        stage.grant_management_api_access(api_fn)
        api_logs = logs.LogGroup(self, "ApiAccessLogs", retention=logs.RetentionDays.ONE_YEAR, encryption_key=key,
                                 removal_policy=cdk.RemovalPolicy.RETAIN)
        rest = apigw.RestApi(
            self, "AccountRestApi", rest_api_name="scorebridge-account", cloud_watch_role=True,
            cloud_watch_role_removal_policy=cdk.RemovalPolicy.RETAIN,
            endpoint_types=[apigw.EndpointType.REGIONAL], disable_execute_api_endpoint=bool(api_domain),
            deploy_options=apigw.StageOptions(
                stage_name="v1", throttling_rate_limit=20, throttling_burst_limit=40, tracing_enabled=True,
                logging_level=apigw.MethodLoggingLevel.ERROR, data_trace_enabled=False,
                access_log_destination=apigw.LogGroupLogDestination(api_logs),
                access_log_format=apigw.AccessLogFormat.json_with_standard_fields(
                    caller=False, http_method=True, ip=True, protocol=True, request_time=True,
                    resource_path=True, response_length=True, status=True, user=True)),
            default_cors_preflight_options=apigw.CorsOptions(allow_origins=[portal_origin],
                                                             allow_methods=["GET", "POST", "PATCH", "DELETE"],
                                                             allow_headers=["Authorization", "Content-Type"]))
        cog = apigw.CognitoUserPoolsAuthorizer(self, "ApiAuth", cognito_user_pools=[pool])
        lam = apigw.LambdaIntegration(api_fn)
        validator = rest.add_request_validator("Validate", validate_request_body=True,
                                               validate_request_parameters=True)
        opts = {"authorizer": cog, "authorization_type": apigw.AuthorizationType.COGNITO,
                "request_validator": validator}

        def body_model(name, props, required=()):
            return {"request_models": {"application/json": rest.add_model(
                name, content_type="application/json", schema=apigw.JsonSchema(
                    schema=apigw.JsonSchemaVersion.DRAFT4, type=apigw.JsonSchemaType.OBJECT,
                    properties=props, required=list(required), additional_properties=False))}}

        text = apigw.JsonSchema(type=apigw.JsonSchemaType.STRING, max_length=60)
        v1 = rest.root.add_resource("v1")
        bridges = v1.add_resource("bridges")
        bridges.add_method("GET", lam, **opts)
        bridges.add_resource("claim").add_method("POST", lam, **opts, **body_model(
            "Claim", {"code": apigw.JsonSchema(type=apigw.JsonSchemaType.STRING, max_length=20), "name": text},
            ["code"]))
        one = bridges.add_resource("{thing}")
        one.add_method("PATCH", lam, **opts, **body_model("Rename", {"name": text}, ["name"]))
        one.add_method("DELETE", lam, **opts)
        tokens = v1.add_resource("tokens")
        tokens.add_method("GET", lam, **opts)
        tokens.add_method("POST", lam, **opts, **body_model("NewToken", {
            "name": text, "days": apigw.JsonSchema(type=apigw.JsonSchemaType.INTEGER, minimum=1, maximum=730),
            "bridges": apigw.JsonSchema(any_of=[
                apigw.JsonSchema(type=apigw.JsonSchemaType.STRING, enum=["*"]),
                apigw.JsonSchema(type=apigw.JsonSchemaType.ARRAY, max_items=50,
                                 items=apigw.JsonSchema(type=apigw.JsonSchemaType.STRING, max_length=20))])},
            ["name"]))
        tokens.add_resource("{id}").add_method("DELETE", lam, **opts)
        v1.add_resource("audit").add_method("GET", lam, **opts)
        if api_domain:
            rest.add_domain_name("ApiDomain", domain_name=api_domain, certificate=cert,
                                 security_policy=apigw.SecurityPolicy.TLS_1_2, base_path="")

        def managed(name, prio):
            return waf.CfnWebACL.RuleProperty(
                name=name, priority=prio, override_action=waf.CfnWebACL.OverrideActionProperty(none={}),
                statement=waf.CfnWebACL.StatementProperty(managed_rule_group_statement=waf.CfnWebACL.
                                                          ManagedRuleGroupStatementProperty(vendor_name="AWS",
                                                                                            name=name)),
                visibility_config=waf.CfnWebACL.VisibilityConfigProperty(
                    cloud_watch_metrics_enabled=True, metric_name=name, sampled_requests_enabled=True))

        acl = waf.CfnWebACL(
            self, "ApiFirewall", scope="REGIONAL", default_action=waf.CfnWebACL.DefaultActionProperty(allow={}),
            visibility_config=waf.CfnWebACL.VisibilityConfigProperty(cloud_watch_metrics_enabled=True,
                                                                     metric_name="scorebridge-api",
                                                                     sampled_requests_enabled=True),
            rules=[
                waf.CfnWebACL.RuleProperty(
                    name="RatePerIp", priority=0, action=waf.CfnWebACL.RuleActionProperty(block={}),
                    statement=waf.CfnWebACL.StatementProperty(rate_based_statement=waf.CfnWebACL.
                                                              RateBasedStatementProperty(limit=300,
                                                                                         aggregate_key_type="IP")),
                    visibility_config=waf.CfnWebACL.VisibilityConfigProperty(
                        cloud_watch_metrics_enabled=True, metric_name="RatePerIp", sampled_requests_enabled=True)),
                managed("AWSManagedRulesAmazonIpReputationList", 1),
                managed("AWSManagedRulesCommonRuleSet", 2),
                managed("AWSManagedRulesKnownBadInputsRuleSet", 3),
            ])
        waf.CfnWebACLAssociation(self, "ApiFirewallAssoc", web_acl_arn=acl.attr_arn,
                                 resource_arn=rest.deployment_stage.stage_arn)
        # the same firewall in front of sign-in (password guessing)
        waf.CfnWebACLAssociation(self, "UsersFirewallAssoc", web_acl_arn=acl.attr_arn,
                                 resource_arn=pool.user_pool_arn)

        # ------------------------------------------------------------ factory provisioning
        prov = fn("Provision", "provision.handler", timeout=30,
                  extra_env={"THING_TYPE": THING_TYPE, "DEVICE_POLICY": device_policy.policy_name,
                             "DEVICE_ENDPOINT": devices_domain or ""})
        prov.add_to_role_policy(iam.PolicyStatement(
            actions=["iot:CreateThing", "iot:DescribeThing", "iot:ListThingPrincipals", "iot:AttachThingPrincipal",
                     "iot:DetachThingPrincipal"],
            resources=[f"{arn}:thing/sb-*"]))
        prov.add_to_role_policy(iam.PolicyStatement(actions=["iot:CreateThing"],
                                                    resources=[f"{arn}:thingtype/{THING_TYPE}"]))
        prov.add_to_role_policy(iam.PolicyStatement(
            actions=["iot:AttachPolicy", "iot:DetachPolicy"], resources=[f"{arn}:policy/{device_policy.policy_name}",
                                                                          f"{arn}:cert/*"]))
        prov.add_to_role_policy(iam.PolicyStatement(
            actions=["iot:UpdateCertificate"], resources=[f"{arn}:cert/*"]))
        prov.add_to_role_policy(iam.PolicyStatement(
            actions=["iot:CreateCertificateFromCsr", "iot:DescribeEndpoint"], resources=["*"]))
        factory_policy = iam.ManagedPolicy(
            self, "FactoryPolicy", managed_policy_name="ScoreBridgeFactory",
            description="Attach to the IAM user/role of the computer that provisions new ScoreBridges",
            statements=[iam.PolicyStatement(actions=["lambda:InvokeFunction"], resources=[prov.function_arn])])

        # ------------------------------------------------------------ permissions
        tables["connections"].grant_read_write_data(relay_connect)
        tables["connections"].grant_read_write_data(relay_disconnect)
        tables["connections"].grant_read_write_data(relay_default)
        tables["bridges"].grant_read_data(relay_default)
        tables["tokens"].grant_read_write_data(relay_auth)
        tables["bridges"].grant_read_data(relay_auth)
        tables["connections"].grant_read_write_data(fanout)
        for f in (presence_fn, status_fn):
            tables["bridges"].grant_read_write_data(f)
        tables["connections"].grant_read_write_data(presence_fn)
        for t in tables.values():
            t.grant_read_write_data(api_fn)
        tables["bridges"].grant_read_write_data(prov)
        tables["audit"].grant_read_write_data(prov)
        pepper.grant_read(api_fn)
        pepper.grant_read(prov)

        # ------------------------------------------------------------ alarms and anomaly detection
        topic = sns.Topic(self, "Alerts", topic_name="scorebridge-cloud-alerts", master_key=key,
                          enforce_ssl=True)
        if alert_email:
            topic.add_subscription(subs.EmailSubscription(alert_email))
        alarm_action = cw_actions.SnsAction(topic)

        def alarm(name, metric, threshold, desc):
            a = cw.Alarm(self, name, metric=metric, threshold=threshold, evaluation_periods=1,
                         comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                         treat_missing_data=cw.TreatMissingData.NOT_BREACHING, alarm_description=desc)
            a.add_alarm_action(alarm_action)

        def custom(name, minutes=5):
            return cw.Metric(namespace="ScoreBridgeCloud", metric_name=name, statistic="Sum",
                             period=cdk.Duration.minutes(minutes))

        alarm("RelayAuthDeniedAlarm", custom("RelayAuthDenied"), 20,
              "Many refused ScoreReader connections: someone may be guessing tokens")
        alarm("ClaimFailedAlarm", custom("ClaimFailed", 15), 20, "Many failed pairing attempts")
        alarm("ClaimRateLimitedAlarm", custom("ClaimRateLimited"), 1, "An account hit the pairing-attempt limit")
        alarm("DuplicateClientAlarm", custom("DuplicateClientId"), 3,
              "Two devices are using one ScoreBridge identity (cloned certificate?)")
        alarm("IotAuthErrorAlarm", cw.Metric(namespace="AWS/IoT", metric_name="Connect.AuthError",
                                             dimensions_map={"Protocol": "MQTT"}, statistic="Sum",
                                             period=cdk.Duration.minutes(5)), 20,
              "Many refused device connections to IoT Core")
        for f in (relay_auth, fanout, api_fn, presence_fn, status_fn, prov):
            alarm(f"{f.node.id}Errors", f.metric_errors(period=cdk.Duration.minutes(5)), 3,
                  f"{f.node.id} is failing")

        if _truthy(self.node.try_get_context("deviceDefender")):
            dd_role = iam.Role(self, "DeviceDefenderRole", assumed_by=iam.ServicePrincipal("iot.amazonaws.com"),
                               managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name(
                                   "service-role/AWSIoTDeviceDefenderAudit")])
            notify_role = iam.Role(self, "DeviceDefenderNotifyRole",
                                   assumed_by=iam.ServicePrincipal("iot.amazonaws.com"))
            topic.grant_publish(notify_role)
            checks = ["AUTHENTICATED_COGNITO_ROLE_OVERLY_PERMISSIVE_CHECK", "CA_CERTIFICATE_EXPIRING_CHECK",
                      "CONFLICTING_CLIENT_IDS_CHECK", "DEVICE_CERTIFICATE_EXPIRING_CHECK",
                      "DEVICE_CERTIFICATE_SHARED_CHECK", "IOT_POLICY_OVERLY_PERMISSIVE_CHECK",
                      "LOGGING_DISABLED_CHECK", "REVOKED_DEVICE_CERTIFICATE_STILL_ACTIVE_CHECK",
                      "UNAUTHENTICATED_COGNITO_ROLE_OVERLY_PERMISSIVE_CHECK", "INTERMEDIATE_CA_REVOKED_FOR_ACTIVE_DEVICE_CERTIFICATES_CHECK",
                      "DEVICE_CERTIFICATE_KEY_QUALITY_CHECK"]
            audit_cfg = iot.CfnAccountAuditConfiguration(
                self, "AuditConfig", account_id=self.account, role_arn=dd_role.role_arn,
                audit_check_configurations=iot.CfnAccountAuditConfiguration.AuditCheckConfigurationsProperty(
                    **{_snake(c): iot.CfnAccountAuditConfiguration.AuditCheckConfigurationProperty(enabled=True)
                       for c in checks}),
                audit_notification_target_configurations=iot.CfnAccountAuditConfiguration.
                AuditNotificationTargetConfigurationsProperty(sns=iot.CfnAccountAuditConfiguration.
                                                              AuditNotificationTargetProperty(
                                                                  enabled=True, role_arn=notify_role.role_arn,
                                                                  target_arn=topic.topic_arn)))
            sched = iot.CfnScheduledAudit(self, "DailyAudit", frequency="DAILY", target_check_names=checks)
            sched.add_resource_dependency(audit_cfg) if hasattr(sched, "add_resource_dependency") else sched.add_dependency(audit_cfg)

        if _truthy(self.node.try_get_context("cloudTrail")):
            trail_bucket = s3.Bucket(self, "TrailBucket", encryption=s3.BucketEncryption.S3_MANAGED,
                                     block_public_access=s3.BlockPublicAccess.BLOCK_ALL, enforce_ssl=True,
                                     versioned=True, removal_policy=cdk.RemovalPolicy.RETAIN,
                                     object_ownership=s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
                                     lifecycle_rules=[s3.LifecycleRule(expiration=cdk.Duration.days(730))])
            cloudtrail.Trail(self, "Trail", bucket=trail_bucket, enable_file_validation=True,
                             include_global_service_events=True, is_multi_region_trail=True,
                             send_to_cloud_watch_logs=True, cloud_watch_logs_retention=logs.RetentionDays.ONE_YEAR)

        # ------------------------------------------------------------ outputs
        out = {
            "DeviceEndpoint": devices_domain or "(run: aws iot describe-endpoint --endpoint-type iot:Data-ATS)",
            "RelayUrl": f"wss://{relay_domain}" if relay_domain else ws.api_endpoint + "/" + RELAY_STAGE,
            "ApiUrl": f"https://{api_domain}" if api_domain else rest.url,
            "UserPoolId": pool.user_pool_id,
            "PortalClientId": portal_client.user_pool_client_id,
            "ProvisionFunction": prov.function_name,
            "FactoryPolicyArn": factory_policy.managed_policy_arn,
            "AlertsTopic": topic.topic_arn,
        }
        for k, v in out.items():
            cdk.CfnOutput(self, k, value=v)


def _snake(check: str) -> str:
    """CONFLICTING_CLIENT_IDS_CHECK -> conflicting_client_ids_check (the CDK property names)."""
    return check.lower()
