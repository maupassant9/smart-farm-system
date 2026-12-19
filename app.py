"""ESP32 传感器服务器
- POST /api/data      ESP32 批量上传数据（需要 API Key）
- GET  /api/readings  网页获取数据
- GET  /              波形曲线网页
"""
import os
from datetime import datetime
import sqlite3
import math
import hashlib
import time
import secrets
from datetime import timedelta
from urllib.parse import urlsplit
from werkzeug.security import check_password_hash
from flask import session, redirect, url_for, render_template_string, abort
from flask import Flask, g, jsonify, render_template, request, session, redirect, url_for, abort
import secrets

DATA_DIR = os.environ.get("DATA_DIR", "./data")
DB_PATH = os.path.join(DATA_DIR, "sensor.db")
API_KEY = os.environ.get("API_KEY", "change-me")          # 在 Cloady 的 Environment 里设置
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", "30"))      # 数据保留天数，防止磁盘写满
MAX_LOGIN_FAILURES = max(1, int(os.environ.get("MAX_LOGIN_FAILURES", "5")))
LOGIN_WINDOW_SECONDS = max(60, int(os.environ.get("LOGIN_WINDOW_SECONDS", "900")))
LOGIN_LOCK_SECONDS = max(60, int(os.environ.get("LOGIN_LOCK_SECONDS", "900")))
MAX_POINTS = 2000                                         # 每次返回给网页的最大点数

os.makedirs(DATA_DIR, exist_ok=True)
app = Flask(__name__)

# 在部署环境中配置 SECRET_KEY、ADMIN_USERNAME、ADMIN_PASSWORD_HASH。
SECRET_KEY = os.environ.get("SECRET_KEY")
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH")
if not SECRET_KEY or not ADMIN_PASSWORD_HASH:
    raise RuntimeError("请设置 SECRET_KEY 和 ADMIN_PASSWORD_HASH 环境变量")
app.config.update(
    SECRET_KEY=SECRET_KEY,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)

LOGIN_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 | 传感器监控</title><style>
body{font-family:system-ui,sans-serif;background:#f2f5fa;min-height:100vh;display:grid;place-items:center;margin:0;color:#172b4d}
main{background:white;padding:2rem;border-radius:14px;box-shadow:0 8px 32px #172b4d18;width:min(340px,85vw)}
h1{font-size:1.4rem}label{display:block;margin-top:1rem}input{box-sizing:border-box;width:100%;padding:.75rem;margin-top:.4rem;border:1px solid #aab6c5;border-radius:7px}
button{margin-top:1.5rem;width:100%;background:#1463c2;color:white;border:0;border-radius:7px;padding:.8rem;cursor:pointer}
button:disabled{opacity:.5;cursor:not-allowed}.error{color:#b42318}.hint{font-size:.9rem;color:#475569} </style></head><body><main><h1>传感器监控登录</h1>
{% if error %}<p class="error" role="alert">{{ error }}</p>{% endif %}
{% if remaining %}
<p class="hint" id="lock-hint" aria-live="off">已失败 {{ failures }} 次，当前已锁定，剩余 <strong id="countdown">{{ remaining }}</strong> 秒。</p>
{% elif hint %}<p class="hint" aria-live="polite">{{ hint }}</p>{% endif %}
<form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<input type="hidden" name="next" value="{{ next_url }}">
<label for="username">用户名</label><input id="username" name="username" autocomplete="username" required autofocus>
<label for="password">密码</label><input id="password" name="password" type="password" autocomplete="current-password" required>
<button id="login-button" type="submit" {% if remaining %}disabled{% endif %}>登录</button></form>
{% if remaining %}<p id="unlock-status" class="hint" role="status">锁定结束后可重新登录。</p>{% endif %}
</main>
<script>
(() => {
  const seconds = {{ remaining | int }};
  if (seconds <= 0) return;
  const countdown = document.getElementById('countdown');
  const button = document.getElementById('login-button');
  const hint = document.getElementById('lock-hint');
  const status = document.getElementById('unlock-status');
  const deadline = Date.now() + seconds * 1000;
  let timer;
  function tick() {
    const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    countdown.textContent = String(left);
    if (left === 0) {
      clearInterval(timer);
      button.disabled = false;
      hint.textContent = '锁定时间已结束，可以重新尝试登录。';
      status.textContent = '请重新输入用户名和密码。';
    }
  }
  tick();
  timer = setInterval(tick, 250);
})();
</script></body></html>"""


def safe_next(target):
    parts = urlsplit(target or "")
    return target if target and target.startswith("/") and not target.startswith("//") and not parts.netloc and not parts.scheme else url_for("index")


@app.before_request
def require_login():
    if request.endpoint in {"login", "upload", "health", "static"}:
        return None
    if not session.get("logged_in"):
        if request.path.startswith("/api/"):
            return jsonify(error="login required"), 401
        return redirect(url_for("login", next=request.full_path if request.query_string else request.path))


def login_state(ip):
    now = time.time()
    row = get_db().execute("SELECT failures, first_failure, locked_until FROM login_attempts WHERE ip=?", (ip,)).fetchone()
    if not row:
        return 0, 0
    if row["locked_until"] > now:
        return row["failures"], max(1, int(row["locked_until"] - now + 0.999))
    if row["first_failure"] + LOGIN_WINDOW_SECONDS <= now or row["locked_until"] > 0:
        return 0, 0
    return row["failures"], 0


def login_attempt(ip, success=False):
    """Atomically update failure counters in SQLite across workers."""
    now = time.time()
    with sqlite3.connect(DB_PATH, timeout=10) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM login_attempts WHERE updated_at < ?", (now - max(LOGIN_WINDOW_SECONDS, LOGIN_LOCK_SECONDS) * 2,))
        row = db.execute("SELECT failures, first_failure, locked_until FROM login_attempts WHERE ip=?", (ip,)).fetchone()
        if row and row[2] > now:
            return row[0], max(1, int(row[2] - now + 0.999))
        if success:
            db.execute("DELETE FROM login_attempts WHERE ip=?", (ip,))
            return 0, 0
        if not row or row[1] + LOGIN_WINDOW_SECONDS <= now or row[2] > 0:
            failures, first = 1, now
        else:
            failures, first = row[0] + 1, row[1]
        locked_until = now + LOGIN_LOCK_SECONDS if failures >= MAX_LOGIN_FAILURES else 0
        db.execute("INSERT INTO login_attempts(ip,failures,first_failure,locked_until,updated_at) VALUES(?,?,?,?,?) "
                   "ON CONFLICT(ip) DO UPDATE SET failures=excluded.failures, first_failure=excluded.first_failure, "
                   "locked_until=excluded.locked_until, updated_at=excluded.updated_at",
                   (ip, failures, first, locked_until, now))
        return failures, LOGIN_LOCK_SECONDS if locked_until else 0


def login_hint(failures, remaining):
    if remaining:
        return f"已失败 {failures} 次，当前已锁定，请在 {remaining} 秒后重试。"
    if failures:
        return f"已失败 {failures} 次，还可尝试 {max(0, MAX_LOGIN_FAILURES - failures)} 次。"
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("logged_in"):
        return redirect(url_for("index"))
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    ip = request.remote_addr or "unknown"
    failures, remaining = login_state(ip)
    error = None
    next_url = safe_next(request.values.get("next"))
    if request.method == "POST":
        if not secrets.compare_digest(request.form.get("csrf_token", ""), session["csrf_token"]):
            abort(400)
        if remaining:
            error = "登录尝试次数过多"
        else:
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            if secrets.compare_digest(username, ADMIN_USERNAME) and check_password_hash(ADMIN_PASSWORD_HASH, password):
                # The atomic operation rechecks the lock to avoid races with other requests.
                _, locked = login_attempt(ip, success=True)
                if not locked:
                    session.clear()
                    session["logged_in"] = True
                    session["csrf_token"] = secrets.token_urlsafe(32)
                    session.permanent = True
                    return redirect(next_url)
            else:
                failures, remaining = login_attempt(ip)
            error = "用户名或密码错误" if not remaining else "登录尝试次数过多"
        failures, remaining = login_state(ip)
    hint = login_hint(failures, remaining)
    response = render_template_string(LOGIN_HTML, error=error, hint=hint, failures=failures, remaining=remaining,
                                      csrf_token=session["csrf_token"], next_url=next_url)
    if remaining:
        return response, 429, {"Retry-After": str(remaining)}
    return response


@app.post("/logout")
def logout():
    if not secrets.compare_digest(request.form.get("csrf_token", ""), session.get("csrf_token", "")):
        abort(400)
    session.clear()
    return redirect(url_for("login"))


@app.context_processor
def auth_template_context():
    return {"logout_csrf_token": session.get("csrf_token", "")}



# ---------- 数据库 ----------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with sqlite3.connect(DB_PATH) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                device TEXT NOT NULL,
                sensor TEXT NOT NULL,
                value  REAL NOT NULL,
                ts     REAL NOT NULL
            )""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_sensor_ts ON readings(sensor, ts)")
        db.execute("""CREATE TABLE IF NOT EXISTS login_attempts (
            ip TEXT PRIMARY KEY, failures INTEGER NOT NULL,
            first_failure REAL NOT NULL, locked_until REAL NOT NULL,
            updated_at REAL NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS sensor_registry (
            device TEXT NOT NULL, sensor TEXT NOT NULL, table_name TEXT NOT NULL UNIQUE,
            PRIMARY KEY (device, sensor)
        )""")

def quote_table(name):
    return '"' + name.replace('"', '""') + '"'


def ensure_sensor_table(db, device, sensor):
    name = f"{device}-{sensor}"
    if len(name) > 128 or name in ('readings', 'sensor_registry', 'login_attempts'):
        raise ValueError('设备/传感器组合名称过长或与系统表冲突')
    # Explicit identifier quoting prevents injection even for arbitrary device names.
    q = quote_table(name)
    db.execute(f"""CREATE TABLE IF NOT EXISTS {q} (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        value REAL NOT NULL, ts REAL NOT NULL
    )""")
    db.execute(f'CREATE INDEX IF NOT EXISTS {quote_table("idx_" + hashlib.sha256(name.encode()).hexdigest()[:24])} ON {q}(ts)')
    db.execute("INSERT OR IGNORE INTO sensor_registry(device,sensor,table_name) VALUES (?,?,?)",
               (device, sensor, name))
    row = db.execute("SELECT table_name FROM sensor_registry WHERE device=? AND sensor=?",
                     (device, sensor)).fetchone()
    if row[0] != name:
        raise ValueError('设备/传感器组合命名冲突')
    return name


def sensor_catalog(db):
    return [dict(r) for r in db.execute(
        "SELECT device,sensor,table_name FROM sensor_registry ORDER BY device,sensor")]


def migrate_legacy_readings():
    """Idempotent one-time copy from old readings into per-sensor tables."""
    with sqlite3.connect(DB_PATH, timeout=30) as db:
        db.execute("BEGIN IMMEDIATE")
        done = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='migration_state'").fetchone()
        if not done:
            db.execute("CREATE TABLE migration_state (name TEXT PRIMARY KEY)")
        if db.execute("SELECT 1 FROM migration_state WHERE name='legacy_readings_v1'").fetchone():
            return
        if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='readings'").fetchone():
            pairs = db.execute("SELECT DISTINCT device,sensor FROM readings").fetchall()
            for device, sensor in pairs:
                name = ensure_sensor_table(db, device, sensor)
                q = quote_table(name)
                db.execute(f"INSERT INTO {q}(value,ts) SELECT value,ts FROM readings WHERE device=? AND sensor=?",
                           (device, sensor))
        db.execute("INSERT INTO migration_state(name) VALUES ('legacy_readings_v1')")



init_db()
with sqlite3.connect(DB_PATH) as _db:
    _db.execute("CREATE TABLE IF NOT EXISTS registered_devices (name TEXT PRIMARY KEY)")
    _db.execute("INSERT OR IGNORE INTO registered_devices(name) SELECT DISTINCT device FROM sensor_registry")
migrate_legacy_readings()
with sqlite3.connect(DB_PATH) as _db:
    _db.execute("INSERT OR IGNORE INTO registered_devices(name) SELECT DISTINCT device FROM sensor_registry")


# ---------- ESP32 上传接口 ----------
@app.post("/api/data")
def upload():
    if request.headers.get("X-API-Key") != API_KEY:
        return jsonify(error="unauthorized"), 401
    body = request.get_json(silent=True) or {}
    device = str(body.get("device", "esp32"))[:64].strip()
    readings = body.get("readings")
    if not device or not isinstance(readings, list) or not readings:
        return jsonify(error="device and non-empty readings required"), 400
    now = time.time()
    db = get_db()
    # Only explicitly registered device/sensor pairs are allowed.
    allowed = {r["sensor"]:r["table_name"] for r in db.execute(
        "SELECT sensor,table_name FROM sensor_registry WHERE device=?", (device,))}
    grouped = {}
    skipped = 0
    for r in readings[:500]:
        try:
            sensor = str(r.get("sensor", "value"))[:64].strip()
            value = float(r["value"])
            age_ms = float(r.get("age_ms", 0))
            if sensor not in allowed or not math.isfinite(value) or not math.isfinite(age_ms) or age_ms < 0:
                skipped += 1
                continue
            grouped.setdefault(sensor, []).append((value, now - age_ms / 1000))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            skipped += 1
    saved = 0
    try:
        for sensor, rows in grouped.items():
            q = quote_table(allowed[sensor])
            db.executemany(f"INSERT INTO {q}(value,ts) VALUES (?,?)", rows)
            db.execute(f"DELETE FROM {q} WHERE ts < ?", (now - KEEP_DAYS * 86400,))
            saved += len(rows)
        db.commit()
    except sqlite3.Error:
        db.rollback()
        return jsonify(error="database error"), 500
    return jsonify(ok=True, saved=saved, skipped=skipped)




# ---------- 网页数据接口 ----------
@app.get("/api/readings")
def readings():
    db = get_db()
    catalog = sensor_catalog(db)
    devices = sorted({r["device"] for r in catalog})
    device = request.args.get("device", "")
    if not device and devices:
        device = devices[0]
    available = [r["sensor"] for r in catalog if r["device"] == device]
    selected = request.args.getlist("sensor")
    if not selected:
        selected = available
    selected = [s for s in dict.fromkeys(selected) if s in available]
    try:
        minutes = max(0.01, min(float(request.args.get("minutes", 10)), KEEP_DAYS * 1440))
    except (ValueError, OverflowError):
        return jsonify(error="invalid minutes"), 400
    since = time.time() - minutes * 60
    result = {}
    for entry in catalog:
        if entry["device"] != device or entry["sensor"] not in selected:
            continue
        q = quote_table(entry["table_name"])
        rows = db.execute(f"SELECT ts,value FROM {q} WHERE ts>=? ORDER BY ts", (since,)).fetchall()
        step = max(1, math.ceil(len(rows) / MAX_POINTS))
        result[entry["sensor"]] = [[r["ts"] * 1000, r["value"]] for r in rows[::step]]
    return jsonify(device=device, devices=devices, available_sensors=available,
                   selected_sensors=selected, sensors=result, server_time=time.time() * 1000)



# ---------- 数据表浏览 ----------
def list_tables(db):
    # Show sensor data tables, not internal metadata or the legacy aggregate table.
    return [r["table_name"] for r in sensor_catalog(db)]



@app.get("/tables")
def tables_page():
    db = get_db()
    tables = list_tables(db)
    table = request.args.get("table") or (tables[0] if tables else None)
    page = max(1, request.args.get("page", 1, type=int))
    per_page = min(200, max(10, request.args.get("per_page", 50, type=int)))
    order = request.args.get("order", "desc")
    start_time_raw = request.args.get("start_time", "").strip()
    end_time_raw = request.args.get("end_time", "").strip()
    error = "请选择起始时间和截止时间后再查询" if not start_time_raw or not end_time_raw else None
    columns, rows, total, pages = [], [], 0, 1
    has_timestamp = False
    start_ts = end_ts = None

    # datetime-local 输入为服务器本地时间；数据库 ts 为 Unix 秒。
    try:
        if start_time_raw:
            start_ts = datetime.fromisoformat(start_time_raw).timestamp()
        if end_time_raw:
            end_ts = datetime.fromisoformat(end_time_raw).timestamp()
        if start_ts is not None and end_ts is not None and start_ts > end_ts:
            error = "起始时间不能晚于截止时间"
    except (ValueError, OverflowError, OSError):
        error = "时间格式不正确，请重新选择"

    if table is not None:
        if table not in tables:
            return "表不存在", 404
        q = '"' + table.replace('"', '""') + '"'
        columns = [c["name"] for c in db.execute(f"PRAGMA table_info({q})")]
        has_timestamp = "ts" in columns
        if not has_timestamp:
            error = "此表没有 ts 时间戳列，无法按时间范围查询，请选择包含 ts 的数据表"
        if not error and has_timestamp:
            conditions = []
            params = []
            if start_ts is not None:
                conditions.append('"ts" >= ?')
                params.append(start_ts)
            if end_ts is not None:
                conditions.append('"ts" <= ?')
                params.append(end_ts)
            where = " WHERE " + " AND ".join(conditions) if conditions else ""
            total = db.execute(f"SELECT COUNT(*) FROM {q}{where}", params).fetchone()[0]
            pages = max(1, (total + per_page - 1) // per_page)
            page = min(page, pages)
            direction = "ASC" if order == "asc" else "DESC"
            rows = db.execute(
                f'SELECT * FROM {q}{where} ORDER BY "ts" {direction}, rowid {direction} LIMIT ? OFFSET ?',
                params + [per_page, (page - 1) * per_page]
            ).fetchall()
            rows = [list(r) for r in rows]

    return render_template("tables.html", tables=tables, table=table,
                           columns=columns, rows=rows, total=total, page=page,
                           pages=pages, per_page=per_page, order=order,
                           start_time=start_time_raw, end_time=end_time_raw,
                           error=error, has_timestamp=has_timestamp)


@app.template_filter("fmt")
def fmt(value, column):
    # ts 列是 Unix 时间戳，转成可读时间
    if column == "ts" and isinstance(value, (int, float)):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))
    if isinstance(value, float):
        return f"{value:.4g}"
    return "NULL" if value is None else value


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.get("/")
def index():
    return render_template("index.html")



# ---------- 设备/传感器注册管理 ----------
def valid_registry_name(name):
    name = str(name).strip()
    if not 1 <= len(name) <= 64 or any(c in name for c in "\x00\n\r"):
        raise ValueError("名称必须为1到64个字符，不能包含换行或空字符")
    return name


def registry_change(db, action, device, sensor="", new_name=""):
    """Perform registration and renaming atomically, preserving sensor history."""
    device = valid_registry_name(device)
    if action in ("add_sensor", "rename_sensor", "delete_sensor"):
        sensor = valid_registry_name(sensor)
    if action in ("rename_device", "rename_sensor"):
        new_name = valid_registry_name(new_name)
    db.execute("BEGIN IMMEDIATE")
    try:
        if action == "add_device":
            db.execute("INSERT INTO registered_devices(name) VALUES (?)", (device,))
        elif action == "add_sensor":
            if not db.execute("SELECT 1 FROM registered_devices WHERE name=?", (device,)).fetchone():
                raise ValueError("请先注册设备")
            table = f"{device}-{sensor}"
            if len(table) > 128:
                raise ValueError("组合名称过长")
            if db.execute("SELECT 1 FROM sensor_registry WHERE table_name=? OR (device=? AND sensor=?)",
                          (table, device, sensor)).fetchone():
                raise ValueError("传感器或表名已存在")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                raise ValueError("数据库中已存在同名表，请更换名称")
            ensure_sensor_table(db, device, sensor)
        elif action == "rename_device":
            if device == new_name:
                raise ValueError("新旧名称相同")
            if not db.execute("SELECT 1 FROM registered_devices WHERE name=?", (device,)).fetchone():
                raise ValueError("设备不存在")
            if db.execute("SELECT 1 FROM registered_devices WHERE name=?", (new_name,)).fetchone():
                raise ValueError("新设备名称已存在")
            records = db.execute("SELECT sensor,table_name FROM sensor_registry WHERE device=?", (device,)).fetchall()
            for record in records:
                target = f"{new_name}-{record['sensor']}"
                if len(target)>128 or db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (target,)).fetchone():
                    raise ValueError("新表名冲突或过长")
            db.execute("UPDATE registered_devices SET name=? WHERE name=?", (new_name, device))
            for record in records:
                target = f"{new_name}-{record['sensor']}"
                db.execute(f"ALTER TABLE {quote_table(record['table_name'])} RENAME TO {quote_table(target)}")
                db.execute("UPDATE sensor_registry SET device=?,table_name=? WHERE device=? AND sensor=?",
                           (new_name, target, device, record['sensor']))
        elif action == "rename_sensor":
            if sensor == new_name:
                raise ValueError("新旧名称相同")
            record = db.execute("SELECT table_name FROM sensor_registry WHERE device=? AND sensor=?",
                                (device, sensor)).fetchone()
            if not record:
                raise ValueError("传感器不存在")
            target = f"{device}-{new_name}"
            if len(target)>128 or db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (target,)).fetchone():
                raise ValueError("新表名冲突或过长")
            db.execute(f"ALTER TABLE {quote_table(record['table_name'])} RENAME TO {quote_table(target)}")
            db.execute("UPDATE sensor_registry SET sensor=?,table_name=? WHERE device=? AND sensor=?",
                       (new_name, target, device, sensor))
        elif action == "delete_sensor":
            row = db.execute("SELECT table_name FROM sensor_registry WHERE device=? AND sensor=?",
                             (device, sensor)).fetchone()
            if row is None:
                raise ValueError("传感器不存在")
            # Name comes from the registry, not an untrusted table-name field.
            db.execute(f"DROP TABLE {quote_table(row['table_name'])}")
            db.execute("DELETE FROM sensor_registry WHERE device=? AND sensor=?", (device, sensor))
        elif action == "delete_device":
            if not db.execute("SELECT 1 FROM registered_devices WHERE name=?", (device,)).fetchone():
                raise ValueError("设备不存在")
            rows = db.execute("SELECT table_name FROM sensor_registry WHERE device=?", (device,)).fetchall()
            for row in rows:
                db.execute(f"DROP TABLE {quote_table(row['table_name'])}")
            db.execute("DELETE FROM sensor_registry WHERE device=?", (device,))
            db.execute("DELETE FROM registered_devices WHERE name=?", (device,))
        else:
            raise ValueError("未知操作")
        db.commit()
    except Exception:
        db.rollback()
        raise


@app.route("/devices", methods=["GET", "POST"])
def manage_registry():
    # This administrative page is never accessible without a logged-in session.
    if not session.get("logged_in"):
        return redirect(url_for("login", next=request.path))
    db = get_db()
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    message = request.args.get("message", "")
    error = None
    if request.method == "POST":
        if not secrets.compare_digest(request.form.get("csrf_token", ""), session["csrf_token"]):
            abort(400)
        action = request.form.get("action", "")
        if action in ("delete_device", "delete_sensor"):
            expected = request.form.get("device", "").strip()
            if action == "delete_sensor":
                expected += "/" + request.form.get("sensor", "").strip()
            if request.form.get("confirmation", "") != expected:
                abort(400, description="删除确认名称不匹配")
        try:
            registry_change(db, request.form.get("action", ""),
                            request.form.get("device", ""),
                            request.form.get("sensor", ""),
                            request.form.get("new_name", ""))
            return redirect(url_for("manage_registry", message="保存成功"))
        except (ValueError, sqlite3.IntegrityError, sqlite3.OperationalError) as exc:
            error = str(exc)
    devices = [r["name"] for r in db.execute("SELECT name FROM registered_devices ORDER BY name")]
    return render_template("devices.html", devices=devices, registry=sensor_catalog(db),
                           csrf_token=session["csrf_token"], message=message, error=error)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), debug=False)
