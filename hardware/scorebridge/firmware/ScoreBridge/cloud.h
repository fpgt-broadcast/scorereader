// ScoreBridge Cloud link (firmware 1.2+): the same raw console bytes that go to TCP clients and USB also go, when
// the cloud is turned on, to AWS IoT Core over MQTT + TLS (port 443, ALPN "x-amzn-mqtt-ca", so school firewalls that
// only allow HTTPS still let it out; nothing listens for incoming connections). See docs/CLOUD.md.
//
// Identity: at the factory, "@SB CSR" makes an ECDSA P-256 key ON THE BOX and returns a certificate request; the
// factory tool (cloud/tools/provision_bridge.py) has AWS sign it and sends the certificate back with "@SB CERT".
// The private key never leaves the box. The server is checked against the Amazon root CAs in aws_roots.h.
//
// Topics (the cloud's device policy allows nothing else): sb/<thing>/raw (12-byte header + console bytes, every
// 200 ms while data flows) and sb/<thing>/status (JSON, every 30 s). The box subscribes to nothing: the cloud
// can't change its settings or send it commands.
//
// Included by ScoreBridge.ino after its globals (cfg, rateBps, lastByteMs, ethUp, staUp, jsonStr, logln).

#pragma once
#include <mqtt_client.h>
#include <esp_idf_version.h>
#include <freertos/stream_buffer.h>
#include <bootloader_random.h>
#include <mbedtls/pk.h>
#include <mbedtls/ecp.h>
#include <mbedtls/entropy.h>
#include <mbedtls/ctr_drbg.h>
#include <mbedtls/x509_csr.h>
#include "aws_roots.h"

String argOf(const String &line, const char *key);  // in ScoreBridge.ino
void usbReply(const String &json);

static const char *CLOUD_DEFAULT_EP = "devices.cloud.scorereaders.com";
static const size_t CLOUD_BATCH = 1024;     // bytes per MQTT message at most
static const uint32_t CLOUD_BATCH_MS = 200; // ...or this long after the first byte
static const uint32_t CLOUD_STATUS_MS = 30000;

struct CloudSettings {
  bool on = false;
  String thing, ep, cert, key;  // cert/key: PEM. Blank = not provisioned
} cloud;

// pending provisioning (RAM only: a restart between CSR and CERT means running the factory tool again)
static String cloudPendingKey, cloudPendingCsr, cloudPendingId;

static esp_mqtt_client_handle_t cloudClient = nullptr;
static volatile bool cloudUp = false;
static volatile int cloudErrType = 0, cloudErrCode = 0;
static volatile uint32_t cloudDropped = 0, cloudSent = 0;
static StreamBufferHandle_t cloudBuf = nullptr;
static uint32_t cloudBoot = 0, cloudSeq = 0;
static String cloudUri, cloudRawTopic, cloudStatusTopic;
static const char *CLOUD_ALPN[] = {"x-amzn-mqtt-ca", nullptr};
static SemaphoreHandle_t cloudLock = nullptr;  // the upload task never publishes on a client being destroyed

bool cloudProvisioned() { return cloud.thing.length() && cloud.cert.length() && cloud.key.length(); }

String cloudThingName() {
  String mac = ETH.macAddress();  // "A8:03:2A:12:34:56" -> "sb-a8032a123456"
  mac.replace(":", "");
  mac.toLowerCase();
  return "sb-" + mac;
}

void loadCloud() {
  Preferences p;
  p.begin("sbc", true);
  cloud.on = p.getBool("on", false);
  cloud.thing = p.getString("thing", "");
  cloud.ep = p.getString("ep", CLOUD_DEFAULT_EP);
  cloud.cert = p.getString("cert", "");
  cloud.key = p.getString("key", "");
  p.end();
}

void saveCloud() {
  Preferences p;
  p.begin("sbc", false);
  p.putBool("on", cloud.on);
  p.putString("thing", cloud.thing);
  p.putString("ep", cloud.ep);
  p.putString("cert", cloud.cert);
  p.putString("key", cloud.key);
  p.end();
}

String cloudState() {
  if (!cloudProvisioned()) return "not set up";
  if (!cloud.on) return "off";
  if (cloudUp) return "connected";
  if (cloudErrType) return "can't connect (error " + String(cloudErrType) + "/" + String(cloudErrCode) + ")";
  return "connecting";
}

// JSON-escape a PEM block (keeps the newlines, which jsonStr would turn into spaces)
String jsonPem(const String &s) {
  String o = "\"";
  for (char c : s) {
    if (c == '\n') o += "\\n";
    else if (c == '\r') continue;
    else if (c == '"' || c == '\\') { o += '\\'; o += c; }
    else o += c;
  }
  return o + "\"";
}

String cloudJson() {
  String j = "{\"provisioned\":" + String(cloudProvisioned() ? "true" : "false");
  j += ",\"on\":" + String(cloud.on ? "true" : "false");
  j += ",\"state\":" + jsonStr(cloudState());
  j += ",\"thing\":" + jsonStr(cloud.thing.length() ? cloud.thing : cloudThingName());
  j += ",\"endpoint\":" + jsonStr(cloud.ep);
  j += ",\"sent\":" + String(cloudSent) + ",\"dropped\":" + String(cloudDropped) + "}";
  return j;
}

// ---------------------------------------------------------------- key and certificate request (factory only)
// Makes a new P-256 key and a CSR for CN=<thing>. With Wi-Fi off, the ESP32's random number generator only has
// real entropy once bootloader_random_enable() turns on its noise source, so that's done around key generation.
String cloudMakeCsr(const String &thing, String &keyPem, String &csrPem) {
  bool rfOff = WiFi.getMode() == WIFI_OFF;
  if (rfOff) bootloader_random_enable();
  mbedtls_pk_context pk;
  mbedtls_entropy_context ent;
  mbedtls_ctr_drbg_context drbg;
  mbedtls_x509write_csr req;
  mbedtls_pk_init(&pk);
  mbedtls_entropy_init(&ent);
  mbedtls_ctr_drbg_init(&drbg);
  mbedtls_x509write_csr_init(&req);
  String err;
  static unsigned char buf[1600];
  String pers = "scorebridge-" + thing;
  int rc = mbedtls_ctr_drbg_seed(&drbg, mbedtls_entropy_func, &ent, (const unsigned char *)pers.c_str(), pers.length());
  if (!rc) rc = mbedtls_pk_setup(&pk, mbedtls_pk_info_from_type(MBEDTLS_PK_ECKEY));
  if (!rc) rc = mbedtls_ecp_gen_key(MBEDTLS_ECP_DP_SECP256R1, mbedtls_pk_ec(pk), mbedtls_ctr_drbg_random, &drbg);
  if (!rc) rc = mbedtls_pk_write_key_pem(&pk, buf, sizeof buf);
  if (!rc) keyPem = String((const char *)buf);
  if (!rc) {
    String subject = "CN=" + thing + ",O=ScoreBridge";
    mbedtls_x509write_csr_set_md_alg(&req, MBEDTLS_MD_SHA256);
    mbedtls_x509write_csr_set_key(&req, &pk);
    rc = mbedtls_x509write_csr_set_subject_name(&req, subject.c_str());
  }
  if (!rc) rc = mbedtls_x509write_csr_pem(&req, buf, sizeof buf, mbedtls_ctr_drbg_random, &drbg);
  if (!rc) csrPem = String((const char *)buf);
  if (rc) err = "key/CSR failed (mbedtls -0x" + String(-rc, HEX) + ")";
  memset(buf, 0, sizeof buf);  // the key was in here
  mbedtls_x509write_csr_free(&req);
  mbedtls_ctr_drbg_free(&drbg);
  mbedtls_entropy_free(&ent);
  mbedtls_pk_free(&pk);
  if (rfOff) bootloader_random_disable();
  return err;
}

// base64 of the certificate's DER bytes (one USB line) -> PEM
String derB64ToPem(const String &b64) {
  String pem = "-----BEGIN CERTIFICATE-----\n";
  for (unsigned int i = 0; i < b64.length(); i += 64) pem += b64.substring(i, i + 64) + "\n";
  return pem + "-----END CERTIFICATE-----\n";
}

bool validEndpoint(const String &h) {
  if (h.length() < 4 || h.length() > 120 || h.indexOf('.') < 0) return false;
  for (char c : h)
    if (!isalnum((unsigned char)c) && c != '-' && c != '.') return false;
  return true;
}

// ---------------------------------------------------------------- MQTT client
static void cloudEvent(void *, esp_event_base_t, int32_t id, void *data) {
  esp_mqtt_event_handle_t e = (esp_mqtt_event_handle_t)data;
  switch ((esp_mqtt_event_id_t)id) {
    case MQTT_EVENT_CONNECTED: cloudUp = true; cloudErrType = 0; cloudErrCode = 0; break;
    case MQTT_EVENT_DISCONNECTED: cloudUp = false; break;
    case MQTT_EVENT_ERROR:
      if (e && e->error_handle) {
        cloudErrType = e->error_handle->error_type;
        cloudErrCode = e->error_handle->error_type == MQTT_ERROR_TYPE_CONNECTION_REFUSED
                           ? (int)e->error_handle->connect_return_code
                           : e->error_handle->esp_tls_last_esp_err;
      }
      break;
    default: break;
  }
}

void cloudStop() {
  if (!cloudClient) return;
  xSemaphoreTake(cloudLock, portMAX_DELAY);
  esp_mqtt_client_stop(cloudClient);
  esp_mqtt_client_destroy(cloudClient);
  cloudClient = nullptr;
  cloudUp = false;
  xSemaphoreGive(cloudLock);
}

void cloudStart() {
  if (cloudClient || !cloud.on || !cloudProvisioned() || !validEndpoint(cloud.ep)) return;
  cloudUri = "mqtts://" + cloud.ep + ":443";
  cloudRawTopic = "sb/" + cloud.thing + "/raw";
  cloudStatusTopic = "sb/" + cloud.thing + "/status";
  esp_mqtt_client_config_t c = {};
#if ESP_IDF_VERSION_MAJOR >= 5
  c.broker.address.uri = cloudUri.c_str();
  c.broker.verification.certificate = AMAZON_ROOT_CAS;
  c.broker.verification.alpn_protos = CLOUD_ALPN;
  c.credentials.client_id = cloud.thing.c_str();
  c.credentials.authentication.certificate = cloud.cert.c_str();
  c.credentials.authentication.key = cloud.key.c_str();
  c.session.keepalive = 60;
  c.network.reconnect_timeout_ms = 10000;
  c.network.timeout_ms = 10000;
  c.buffer.size = 2048;
  c.buffer.out_size = 2048;
  c.task.stack_size = 6144;
#else
  c.uri = cloudUri.c_str();
  c.cert_pem = AMAZON_ROOT_CAS;
  c.alpn_protos = CLOUD_ALPN;
  c.client_id = cloud.thing.c_str();
  c.client_cert_pem = cloud.cert.c_str();
  c.client_key_pem = cloud.key.c_str();
  c.keepalive = 60;
  c.reconnect_timeout_ms = 10000;
  c.network_timeout_ms = 10000;
  c.buffer_size = 2048;
  c.out_buffer_size = 2048;
  c.task_stack = 6144;
#endif
  cloudClient = esp_mqtt_client_init(&c);
  if (!cloudClient) return;
  esp_mqtt_client_register_event(cloudClient, (esp_mqtt_event_id_t)ESP_EVENT_ANY_ID, cloudEvent, nullptr);
  esp_mqtt_client_start(cloudClient);
  logln("Cloud: connecting to " + cloud.ep + " as " + cloud.thing);
}

String cloudStatusJson() {
  String j = "{\"fw\":" + jsonStr(FW_VERSION);
  j += ",\"input\":" + jsonStr(INPUT_KEYS[cfg.input]);
  j += ",\"baud\":" + String(cfg.baud);
  j += ",\"bytes_per_sec\":" + String(rateBps);
  j += ",\"last_byte_ms\":" + String(lastByteMs ? millis() - lastByteMs : 0);
  j += ",\"uptime_s\":" + String(millis() / 1000);
  j += ",\"net\":" + jsonStr(ethUp ? "ethernet" : (staUp ? "wifi" : ""));
  j += ",\"dropped\":" + String(cloudDropped) + "}";
  return j;
}

// Its own task, so a slow or stalled upload never holds up the console input, TCP clients or USB.
static void cloudTask(void *) {
  static uint8_t pay[12 + CLOUD_BATCH];
  uint32_t lastStatus = 0;
  for (;;) {
    size_t n = xStreamBufferReceive(cloudBuf, pay + 12, CLOUD_BATCH, pdMS_TO_TICKS(500));
    if (n) {
      TickType_t until = xTaskGetTickCount() + pdMS_TO_TICKS(CLOUD_BATCH_MS);
      while (n < CLOUD_BATCH) {
        TickType_t now = xTaskGetTickCount();
        if ((int32_t)(until - now) <= 0) break;
        size_t m = xStreamBufferReceive(cloudBuf, pay + 12 + n, CLOUD_BATCH - n, until - now);
        if (!m) break;
        n += m;
      }
    }
    xSemaphoreTake(cloudLock, portMAX_DELAY);
    esp_mqtt_client_handle_t cl = cloudClient;
    if (n && cl && cloudUp) {
      uint32_t seq = ++cloudSeq;
      pay[0] = 'S'; pay[1] = 'B'; pay[2] = 1; pay[3] = 0;
      for (int i = 0; i < 4; i++) {
        pay[4 + i] = (uint8_t)(cloudBoot >> (24 - 8 * i));
        pay[8 + i] = (uint8_t)(seq >> (24 - 8 * i));
      }
      if (esp_mqtt_client_publish(cl, cloudRawTopic.c_str(), (const char *)pay, 12 + n, 0, 0) >= 0) cloudSent++;
      else cloudDropped += n;
    }
    if (cl && cloudUp && millis() - lastStatus > CLOUD_STATUS_MS) {
      String s = cloudStatusJson();
      esp_mqtt_client_publish(cl, cloudStatusTopic.c_str(), s.c_str(), s.length(), 0, 0);
      lastStatus = millis();
    }
    xSemaphoreGive(cloudLock);
  }
}

void cloudSetup() {
  loadCloud();
  cloudBoot = esp_random();
  cloudBuf = xStreamBufferCreate(4096, 1);
  cloudLock = xSemaphoreCreateMutex();
  xTaskCreatePinnedToCore(cloudTask, "cloud", 4096, nullptr, 1, nullptr, 0);
}

// From loop(): start once the network is up; hand over console bytes (never blocks; drops when the buffer is full)
void cloudLoop() {
  if (!cloudClient && cloud.on && (ethUp || staUp)) cloudStart();
}

void cloudPush(const uint8_t *buf, size_t n) {
  if (!cloudBuf || !cloudUp) return;
  size_t w = xStreamBufferSend(cloudBuf, buf, n, 0);
  if (w < n) cloudDropped += n - w;
}

// ---------------------------------------------------------------- USB commands (factory tool)
//   @SB CSR thing=sb-<mac> id=<request id>   new key + CSR (same id again = the same CSR, for resent lines)
//   @SB CERT <base64 DER>                    install the signed certificate for the pending key
//   @SB CLOUD on=1|0 [ep=<host>]             turn the cloud link on/off, set the endpoint
//   @SB CLOUD forget                         delete the cloud identity
// Each reply is one JSON object (usbReply). Any command that changes the identity needs physical USB access.
void handleCloudUsb(const String &verb, const String &args) {
  if (verb == "CSR") {
    String thing = argOf(args, "thing"), id = argOf(args, "id");
    if (thing != cloudThingName()) {
      usbReply("{\"ok\":false,\"error\":" + jsonStr("thing must be " + cloudThingName()) + "}");
      return;
    }
    if (!(id.length() && id == cloudPendingId && cloudPendingCsr.length())) {
      String key, csr, err = cloudMakeCsr(thing, key, csr);
      if (err.length()) {
        usbReply("{\"ok\":false,\"error\":" + jsonStr(err) + "}");
        return;
      }
      cloudPendingKey = key;
      cloudPendingCsr = csr;
      cloudPendingId = id;
    }
    usbReply("{\"ok\":true,\"csr\":" + jsonPem(cloudPendingCsr) + "}");
  } else if (verb == "CERT") {
    String b64 = args;
    b64.trim();
    if (!cloudPendingKey.length()) {
      usbReply("{\"ok\":false,\"error\":\"no key waiting for a certificate: run CSR first\"}");
      return;
    }
    if (b64.length() < 200 || b64.length() > 2000) {
      usbReply("{\"ok\":false,\"error\":\"that doesn't look like a certificate\"}");
      return;
    }
    for (char ch : b64)
      if (!isalnum((unsigned char)ch) && ch != '+' && ch != '/' && ch != '=') {
        usbReply("{\"ok\":false,\"error\":\"certificate must be base64\"}");
        return;
      }
    cloudStop();
    cloud.cert = derB64ToPem(b64);
    cloud.key = cloudPendingKey;
    cloud.thing = cloudThingName();
    cloudPendingKey = cloudPendingCsr = cloudPendingId = "";
    saveCloud();
    usbReply("{\"ok\":true,\"cloud\":" + cloudJson() + "}");
  } else {  // CLOUD
    if (argOf(args, "forget").length() || args.indexOf(" forget") >= 0) {
      cloudStop();
      cloud = CloudSettings();
      cloud.ep = CLOUD_DEFAULT_EP;
      saveCloud();
    } else {
      String on = argOf(args, "on"), ep = argOf(args, "ep");
      if (ep.length()) {
        if (!validEndpoint(ep)) {
          usbReply("{\"ok\":false,\"error\":\"endpoint must be a host name\"}");
          return;
        }
        cloud.ep = ep;
      }
      if (on.length()) cloud.on = on == "1" || on == "true";
      cloudStop();  // cloudLoop starts it again with the new settings
      saveCloud();
    }
    usbReply("{\"ok\":true,\"cloud\":" + cloudJson() + "}");
  }
}
