/*
 * ESP32 传感器上传程序
 * 每 SAMPLE_MS 采集一次，攒够 BATCH_SIZE 条后一次性 HTTPS POST 到 Cloady
 * 需要的库：ArduinoJson（在库管理器里搜索安装，版本 7.x）
 */
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>

// ======== 需要修改的配置 ========
const char* WIFI_SSID = "你的WiFi名称";
const char* WIFI_PASS = "你的WiFi密码";
const char* SERVER_URL = "https://你的应用名.cloady.io/api/data";
const char* API_KEY    = "change-me";      // 和 Cloady 环境变量 API_KEY 保持一致
const char* DEVICE_ID  = "esp32-01";

const uint32_t SAMPLE_MS  = 1000;   // 采样间隔：1 秒
const int      BATCH_SIZE = 10;     // 每 10 条上传一次（约 10 秒一次请求）
const int      SENSOR_PIN = 34;     // 模拟输入引脚（ADC1）
// =================================

struct Reading { float adc; float voltage; uint32_t t; };
Reading buf[BATCH_SIZE * 3];        // 留出余量，网络断开时可以多缓存一些
int count = 0;
uint32_t lastSample = 0;

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("连接 WiFi");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500); Serial.print(".");
  }
  Serial.println(WiFi.status() == WL_CONNECTED ? " 成功" : " 失败");
}

// 在这里换成你自己的传感器读取代码
void readSensor(Reading& r) {
  int raw = analogRead(SENSOR_PIN);
  r.adc = raw;
  r.voltage = raw * 3.3f / 4095.0f;
  r.t = millis();
}

bool upload() {
  connectWiFi();
  if (WiFi.status() != WL_CONNECTED) return false;

  JsonDocument doc;
  doc["device"] = DEVICE_ID;
  JsonArray arr = doc["readings"].to<JsonArray>();
  uint32_t now = millis();
  for (int i = 0; i < count; i++) {
    uint32_t age = now - buf[i].t;   // 这条数据是多少毫秒前采集的
    JsonObject a = arr.add<JsonObject>();
    a["sensor"] = "voltage"; a["value"] = buf[i].voltage; a["age_ms"] = age;
    JsonObject b = arr.add<JsonObject>();
    b["sensor"] = "adc";     b["value"] = buf[i].adc;     b["age_ms"] = age;
  }
  String body;
  serializeJson(doc, body);

  WiFiClientSecure client;
  client.setInsecure();   // 跳过证书校验，入门最简单；正式使用建议改为 setCACert()
  HTTPClient http;
  http.begin(client, SERVER_URL);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-API-Key", API_KEY);
  http.setTimeout(10000);
  int code = http.POST(body);
  Serial.printf("上传 %d 条，HTTP %d %s\n", count, code, http.getString().c_str());
  http.end();
  return code == 200;
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  connectWiFi();
}

void loop() {
  if (millis() - lastSample >= SAMPLE_MS) {
    lastSample = millis();
    if (count < (int)(sizeof(buf) / sizeof(buf[0]))) {
      readSensor(buf[count++]);
    } else {                         // 缓存满了：丢掉最旧的一条
      memmove(buf, buf + 1, sizeof(Reading) * (count - 1));
      readSensor(buf[count - 1]);
    }
  }
  if (count >= BATCH_SIZE) {
    if (upload()) count = 0;         // 上传失败就保留数据，下次再试
  }
}
