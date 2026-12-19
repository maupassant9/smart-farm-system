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


=======================================================
# ESP32 传感器监控网站（Flask）

本项目使用 Flask + SQLite 接收 ESP32 传感器批量数据，提供实时波形与数据表浏览。此版本增加了管理员登录、退出登录、登录失败次数限制、失败次数提示及自动更新的锁定倒计时。

## 1. 项目结构

```text
项目目录/
├── app.py                  # 使用 app_with_auto_countdown.py 重命名
├── templates/
│   ├── index.html          # 使用 index_with_logout.html 重命名
│   └── tables.html         # 使用 tables_with_logout.html 重命名
└── data/                   # 自动创建，存放 sensor.db
```

请使用上述三个**最新版本**的文件。登录页面直接内嵌在 `app.py` 中，无需另建 `login.html`。保留原来的传感器功能和图表依赖（Chart.js 使用 CDN，浏览器需能访问）。

## 2. 功能总览

### 原有功能
- `POST /api/data`：ESP32 通过请求头 `X-API-Key` 上传 JSON 批量传感器数据；单次最多处理前 500 条。
- `GET /api/readings?minutes=10`：网页获取指定时间范围的传感器数据，按需抽稀，供波形图使用。
- `GET /`：实时波形、传感器数值卡片、时间范围选择、暂停刷新，默认每 10 秒刷新。
- `GET /tables`：SQLite 数据表选择、排序、分页和每页行数选择。
- `GET /health`：健康检查，返回服务状态。
- `KEEP_DAYS`：上传时清理过期读数。

### 本次新增功能
1. **管理员登录**：`GET/POST /login`，用户名由环境变量配置，密码使用 Werkzeug 哈希验证，不在代码中存储明文密码。
2. **访问控制**：未登录访问 `/`、`/tables` 等网页会跳转登录页；访问 `/api/readings` 返回 HTTP 401。`/api/data` 仍独立使用 API Key，`/health` 仍公开。
3. **登录会话**：Flask 签名 Session；Cookie 设置 `HttpOnly`、`SameSite=Lax`，HTTPS 默认启用 `Secure`；会话有效期设置为 12 小时。
4. **退出登录**：波形页和数据表页顶部都有“退出登录”按钮，使用 POST `/logout` 并附带 CSRF Token；退出后清除登录会话并返回登录页。
5. **失败次数限制**：默认同一客户端 IP 在 15 分钟窗口内失败 5 次后锁定 15 分钟。SQLite `login_attempts` 表持久化记录，可跨服务重启保留；成功登录清除该 IP 的失败记录。
6. **失败次数提示**：登录页显示“已失败 N 次，还可尝试 M 次”；锁定时显示失败次数与剩余锁定时间。
7. **自动倒计时**：锁定时登录按钮禁用，浏览器 JavaScript 自动更新剩余秒数；倒计时结束后启用按钮，无需刷新。服务器仍独立校验锁定状态。
8. **安全调整**：生产启动时 `debug=False`，登录成功后重新建立会话；登录表单和退出操作均使用 CSRF Token。

> 当前限流按 `request.remote_addr` 获取 IP。在反向代理后，必须由可信代理正确传递真实客户端地址；否则多个用户可能共用同一限额。该版本没有实现 CAPTCHA、双因素认证或集中式 Redis 限流。

## 3. 环境变量

| 变量 | 是否必需 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `SECRET_KEY` | **必需** | 无 | Flask Session 签名密钥，必须随机且保密。 |
| `ADMIN_PASSWORD_HASH` | **必需** | 无 | 管理员密码哈希，不能直接填明文密码。 |
| `ADMIN_USERNAME` | 否 | `admin` | 管理员登录用户名。 |
| `API_KEY` | **强烈建议显式设置** | `change-me` | ESP32 上传数据的 API Key；不要使用默认值。 |
| `COOKIE_SECURE` | 否 | `1` | `1` 仅通过 HTTPS 发送登录 Cookie；本地纯 HTTP 测试时可设为 `0`。 |
| `MAX_LOGIN_FAILURES` | 否 | `5` | 登录失败次数上限，最小值为 1。 |
| `LOGIN_WINDOW_SECONDS` | 否 | `900` | 失败统计窗口，单位秒，最小值为 60。 |
| `LOGIN_LOCK_SECONDS` | 否 | `900` | 锁定时间，单位秒，最小值为 60。 |
| `DATA_DIR` | 否 | `./data` | SQLite 数据库目录，确保进程可读写并使用持久化存储。 |
| `KEEP_DAYS` | 否 | `30` | 传感器读数保留天数。 |
| `PORT` | 否 | `8000` | 直接执行 `python app.py` 时监听的端口。 |

注意：修改 `SECRET_KEY` 会使旧的登录 Cookie 失效；修改密码哈希后需要重新登录。生产环境应使用 HTTPS，并把密钥放在部署平台的 Environment/Secrets 设置中，而不是提交到代码仓库。

## 4. 生成 `SECRET_KEY` 和 `ADMIN_PASSWORD_HASH`（首次部署必做）

这两个环境变量都**没有默认值**，必须先生成并配置，否则 Flask 程序会拒绝启动。`SECRET_KEY` 用于签名登录 Session，`ADMIN_PASSWORD_HASH` 用于验证管理员登录密码。两者用途不同，不能互换，也不能填写相同内容。

### 第一步：准备 Python 依赖

```bash
python -m pip install Flask
```

### 第二步：生成 `SECRET_KEY`

在终端运行（Linux、macOS、Windows PowerShell 均可）：

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

命令会输出一串随机十六进制字符（64 位字符长度）。**每次运行结果不同**。将输出的完整字符串复制到部署平台的 `SECRET_KEY` 环境变量中；不要把示例值或生成命令本身填进去。

Linux/macOS 手动设置示例（将占位符换成刚生成的结果）：

```bash
export SECRET_KEY='刚生成的完整随机字符串'
```

Windows PowerShell：

```powershell
$env:SECRET_KEY = '刚生成的完整随机字符串'
```

**重要：** 密钥应保密并在服务重启时保持不变；更换后旧登录 Cookie 将失效。不要把真实值提交到 Git 仓库。

### 第三步：生成 `ADMIN_PASSWORD_HASH`

推荐交互式输入密码，避免明文密码进入命令行历史记录：

```bash
python -c "from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass('管理员密码: ')))"
```

终端显示 `管理员密码:` 后输入你希望使用的管理员登录密码，按 Enter。输入时字符可能不显示，这是正常现象。

命令会输出一串密码哈希，例如以 `scrypt:` 开头的字符串。**复制完整输出，包括前缀、分隔符及后面的内容**，作为 `ADMIN_PASSWORD_HASH` 环境变量值。密码哈希不是登录密码：网页登录时仍输入你刚才设置的**原始密码**。

Linux/macOS 手动设置示例：

```bash
export ADMIN_USERNAME='admin'
export ADMIN_PASSWORD_HASH='粘贴完整的密码哈希输出'
```

Windows PowerShell：

```powershell
$env:ADMIN_USERNAME = 'admin'
$env:ADMIN_PASSWORD_HASH = '粘贴完整的密码哈希输出'
```

生成哈希时需要安装 Flask（它依赖 Werkzeug）；不同生成过程的哈希值可能不同，这是正常的。不要把明文密码写进 `app.py` 或 README。

### 第四步：在部署平台配置并重启

1. 打开托管平台的 **Environment / Secrets / 环境变量** 页面。
2. 新增 `SECRET_KEY`，值为第二步生成的随机字符串。
3. 新增 `ADMIN_PASSWORD_HASH`，值为第三步生成的完整密码哈希。
4. 按需新增 `ADMIN_USERNAME`（默认 `admin`）。
5. 另行设置独立的 `API_KEY`，不要与 `SECRET_KEY` 共用。可再次运行第二步的随机字符串生成命令得到新值。
6. 保存设置，重启或重新部署 Flask 服务，再用管理员用户名及原始密码登录。

如果使用 `export` 或 `$env:` 命令，设置仅对当前终端会话及其启动的子进程生效；线上应使用托管平台提供的持久化环境变量设置。

## 5. 配置示例

### Linux/macOS（本地 HTTP 测试）

将占位符替换为刚生成的真实值：

```bash
export SECRET_KEY='填入随机生成的密钥'
export ADMIN_USERNAME='admin'
export ADMIN_PASSWORD_HASH='填入生成的密码哈希'
export API_KEY='填入独立生成的ESP32上传密钥'
export COOKIE_SECURE=0
export MAX_LOGIN_FAILURES=5
export LOGIN_WINDOW_SECONDS=900
export LOGIN_LOCK_SECONDS=900
export DATA_DIR='./data'
export KEEP_DAYS=30
export PORT=8000
python app.py
```

本地浏览器访问 `http://127.0.0.1:8000/`。**线上 HTTPS 部署不要设置 `COOKIE_SECURE=0`**，保持默认值 `1`。

### Windows PowerShell（本地 HTTP 测试）

```powershell
$env:SECRET_KEY = '填入随机生成的密钥'
$env:ADMIN_USERNAME = 'admin'
$env:ADMIN_PASSWORD_HASH = '填入生成的密码哈希'
$env:API_KEY = '填入独立生成的ESP32上传密钥'
$env:COOKIE_SECURE = '0'
$env:MAX_LOGIN_FAILURES = '5'
$env:LOGIN_WINDOW_SECONDS = '900'
$env:LOGIN_LOCK_SECONDS = '900'
python app.py
```

### 托管平台（例如 Cloady）

进入应用的 **Environment / 环境变量** 设置页面，逐项填写上述变量。线上 HTTPS 部署保持 `COOKIE_SECURE=1`，将 `DATA_DIR` 指向持久化、可写入的数据目录，并重新部署或重启应用。不要把真实密钥写入 README 或提交到 Git。

## 6. 启动、接口与使用流程

1. 按第 1 节放置文件，安装 Flask 并配置必需环境变量。
2. 运行 `python app.py`，或按托管平台的 WSGI 启动方式部署。`python app.py` 的内置开发服务器不应作为正式公网生产服务器。
3. 浏览器打开 `/`，未登录时自动跳转 `/login`。
4. 输入 `ADMIN_USERNAME` 和对应明文密码（程序会与 `ADMIN_PASSWORD_HASH` 校验）。
5. 登录后查看波形或点击“数据表 →”；任一页面点击“退出登录”均可结束会话。
6. ESP32 继续使用 `POST /api/data` 上传，无需网页登录，但必须带正确的 `X-API-Key`。

ESP32 上传示例（用真实服务器地址和密钥替换占位符）：

```bash
curl -X POST 'https://你的域名/api/data' \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: 你的ESP32上传密钥' \
  -d '{"device":"esp32","readings":[{"sensor":"temperature","value":23.5,"age_ms":0}]}'
```

## 7. 登录失败与倒计时行为

- 第 1 次失败：提示已失败 1 次、还可尝试 4 次。
- 第 4 次失败：提示已失败 4 次、还可尝试 1 次。
- 第 5 次失败：返回 HTTP 429，锁定 900 秒，页面开始自动倒计时。
- 锁定期间：登录按钮禁用，服务端也会拒绝登录；`Retry-After` 响应头给出剩余秒数。
- 倒计时结束：页面恢复登录按钮；再次提交时由服务器判断是否确实解锁。
- 成功登录：清除当前 IP 的失败记录。

锁定记录在 `data/sensor.db` 的 `login_attempts` 表中。多个用户共用出口 IP 时可能互相影响；这是一项已知限制。

## 8. 故障排查

- **启动时报缺少环境变量**：检查 `SECRET_KEY` 和 `ADMIN_PASSWORD_HASH` 是否配置。
- **输入正确密码仍无法登录**：检查是否正在锁定；确认密码哈希由正确的明文密码生成。
- **登录后马上又回到登录页**：确认 HTTPS 与 `COOKIE_SECURE` 设置匹配，并检查 `SECRET_KEY` 在各进程中一致。
- **ESP32 上传返回 401**：检查请求头 `X-API-Key` 与服务器环境变量 `API_KEY` 是否一致。
- **数据未保存**：检查 `DATA_DIR` 写入权限及持久化存储挂载。
- **倒计时不动**：检查浏览器是否启用 JavaScript，刷新页面后可重新从服务器获取剩余时间。
- **反向代理后的锁定异常**：核对真实客户端 IP 的传递和可信代理配置，不要无条件信任用户传入的 `X-Forwarded-For`。

## 9. 测试与安全说明

此系列修改已进行 Python 语法编译检查，但**尚未完成安装 Flask 后的端到端登录/锁定/浏览器测试**。上线前请在测试环境验证：正常登录、错误密码、连续 5 次失败、HTTP 429、倒计时结束、退出登录、ESP32 上传以及 Cookie 的 HTTPS 行为。

建议在公网部署时进一步增加代理层请求限速、日志监控、强密码与定期备份。当前单管理员方案适用于轻量个人监控站点，并非完整的多用户身份管理系统。
