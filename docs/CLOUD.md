# ScoreBridge Cloud

ScoreBridge Cloud carries a ScoreBridge's console data over the internet, so ScoreReader (or OSE through ScoreReader) can run somewhere other than the gym: a press box on another network, a production truck, a remote-production PC at home. It is optional. A ScoreBridge on the same network as ScoreReader keeps working exactly as before, and that local path is always the lowest-latency one.

> **Status: built, not deployed.** The AWS stack (`cloud/`), firmware 1.2.0 and ScoreReader's "ScoreBridge Cloud" source are written and tested in CI (Lambda logic against a mocked AWS, the stack against the AWS Solutions security rules, the ScoreReader client against a local relay). Nothing has run on real AWS yet, and the firmware hasn't been compiled (the build tools can't be downloaded in the cloud sessions where it was written). The web portal for accounts (sign-in, pairing, tokens) isn't built yet: its API is.

## How it fits together

```
 gym                                    AWS (us-east-1)                                   anywhere
┌─────────────┐  MQTT over TLS 1.2+   ┌─────────────────────┐  IoT rule   ┌─────────┐  WebSocket   ┌────────────┐
│ ScoreBridge │──── port 443 ────────►│ IoT Core            │───────────►│ fan-out │──── wss ───►│ ScoreReader│
│  (own key)  │  outbound only        │ devices.cloud.      │  sb/+/raw  │ Lambda  │  relay.     │  source:   │
└─────────────┘                       │ scorereaders.com    │            └─────────┘  cloud...   │  "cloud"   │
                                      └─────────────────────┘                 ▲        token    └────────────┘
                                                                              │
                         cloud.scorereaders.com (portal, later) ── api.cloud.scorereaders.com (accounts API)
```

| Host | What |
|---|---|
| `devices.cloud.scorereaders.com` | AWS IoT Core custom domain. Bridges connect here (MQTT, port 443, ALPN `x-amzn-mqtt-ca`). |
| `relay.cloud.scorereaders.com` | API Gateway WebSocket. ScoreReader connects here with a token. |
| `api.cloud.scorereaders.com` | Accounts API (pair a bridge, make tokens, audit log). Cognito sign-in with 2FA. |
| `cloud.scorereaders.com` | Reserved for the web portal and the public score feed (below). |

1. **The bridge connects out.** Nothing at the school listens for connections from the internet, and no firewall rule is needed: it's an outbound connection on port 443, like a web browser's. The bridge publishes the raw console bytes every 200 ms while data flows (`sb/<thing>/raw`) and a short status every 30 s (`sb/<thing>/status`).
2. **An IoT rule hands each batch to the fan-out Lambda**, which sends it to every ScoreReader connected for that bridge.
3. **ScoreReader decodes it as usual.** The bytes are exactly what the bridge sends over TCP or USB, so every scoreboard brand works the same way.

Latency: about 0.3–0.5 s on top of the local path (200 ms batching plus the cloud hop).

## Security

| Threat | What stops it |
|---|---|
| Someone pretends to be a bridge | Each bridge has its own certificate. Its **private key is generated on the bridge** at the factory and never leaves it; AWS signs the bridge's certificate request (CSR). IoT Core only accepts a connection from a certificate attached to the thing whose name is the client id (`iot:Connection.Thing.IsAttached`). |
| A stolen bridge certificate is used for more | The device policy allows exactly: connect as itself, publish to `sb/<itself>/raw` and `sb/<itself>/status`. No subscribe, no other topics, no AWS API access. The cloud can't send the bridge commands, so a compromised cloud account can't reconfigure bridges either. |
| A cloned bridge | Two connections with one identity kick each other off; the `DUPLICATE_CLIENT_ID` disconnects raise the **DuplicateClientId** alarm. Device Defender's daily audit also checks for shared certificates and conflicting client ids. Hardening for production boards: ESP32 flash encryption + NVS encryption so the key can't be read off the flash chip (see "Before selling boards"). |
| Someone pairs a bridge that isn't theirs | Pairing needs the 10-character code printed on the box (50 bits; Crockford base32, so 0/O and 1/I/L can't be confused). Only an HMAC of it (key in Secrets Manager) is stored. 10 attempts per account per hour, a WAF rate limit per IP, and the **ClaimFailed** alarm. A bridge paired to an account stays there until that account releases it. |
| Someone reads a game they shouldn't | ScoreReader tokens (`sbc_` + 256 random bits) are shown once and stored only as SHA-256 hashes. A token belongs to one account, can be limited to some of its bridges, expires (1–730 days, default 365) and can be revoked, which also closes its live connections. The relay's authorizer checks the token and that the bridge is paired to the same account on every connection. |
| Password guessing / stolen password | Cognito: 2FA (authenticator app) required for every account, 12+ character passwords, threat protection (Plus plan: blocks compromised credentials and risky sign-ins), no SMS, no self sign-up until the shop is ready, the same WAF in front of sign-in. |
| Web attacks on the API | API Gateway (REST) with request validation (JSON schemas), throttling (20 req/s), WAF (AWS IP reputation list, common rule set, known bad inputs, 300 requests per 5 minutes per IP), HSTS, CORS limited to the portal. |
| Data leaks at rest | One customer-managed KMS key (yearly rotation) encrypts every table, the secret, logs and the alarm topic. Point-in-time recovery and deletion protection on every table. |
| Someone with AWS access changes things quietly | CloudTrail (multi-region, file validation), per-account audit history in the app (pairing, release, tokens; kept 400 days), structured logs for every refusal, one year of log retention. |
| Eavesdropping | TLS everywhere: TLS 1.3/1.2 on the device endpoint (`IoTSecurityPolicy_TLS13_1_2_2022_10`), TLS 1.2+ on the relay and API. The bridge checks the server against the Amazon root CAs built into the firmware; ScoreReader checks the certificate and refuses plain `ws://` except to localhost. |
| A noisy or broken bridge | The device policy only allows small topics, IoT Core limits each connection, the relay accepts at most 10 ScoreReaders per bridge, and status fields are whitelisted and size-limited before they're stored. |

The CDK stack runs [cdk-nag](https://github.com/cdklabs/cdk-nag)'s AWS Solutions rules on every synth; CI fails on any finding that isn't acknowledged with a reason in `cloud/stack/nag.py`.

Alarms (email, set `alertEmail`): RelayAuthDenied, ClaimFailed, ClaimRateLimited, DuplicateClientId, IoT Connect.AuthError, and errors in each Lambda. IoT Device Defender runs a daily audit (overly permissive policies, shared or expiring certificates, revoked certificates still in use, logging off).

## Wire formats

**Bridge → IoT Core**, topic `sb/<thing>/raw`, QoS 0. 12-byte header, then the console bytes (at most 1024):

| Bytes | Field |
|---|---|
| 0–1 | `SB` |
| 2 | version, `1` |
| 3 | flags, `0` |
| 4–7 | boot id (random per start, big endian) |
| 8–11 | sequence number (from 1 per boot, big endian) |

`sb/<thing>/status` (every 30 s): `{"fw","input","baud","bytes_per_sec","last_byte_ms","uptime_s","net","dropped"}`.

**Relay → ScoreReader** (JSON text frames):

```json
{"t":"raw","boot":2738110347,"seq":512,"d":"VaoBAgM="}
{"t":"hello","bridge":"sb-a8032a123456","online":true,"fw":"1.2.0","last_seen":1795000000}
{"t":"bridge","online":false}
{"t":"pong"}
```

ScoreReader sends `{"t":"hello"}` after connecting and `{"t":"ping"}` every 4 minutes (the relay closes idle connections after 10). IoT rules call the fan-out Lambda asynchronously, so batches can arrive out of order: ScoreReader drops a batch whose sequence number isn't newer than the last one from the same boot, and the decoders resync on the next frame. API Gateway closes WebSocket connections after 2 hours; ScoreReader reconnects by itself (3 s).

The thing name is `sb-` plus the bridge's Ethernet MAC address in lower-case hex, e.g. `sb-a8032a123456`. It's also the **bridge id** ScoreReader asks for.

## Using it (once deployed)

1. **At the factory**, once per box: flash firmware 1.2+, then `python cloud/tools/provision_bridge.py --port COM7`. It prints the pairing code for the label (and appends it to `scorebridge-labels.csv`: keep that file private).
2. **The customer** signs in at `cloud.scorereaders.com` (portal, not built yet; until then the API works with any Cognito client), pairs the bridge with the code on the box, and makes a ScoreReader token.
3. **At the venue**, the bridge only needs internet access on port 443. Its settings page shows **Cloud: connected**; "Also send the data to ScoreBridge Cloud" turns it off and on.
4. **In ScoreReader:** Settings → Source: **ScoreBridge Cloud**, ScoreBridge id `sb-…`. The token goes in `scorereader_config.json` → `cloud.token`, or the `SCOREREADER_CLOUD_TOKEN` environment variable (the dashboard never shows it). Command line: `--cloud-bridge sb-a8032a123456`. *(The dashboard screens for signing in and pasting a token come after Jack picks a design.)*

## Deploying

See [`cloud/README.md`](../cloud/README.md). In short: an AWS account, `cdk bootstrap`, `cdk deploy -c alertEmail=…`, then add the DNS records ACM asks for in Cloudflare (where `scorereaders.com` will live), as "DNS only" records, not proxied. The domain isn't registered yet; the stack also deploys without it (`-c domain=`) on AWS's own endpoint names. **Nothing has been deployed; it needs Jack's AWS account and DNS access.**

Rough monthly cost with a handful of bridges: WAF ~$9, KMS key $1, Secrets Manager $0.40, CloudTrail S3 storage cents, Cognito Plus ~$0.02 per active user, IoT Core + Lambda + API Gateway about $0.20 per 3-hour game per bridge with one ScoreReader. Device Defender audit is about $0.0013 per device per month.

## Before selling boards

- Compile and flash firmware 1.2.0 on a real ScoreBridge and run the factory tool against a deployed stack (never done yet).
- Turn on **flash encryption and NVS encryption** for production boards (ESP-IDF `CONFIG_SECURE_FLASH_ENC_ENABLED`, release mode) so the device key can't be dumped from the flash chip, and consider **secure boot v2** so only signed firmware runs. Both are one-way eFuse changes: test on a spare board first.
- Signed over-the-air updates through the cloud (IoT Jobs with code signing) are a next step; today updates are USB or the bridge's password-protected web page.

## Planned on top of this

- **Web portal** at `cloud.scorereaders.com` (sign-in, pair, tokens, bridge status, audit log): mockups first.
- **Public score feed for website widgets** (from the widgets/overlays plan): ScoreReader publishes its decoded flat object with a token that has a `publish` scope; the cloud keeps the latest per game and serves `GET /v1/live/<school>/<game>` (plus Server-Sent Events) and `GET /v1/schools/<school>/games` on `cloud.scorereaders.com` through CloudFront, read-only, CORS open, no device details. Bridges never publish there directly: the raw bytes need ScoreReader's decoders.
- Paid subscription: tie pairing and tokens to an active plan.
