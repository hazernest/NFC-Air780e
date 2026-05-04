// NFC Tag Reader + Air780E LTE - ESP32 NodeMCU-32S
// NFC I2C : SDA=GPIO21, SCL=GPIO22
// Air780E  : TX->GPIO18 (ESP RX), RX->GPIO19 (ESP TX), VCC=External 5V 2A
// LEDs     : GPIO2 (LED1), GPIO4 (LED2)
//
// Serial protocol (pipe-delimited, 115200 baud):
//   ESP32 -> PC : NFC|TAG|<uid>  LTE|TX|<cmd>  LTE|RX|<resp>  LOG|<msg>
//   PC -> ESP32 : AT|<cmd>  LED|<1|2>|<ON|OFF|TOGGLE>  PING

#include <Wire.h>
#include <PN532_I2C.h>
#include <PN532.h>
#include "esp_task_wdt.h"

#define SDA_PIN    21
#define SCL_PIN    22
#define LED_PIN1    2
#define LED_PIN2    4
#define AIR_RX_PIN 18
#define AIR_TX_PIN 19

#define AIR_BAUD   115200
#define APN        "internet"
#define SERVER_URL "http://yourserver.com/api/nfc"

PN532_I2C pn532_i2c(Wire);
PN532 nfc(pn532_i2c);

bool lteReady = false;

String tagId1 = "FA5F991A";
String tagId2 = "390BB6B0";

// =========================================================
// AT COMMAND HELPER
// =========================================================
String sendAT(const String& cmd, uint32_t timeout = 3000) {
  while (Serial2.available()) Serial2.read();
  Serial2.println(cmd);
  Serial.println("LTE|TX|" + cmd);

  String resp = "";
  uint32_t start = millis();
  while (millis() - start < timeout) {
    while (Serial2.available()) {
      char c = Serial2.read();
      resp += c;
    }
    if (resp.indexOf("OK") != -1 || resp.indexOf("ERROR") != -1) break;
  }
  resp.trim();
  Serial.println("LTE|RX|" + resp);
  return resp;
}

bool waitForResponse(const String& target, uint32_t timeout = 10000) {
  String resp = "";
  uint32_t start = millis();
  while (millis() - start < timeout) {
    while (Serial2.available()) resp += (char)Serial2.read();
    if (resp.indexOf(target) != -1) return true;
  }
  return false;
}

// =========================================================
// AIR780E INIT
// =========================================================
bool initAir780E() {
  Serial.println("LTE|INIT");

  if (sendAT("AT").indexOf("OK") == -1) {
    Serial.println("LTE|ERROR|No response � check wiring and power supply");
    return false;
  }

  sendAT("ATE0");
  sendAT("AT+CMEE=2");

  String sim = sendAT("AT+CPIN?");
  if (sim.indexOf("READY") == -1) {
    Serial.println("LTE|ERROR|SIM not ready � check SIM card");
    return false;
  }
  Serial.println("LTE|SIM|OK");

  Serial.println("LTE|NET|searching");
  for (int i = 0; i < 15; i++) {
    String reg = sendAT("AT+CREG?");
    if (reg.indexOf(",1") != -1 || reg.indexOf(",5") != -1) {
      Serial.println("LTE|NET|registered");
      break;
    }
    if (i == 14) {
      Serial.println("LTE|ERROR|Network registration timeout");
      return false;
    }
    delay(2000);
  }

  sendAT("AT+CGDCONT=1,\"IP\",\"" + String(APN) + "\"");
  sendAT("AT+CGACT=1,1", 10000);

  String ipResp = sendAT("AT+CGPADDR=1");
  // Parse IP from response e.g. +CGPADDR: 1,"10.0.0.1"
  int q1 = ipResp.indexOf('"');
  int q2 = ipResp.lastIndexOf('"');
  String ip = (q1 != -1 && q2 > q1) ? ipResp.substring(q1+1, q2) : ipResp;
  Serial.println("LTE|IP|" + ip);

  Serial.println("LTE|READY");
  return true;
}

// =========================================================
// SEND TAG EVENT VIA HTTP POST
// =========================================================
void sendTagEvent(const String& tagId) {
  if (!lteReady) {
    Serial.println("LTE|ERROR|LTE not ready — skipping HTTP POST for " + tagId);
    return;
  }

  Serial.println("LTE|SENDING|" + tagId);

  String body = "{\"tag\":\"" + tagId + "\"}";
  int bodyLen = body.length();

  String initResp = sendAT("AT+HTTPINIT");
  if (initResp.indexOf("OK") == -1 && initResp.indexOf("already") == -1) {
    Serial.println("LTE|ERROR|HTTPINIT failed — " + initResp);
    sendAT("AT+HTTPTERM");
    return;
  }

  sendAT("AT+HTTPPARA=\"URL\",\"" + String(SERVER_URL) + "\"");
  sendAT("AT+HTTPPARA=\"CONTENT\",\"application/json\"");

  Serial2.println("AT+HTTPDATA=" + String(bodyLen) + ",5000");
  if (waitForResponse("DOWNLOAD", 3000)) {
    Serial2.print(body);
    delay(500);
    waitForResponse("OK", 3000);
  }

  sendAT("AT+HTTPACTION=1", 10000);

  // Wait for +HTTPACTION: method,status,datalen
  String actionResp = "";
  uint32_t t = millis();
  while (millis() - t < 10000) {
    while (Serial2.available()) actionResp += (char)Serial2.read();
    if (actionResp.indexOf("+HTTPACTION") != -1) break;
  }
  actionResp.trim();
  if (actionResp.length() > 0) Serial.println("LTE|RX|" + actionResp);

  sendAT("AT+HTTPTERM");

  // Parse HTTP status code from +HTTPACTION: 1,200,xx
  int comma1 = actionResp.indexOf(',');
  int comma2 = actionResp.indexOf(',', comma1 + 1);
  if (comma1 != -1 && comma2 != -1) {
    String httpCode = actionResp.substring(comma1 + 1, comma2);
    httpCode.trim();
    if (httpCode == "200" || httpCode == "201") {
      Serial.println("LTE|SENT|" + tagId + "|" + httpCode);
    } else {
      Serial.println("LTE|ERROR|HTTP " + httpCode + " for tag " + tagId);
    }
  } else {
    Serial.println("LTE|ERROR|No HTTP response for tag " + tagId);
  }
}

// =========================================================
// COMMAND HANDLER (PC -> ESP32)
// =========================================================
void handleCommands() {
  if (!Serial.available()) return;

  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  if (cmd.length() == 0) return;

  if (cmd == "PING") {
    Serial.println("LOG|PONG");

  } else if (cmd.startsWith("AT|")) {
    // Forward raw AT command to Air780E
    String atCmd = cmd.substring(3);
    sendAT(atCmd, 5000);

  } else if (cmd.startsWith("LED|")) {
    // LED|1|ON  LED|2|OFF  LED|1|TOGGLE
    int p1 = cmd.indexOf('|');
    int p2 = cmd.indexOf('|', p1 + 1);
    if (p2 != -1) {
      int ledNum  = cmd.substring(p1 + 1, p2).toInt();
      String action = cmd.substring(p2 + 1);
      int pin = (ledNum == 1) ? LED_PIN1 : LED_PIN2;

      if      (action == "ON")     digitalWrite(pin, HIGH);
      else if (action == "OFF")    digitalWrite(pin, LOW);
      else if (action == "TOGGLE") digitalWrite(pin, !digitalRead(pin));

      Serial.println("LED|" + String(ledNum) + "|" + (digitalRead(pin) ? "ON" : "OFF"));
    }

  } else {
    Serial.println("LOG|Unknown command: " + cmd);
  }
}

// =========================================================
// SETUP
// =========================================================
void setup() {
  Serial.begin(115200);
  esp_task_wdt_deinit();

  pinMode(LED_PIN1, OUTPUT);
  pinMode(LED_PIN2, OUTPUT);
  digitalWrite(LED_PIN1, LOW);
  digitalWrite(LED_PIN2, LOW);

  Serial2.begin(AIR_BAUD, SERIAL_8N1, AIR_RX_PIN, AIR_TX_PIN);
  delay(1000);

  Wire.begin(SDA_PIN, SCL_PIN);
  delay(100);

  Serial.println("LOG|System initialized");

  nfc.begin();
  uint32_t versiondata = nfc.getFirmwareVersion();
  while (!versiondata) {
    Serial.println("LOG|NFC not found � check wiring and DIP switch");
    delay(2000);
    versiondata = nfc.getFirmwareVersion();
  }

  String fwVer = String((versiondata >> 16) & 0xFF) + "." + String((versiondata >> 8) & 0xFF);
  Serial.println("NFC|FOUND|PN532|" + fwVer);
  nfc.SAMConfig();

  lteReady = initAir780E();
  if (!lteReady) {
    Serial.println("LTE|ERROR|LTE unavailable � NFC still active");
  }

  Serial.println("LOG|Waiting for NFC tag");
}

// =========================================================
// PASSIVE AIR780E READER
// Forwards any unsolicited output from Air780E to Serial
// =========================================================
void readAir780E() {
  static String buf = "";
  while (Serial2.available()) {
    char c = Serial2.read();
    if (c == '\n') {
      buf.trim();
      if (buf.length() > 0) {
        Serial.println("LTE|RX|" + buf);
      }
      buf = "";
    } else if (c != '\r') {
      buf += c;
    }
  }
}

// =========================================================
// LOOP
// =========================================================
void loop() {
  handleCommands();
  readAir780E();

  uint8_t uid[7];
  uint8_t uidLength;

  if (nfc.readPassiveTargetID(PN532_MIFARE_ISO14443A, uid, &uidLength, 500)) {
    String tagId = "";
    for (uint8_t i = 0; i < uidLength; i++) {
      if (uid[i] < 0x10) tagId += "0";
      tagId += String(uid[i], HEX);
    }
    tagId.toUpperCase();

    Serial.println("NFC|TAG|" + tagId);
    sendTagEvent(tagId);

    if (tagId == tagId1) {
      digitalWrite(LED_PIN1, !digitalRead(LED_PIN1));
      Serial.println("LED|1|" + String(digitalRead(LED_PIN1) ? "ON" : "OFF"));
      delay(1000);
    }
    if (tagId == tagId2) {
      digitalWrite(LED_PIN2, !digitalRead(LED_PIN2));
      Serial.println("LED|2|" + String(digitalRead(LED_PIN2) ? "ON" : "OFF"));
      delay(1000);
    }
  }
}
