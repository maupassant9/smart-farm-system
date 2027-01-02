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
from datetime import datetime
import secrets
from datetime import timedelta
from urllib.parse import urlsplit
from werkzeug.security import check_password_hash
from flask import Flask, g, jsonify, render_template, request, session, redirect, url_for, abort
import secrets
from switch_extension import install_switches
from farm_map_extension import install_farm_map
from farm_map_view_extension import install_farm_map_view
from i18n import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    LANGUAGE_OPTIONS,
    SUPPORTED_LANGUAGES,
    client_catalog,
    get_locale,
    locale_code,
    t,
)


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
install_switches(app, DB_PATH)
install_farm_map(app, DB_PATH)
install_farm_map_view(app, DB_PATH)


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

def safe_next(target):
    parts = urlsplit(target or "")
    return target if target and target.startswith("/") and not target.startswith("//") and not parts.netloc and not parts.scheme else "/farm-overview"


@app.post("/language")
def set_language():
    language = request.form.get("lang", "")
    if language not in SUPPORTED_LANGUAGES:
        abort(400)
    response = redirect(safe_next(request.form.get("next")))
    response.set_cookie(
        COOKIE_NAME,
        language,
        max_age=COOKIE_MAX_AGE,
        samesite="Lax",
        secure=app.config.get("SESSION_COOKIE_SECURE", True),
        httponly=True,
        path="/",
    )
    return response


@app.before_request
def require_login():
    if request.endpoint in {"login", "upload", "health", "static", "device_switch_commands", "device_switch_ack", "device_switch_report", "device_analog_commands", "device_analog_ack", "device_analog_report", "set_language"}:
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
        return t("messages.login_locked_hint", failures=failures, remaining=remaining)
    if failures:
        return t("messages.login_remaining_hint", failures=failures, remaining=max(0, MAX_LOGIN_FAILURES - failures))
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("logged_in"):
        return redirect("/farm-overview")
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
            error = t("messages.login_too_many")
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
            error = t("messages.login_invalid") if not remaining else t("messages.login_too_many")
        failures, remaining = login_state(ip)
    hint = login_hint(failures, remaining)
    response = render_template("login.html", error=error, hint=hint, failures=failures, remaining=remaining,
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


@app.context_processor
def i18n_template_context():
    return {
        "t": t,
        "current_lang": get_locale(),
        "html_lang": locale_code(),
        "languages": LANGUAGE_OPTIONS,
        "client_catalog": client_catalog(),
    }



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
            device TEXT NOT NULL, sensor TEXT NOT NULL,
            PRIMARY KEY (device, sensor)
        )""")

def quote_table(name):
    return '"' + name.replace('"', '""') + '"'


def ensure_sensor_table(db, device, sensor):
    """Register a device/sensor pair without creating any measurement table."""
    db.execute("INSERT INTO sensor_registry(device,sensor) VALUES (?,?)", (device,sensor))
    return (device,sensor)




def sensor_catalog(db):
    return [dict(r) for r in db.execute(
        "SELECT device,sensor FROM sensor_registry ORDER BY device,sensor")]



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
with sqlite3.connect(DB_PATH) as _db:
    _db.execute("INSERT OR IGNORE INTO registered_devices(name) SELECT DISTINCT device FROM sensor_registry")



def migrate_device_types():
    """Idempotent classification of existing devices, preserving registrations."""
    with sqlite3.connect(DB_PATH, timeout=30) as db:
        columns = {r[1] for r in db.execute("PRAGMA table_info(registered_devices)")}
        if 'device_type' not in columns:
            db.execute("ALTER TABLE registered_devices ADD COLUMN device_type TEXT")
        db.execute("INSERT OR IGNORE INTO registered_devices(name) SELECT DISTINCT device FROM registered_switches")
        db.execute("""UPDATE registered_devices SET device_type = CASE
            WHEN EXISTS(SELECT 1 FROM sensor_registry s WHERE s.device=registered_devices.name)
             AND EXISTS(SELECT 1 FROM registered_switches w WHERE w.device=registered_devices.name) THEN 'mixed'
            WHEN EXISTS(SELECT 1 FROM registered_switches w WHERE w.device=registered_devices.name) THEN 'output'
            ELSE 'input' END WHERE device_type IS NULL OR device_type NOT IN ('input','output','mixed')""")
migrate_device_types()

def migrate_to_single_table():
    """Idempotently import historical per-sensor tables, if any, into readings."""
    with sqlite3.connect(DB_PATH,timeout=30) as db:
        db.execute("BEGIN IMMEDIATE")
        # Old installations are imported before schema cleanup.
        db.execute("CREATE INDEX IF NOT EXISTS idx_readings_device_sensor_ts ON readings(device,sensor,ts)")


def normalize_registry_schema():
    """One-time safe upgrade: migrate old sensor tables then remove obsolete column."""
    with sqlite3.connect(DB_PATH,timeout=30) as db:
        db.execute("BEGIN IMMEDIATE")
        columns=[r[1] for r in db.execute("PRAGMA table_info(sensor_registry)")]
        if "table_name" not in columns:
            db.execute("DROP TABLE IF EXISTS single_table_migration")
            return
        db.execute("CREATE TABLE IF NOT EXISTS single_table_migration (table_name TEXT PRIMARY KEY)")
        for device,sensor,name in db.execute("SELECT device,sensor,table_name FROM sensor_registry").fetchall():
            if db.execute("SELECT 1 FROM single_table_migration WHERE table_name=?",(name,)).fetchone():
                continue
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone():
                q=quote_table(name)
                db.execute(f"INSERT INTO readings(device,sensor,value,ts) SELECT ?,?,value,ts FROM {q}",(device,sensor))
            db.execute("INSERT INTO single_table_migration(table_name) VALUES(?)",(name,))
        db.execute("CREATE TABLE sensor_registry_new (device TEXT NOT NULL, sensor TEXT NOT NULL, PRIMARY KEY(device,sensor))")
        db.execute("INSERT INTO sensor_registry_new(device,sensor) SELECT device,sensor FROM sensor_registry")
        db.execute("DROP TABLE sensor_registry")
        db.execute("ALTER TABLE sensor_registry_new RENAME TO sensor_registry")
        db.execute("DROP TABLE IF EXISTS single_table_migration")

normalize_registry_schema()

migrate_to_single_table()

# ---------- ESP32 上传接口 ----------
@app.post("/api/data")
def upload():
    if request.headers.get("X-API-Key") != API_KEY:
        return jsonify(error="unauthorized"),401
    body=request.get_json(silent=True) or {}
    device=str(body.get("device","esp32"))[:64].strip()
    incoming=body.get("readings")
    if not device or not isinstance(incoming,list) or not incoming:
        return jsonify(error="device and non-empty readings required"),400
    db=get_db()
    allowed={r[0] for r in db.execute("SELECT sensor FROM sensor_registry WHERE device=?",(device,))}
    now=time.time(); rows=[]; skipped=0
    for item in incoming[:500]:
        try:
            sensor=str(item.get("sensor","value"))[:64].strip()
            value=float(item["value"]); age=float(item.get("age_ms",0))
            if sensor not in allowed or not math.isfinite(value) or not math.isfinite(age) or age<0:
                skipped+=1;continue
            rows.append((device,sensor,value,now-age/1000))
        except (AttributeError,KeyError,ValueError,TypeError,OverflowError):
            skipped+=1
    try:
        db.executemany("INSERT INTO readings(device,sensor,value,ts) VALUES(?,?,?,?)",rows)
        db.execute("DELETE FROM readings WHERE ts < ?",(now-KEEP_DAYS*86400,))
        db.commit()
    except sqlite3.Error:
        db.rollback();return jsonify(error="database error"),500
    return jsonify(ok=True,saved=len(rows),skipped=skipped)





# ---------- 网页数据接口 ----------
@app.get("/api/readings")
def readings():
    db=get_db(); catalog=sensor_catalog(db)
    devices=sorted({r["device"] for r in catalog})
    device=request.args.get("device","")
    if not device and devices: device=devices[0]
    available=[r["sensor"] for r in catalog if r["device"]==device]
    selected=request.args.getlist("sensor") or available
    selected=[x for x in dict.fromkeys(selected) if x in available]
    try:
        minutes=float(request.args.get("minutes",10))
        if not math.isfinite(minutes): raise ValueError()
        minutes=max(.01,min(minutes,KEEP_DAYS*1440))
    except (ValueError,OverflowError):return jsonify(error="invalid minutes"),400
    since=time.time()-minutes*60
    result={}
    for sensor in selected:
        rows=db.execute("SELECT ts,value FROM readings WHERE device=? AND sensor=? AND ts>=? ORDER BY ts",(device,sensor,since)).fetchall()
        step=max(1,math.ceil(len(rows)/MAX_POINTS))
        result[sensor]=[[r["ts"]*1000,r["value"]] for r in rows[::step]]
    return jsonify(device=device,devices=devices,available_sensors=available,
                   selected_sensors=selected,sensors=result,server_time=time.time()*1000)




# ---------- 数据表浏览 ----------
def list_tables(db):
    return ["readings"]




@app.get("/tables")
def tables_page():
    db=get_db(); tables=["readings"]; table="readings"
    page=max(1,request.args.get("page",1,type=int))
    per_page=min(200,max(10,request.args.get("per_page",50,type=int)))
    order=request.args.get("order","desc")
    device=request.args.get("device","").strip()
    sensor=request.args.get("sensor","").strip()
    start_time=request.args.get("start_time","").strip()
    end_time=request.args.get("end_time","").strip()
    error=None; conditions=[]; params=[]
    if device: conditions.append("device=?");params.append(device)
    if sensor: conditions.append("sensor=?");params.append(sensor)
    try:
        start_ts=datetime.fromisoformat(start_time).timestamp() if start_time else None
        end_ts=datetime.fromisoformat(end_time).timestamp() if end_time else None
        if start_ts is not None and end_ts is not None and start_ts>end_ts:
            raise ValueError(t("messages.time_range_invalid"))
        if start_ts is not None:conditions.append("ts>=?");params.append(start_ts)
        if end_ts is not None:conditions.append("ts<=?");params.append(end_ts)
    except (ValueError,OverflowError,OSError) as exc:error=str(exc)
    where=" WHERE "+" AND ".join(conditions) if conditions else ""
    columns=["id","device","sensor","value","ts"]
    total=0;pages=1;rows=[]
    if not error:
        total=db.execute("SELECT COUNT(*) FROM readings"+where,params).fetchone()[0]
        pages=max(1,(total+per_page-1)//per_page);page=min(page,pages)
        direction="ASC" if order=="asc" else "DESC"
        rows=[list(r) for r in db.execute("SELECT id,device,sensor,value,ts FROM readings"+where+
              f" ORDER BY ts {direction},id {direction} LIMIT ? OFFSET ?",params+[per_page,(page-1)*per_page])]
    catalog=sensor_catalog(db)
    devices=sorted({r["device"] for r in catalog})
    sensors=sorted({r["sensor"] for r in catalog if not device or r["device"]==device})
    return render_template("tables.html",tables=tables,table=table,columns=columns,rows=rows,
        total=total,page=page,pages=pages,per_page=per_page,order=order,
        device=device,sensor=sensor,devices=devices,sensors=sensors,
        start_time=start_time,end_time=end_time,error=error)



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
        raise ValueError(t("messages.name_invalid"))
    return name


def registry_change(db,action,device,sensor="",new_name="",device_type=""):
    device=valid_registry_name(device)
    if action in ("add_sensor","rename_sensor","delete_sensor"):sensor=valid_registry_name(sensor)
    if action in ("rename_device","rename_sensor"):new_name=valid_registry_name(new_name)
    db.execute("BEGIN IMMEDIATE")
    try:
        if action=="add_device":
            if device_type not in ('input','output','mixed'):
                raise ValueError(t('messages.device_type_invalid'))
            db.execute("INSERT INTO registered_devices(name,device_type) VALUES(?,?)",(device,device_type))
        elif action=="add_sensor":
            if not db.execute("SELECT 1 FROM registered_devices WHERE name=?",(device,)).fetchone():raise ValueError(t("messages.register_device_first"))
            if db.execute("SELECT device_type FROM registered_devices WHERE name=?",(device,)).fetchone()[0] not in ('input','mixed'):
                raise ValueError(t('messages.device_type_forbidden'))
            ensure_sensor_table(db,device,sensor)
        elif action=="rename_device":
            if device==new_name:raise ValueError(t("messages.same_name"))
            if not db.execute("SELECT 1 FROM registered_devices WHERE name=?",(device,)).fetchone():raise ValueError(t("messages.device_not_found"))
            if db.execute("SELECT 1 FROM registered_devices WHERE name=?",(new_name,)).fetchone():raise ValueError(t("messages.device_exists"))
            db.execute("UPDATE registered_devices SET name=? WHERE name=?",(new_name,device))
            db.execute("UPDATE readings SET device=? WHERE device=?",(new_name,device))
            db.execute("UPDATE sensor_registry SET device=? WHERE device=?",(new_name,device))
            db.execute("UPDATE registered_switches SET device=? WHERE device=?",(new_name,device))
            db.execute("UPDATE registered_analogs SET device=? WHERE device=?",(new_name,device))
        elif action=="rename_sensor":
            if sensor==new_name:raise ValueError(t("messages.same_name"))
            if not db.execute("SELECT 1 FROM sensor_registry WHERE device=? AND sensor=?",(device,sensor)).fetchone():raise ValueError(t("messages.sensor_not_found"))
            if db.execute("SELECT 1 FROM sensor_registry WHERE device=? AND sensor=?",(device,new_name)).fetchone():raise ValueError(t("messages.sensor_exists"))
            db.execute("UPDATE readings SET sensor=? WHERE device=? AND sensor=?",(new_name,device,sensor))
            db.execute("UPDATE sensor_registry SET sensor=? WHERE device=? AND sensor=?",(new_name,device,sensor))
        elif action=="delete_sensor":
            if not db.execute("SELECT 1 FROM sensor_registry WHERE device=? AND sensor=?",(device,sensor)).fetchone():raise ValueError(t("messages.sensor_not_found"))
            db.execute("DELETE FROM readings WHERE device=? AND sensor=?",(device,sensor))
            db.execute("DELETE FROM sensor_registry WHERE device=? AND sensor=?",(device,sensor))
        elif action=="delete_device":
            if not db.execute("SELECT 1 FROM registered_devices WHERE name=?",(device,)).fetchone():raise ValueError(t("messages.device_not_found"))
            db.execute("DELETE FROM readings WHERE device=?",(device,))
            db.execute("DELETE FROM sensor_registry WHERE device=?",(device,))
            db.execute("DELETE FROM registered_switches WHERE device=?",(device,))
            db.execute("DELETE FROM registered_analogs WHERE device=?",(device,))
            db.execute("DELETE FROM registered_devices WHERE name=?",(device,))
        else:raise ValueError(t("messages.unknown_action"))
        db.commit()
    except Exception:
        db.rollback();raise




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
                abort(400, description=t("messages.delete_confirm_mismatch"))
        try:
            registry_change(db, request.form.get("action", ""),
                            request.form.get("device", ""),
                            request.form.get("sensor", ""),
                            request.form.get("new_name", ""),request.form.get("device_type", ""))
            return redirect(url_for("manage_registry", message=t("devices.saved_short")))
        except (ValueError, sqlite3.IntegrityError, sqlite3.OperationalError) as exc:
            error = str(exc)
    devices = [r["name"] for r in db.execute("SELECT name FROM registered_devices ORDER BY name")]
    device_types = {r['name']:r['device_type'] for r in db.execute("SELECT name,device_type FROM registered_devices")}
    registered_switches = [dict(r) for r in db.execute("SELECT device,name FROM registered_switches ORDER BY device,name")]
    registered_analogs = [dict(r) for r in db.execute("SELECT device,name FROM registered_analogs ORDER BY device,name")]
    return render_template("devices.html", devices=devices, device_types=device_types,
                           registered_switches=registered_switches, registered_analogs=registered_analogs,
                           registry=sensor_catalog(db),
                           csrf_token=session["csrf_token"], message=message, error=error)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), debug=False)
