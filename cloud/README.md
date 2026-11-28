# ScoreBridge Cloud: the AWS side

Everything AWS runs for ScoreBridge Cloud, as one CDK stack (Python). The design, security model and wire formats are in [`docs/CLOUD.md`](../docs/CLOUD.md).

| Path | What |
|---|---|
| `stack/scorebridge_cloud.py` | The stack: IoT Core (thing type, device policy, rules, custom domain, Device Defender audit), the relay (API Gateway WebSocket), the accounts API (REST + Cognito + WAF), tables, KMS, alarms, CloudTrail |
| `stack/nag.py` | cdk-nag AWS Solutions rules that are acknowledged, each with its reason |
| `lambdas/` | `authorizer.py` (relay tokens), `relay.py` (connect / fan-out), `presence.py` (online / status), `api.py` (accounts API), `provision.py` (factory), `common.py` |
| `tools/provision_bridge.py` | Factory tool: gives a ScoreBridge on USB its identity and prints the pairing code |
| `tests/` | Lambda tests against moto, and stack tests (synth + security rules) |

## Test

```bash
python -m pip install -r cloud/requirements-dev.txt      # Node.js 18+ is needed too (CDK runs on it)
python -m pytest -q cloud/tests
```

## Deploy (not done yet)

You need: an AWS account (a fresh one just for this is best), the AWS CLI signed in as an admin of it, Node.js, and the `scorereaders.com` domain on Cloudflare (the plan: registered and DNS-hosted there). Until the domain exists, deploy with `-c domain=` (empty): everything works on AWS's own endpoint names, and the custom names can be added later with a second deploy (bridges provisioned before that keep the AWS endpoint until re-provisioned or sent `@SB CLOUD ep=…` over USB).

```bash
cd cloud
python -m pip install -r requirements.txt
npm install -g aws-cdk
cdk bootstrap aws://<account-id>/us-east-1
cdk deploy -c account=<account-id> -c alertEmail=<you@example.com>
```

1. **DNS (Cloudflare):** while it deploys, ACM waits for proof that you own the domain. The certificate in the AWS console (Certificate Manager) lists CNAME records: add them in Cloudflare → DNS with the proxy **off** (grey cloud, "DNS only"). The deploy carries on once they're seen.
2. **Point the names at AWS:** after the deploy, add CNAME records in Cloudflare, also **DNS only** (an orange-cloud proxy breaks them: the bridges' MQTT and their device certificates have to reach AWS directly, and AWS serves its own certificate for these names):
   - `devices.cloud` → the IoT custom domain's target (`aws iot describe-domain-configuration --domain-configuration-name scorebridge-devices`, or IoT console → Settings → Domain configurations)
   - `relay.cloud` and `api.cloud` → the "API Gateway domain name" targets (API Gateway console → Custom domain names)
3. **Confirm the alarm email** AWS sends.
4. **Factory access:** make an IAM user or role for the bench computer with only the `ScoreBridgeFactory` policy (stack output `FactoryPolicyArn`), and `aws configure --profile scorebridge-factory` on that computer.
5. **First account:** self sign-up is off. Create users in the Cognito console (user pool `scorebridge-cloud`); they set a password and an authenticator app at first sign-in.

Context options (`-c name=value` or `cdk.json`): `domain` (default `cloud.scorereaders.com`; empty = AWS's own endpoint names, no certificate), `alertEmail`, `deviceDefender` (`false` if the account already has an IoT audit set up), `cloudTrail` (`false` if the account already has a trail), `allowSignUp`.

Tables, the KMS key, logs and the user pool are kept if the stack is deleted (`RETAIN` + deletion protection), so a mistaken `cdk destroy` can't lose accounts or pairings.
