# ESP32 传感器服务器（Cloady 部署）

## 文件结构
```
app.py                  Flask 服务器（接收数据、SQLite 存储、提供网页）
templates/index.html    波形曲线网页
requirements.txt
Dockerfile
esp32/esp32_sensor/     ESP32 Arduino 程序
```

## 一、部署到 Cloady
1. 把整个文件夹推送到 GitHub 仓库（esp32 文件夹可以一起上传，不影响部署）。
2. Cloady 控制台 → New application → 选择该仓库。
3. Settings：
   - Region：选择标注 Free tier 的区域
   - Resources：≤ 0.5 vCPU、≤ 1 GB 内存、≤ 5 GB 磁盘
   - 端口：8000
   - Environment：
     - `API_KEY` = 自己设一串随机密码
     - `DATA_DIR` = `/data`（如果 Cloady 提供持久化磁盘挂载路径，改成那个路径）
     - `KEEP_DAYS` = `30`（数据保留天数，可选）
4. Deploy，记下分配的 `https://xxx.cloady.io` 地址。

## 二、烧录 ESP32
1. Arduino IDE 安装 ESP32 开发板支持，库管理器安装 **ArduinoJson**（7.x）。
2. 打开 `esp32/esp32_sensor/esp32_sensor.ino`，修改 WiFi、`SERVER_URL`、`API_KEY`。
3. 把 `readSensor()` 换成你自己的传感器代码。
4. 上传，打开串口监视器（115200），看到 `HTTP 200` 即成功。

## 三、本地测试
```bash
pip install -r requirements.txt
API_KEY=test python app.py
curl -X POST http://localhost:8000/api/data -H "X-API-Key: test" \
     -H "Content-Type: application/json" \
     -d '{"device":"test","readings":[{"sensor":"temp","value":25.3}]}'
```
浏览器打开 http://localhost:8000

## 请求量估算（免费套餐每月 100 万次请求）
- ESP32 每 10 秒上传 1 次 ≈ 26 万次/月
- 网页每 10 秒刷新 1 次，一个页面一直开着 ≈ 26 万次/月
不要把 `BATCH_SIZE` 调到 1（每秒上传），否则约 260 万次/月，会超额。
