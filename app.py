"""ESP32 传感器服务器
- POST /api/data      ESP32 批量上传数据（需要 API Key）
- GET  /api/readings  网页获取数据
- GET  /              波形曲线网页
"""
import os
import sqlite3
import time
import secrets
from datetime import timedelta
from urllib.parse import urlsplit
from werkzeug.security import check_password_hash
from flask import session, redirect, url_for, render_template_string, abort
from flask import Flask, g, jsonify, render_template, request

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


init_db()


# ---------- ESP32 上传接口 ----------
@app.post("/api/data")
def upload():
    if request.headers.get("X-API-Key") != API_KEY:
        return jsonify(error="unauthorized"), 401

    body = request.get_json(silent=True) or {}
    device = str(body.get("device", "esp32"))[:64]
    readings = body.get("readings")
    if not isinstance(readings, list) or not readings:
        return jsonify(error="readings must be a non-empty list"), 400

    now = time.time()
    rows = []
    for r in readings[:500]:
        try:
            sensor = str(r.get("sensor", "value"))[:64]
            value = float(r["value"])
            # ESP32 没有准确时钟：用 age_ms 表示“这条数据是多少毫秒前采集的”
            ts = now - float(r.get("age_ms", 0)) / 1000.0
        except (KeyError, TypeError, ValueError):
            continue
        rows.append((device, sensor, value, ts))

    db = get_db()
    db.executemany("INSERT INTO readings(device, sensor, value, ts) VALUES (?,?,?,?)", rows)
    db.execute("DELETE FROM readings WHERE ts < ?", (now - KEEP_DAYS * 86400,))
    db.commit()
    return jsonify(ok=True, saved=len(rows))


# ---------- 网页数据接口 ----------
@app.get("/api/readings")
def readings():
    minutes = min(float(request.args.get("minutes", 10)), KEEP_DAYS * 1440)
    since = time.time() - minutes * 60
    db = get_db()
    sensors = [r["sensor"] for r in db.execute(
        "SELECT DISTINCT sensor FROM readings WHERE ts >= ?", (since,))]

    result = {}
    for s in sensors:
        rows = db.execute(
            "SELECT ts, value FROM readings WHERE sensor=? AND ts>=? ORDER BY ts",
            (s, since)).fetchall()
        step = max(1, len(rows) // MAX_POINTS)          # 数据太多时抽稀
        result[s] = [[r["ts"] * 1000, r["value"]] for r in rows[::step]]
    return jsonify(sensors=result, server_time=time.time() * 1000)


# ---------- 数据表浏览 ----------
def list_tables(db):
    rows = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    return [r["name"] for r in rows]


@app.get("/tables")
def tables_page():
    db = get_db()
    tables = list_tables(db)
    table = request.args.get("table") or (tables[0] if tables else None)
    page = max(1, request.args.get("page", 1, type=int))
    per_page = min(200, max(10, request.args.get("per_page", 50, type=int)))
    order = request.args.get("order", "desc")

    columns, rows, total, pages = [], [], 0, 1
    if table is not None:
        if table not in tables:                      # 表名只能从已有的表里选，防止 SQL 注入
            return "表不存在", 404
        q = '"' + table.replace('"', '""') + '"'     # 安全地引用表名
        columns = [c["name"] for c in db.execute(f"PRAGMA table_info({q})")]
        total = db.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0]
        pages = max(1, (total + per_page - 1) // per_page)
        page = min(page, pages)
        direction = "ASC" if order == "asc" else "DESC"
        rows = db.execute(
            f"SELECT * FROM {q} ORDER BY rowid {direction} LIMIT ? OFFSET ?",
            (per_page, (page - 1) * per_page)).fetchall()
        rows = [list(r) for r in rows]

    return render_template("tables.html", tables=tables, table=table,
                           columns=columns, rows=rows, total=total, page=page,
                           pages=pages, per_page=per_page, order=order)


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


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), debug=False)
