"""ESP32 传感器服务器
- POST /api/data      ESP32 批量上传数据（需要 API Key）
- GET  /api/readings  网页获取数据
- GET  /              波形曲线网页
"""
import os
import sqlite3
import time
from flask import Flask, g, jsonify, render_template, request

DATA_DIR = os.environ.get("DATA_DIR", "./data")
DB_PATH = os.path.join(DATA_DIR, "sensor.db")
API_KEY = os.environ.get("API_KEY", "change-me")          # 在 Cloady 的 Environment 里设置
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", "30"))      # 数据保留天数，防止磁盘写满
MAX_POINTS = 2000                                         # 每次返回给网页的最大点数

os.makedirs(DATA_DIR, exist_ok=True)
app = Flask(__name__)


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
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), debug=True)
