"""Register independent farm map routes with install_farm_map(app, db_path).
Requires existing Flask session['logged_in'] and session['csrf_token'].
"""
import hmac
import os
import sqlite3
from pathlib import Path
from flask import abort, jsonify, render_template, request, session, send_file

MAX_BYTES = 8 * 1024 * 1024

def install_farm_map(app, db_path):
    db_path = Path(db_path)
    map_path = db_path.parent / 'farm_map.jpg'
    db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS farm_zones (id INTEGER PRIMARY KEY, name TEXT NOT NULL, x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS farm_device_positions (device TEXT PRIMARY KEY, x REAL NOT NULL, y REAL NOT NULL)')

    def guard(write=False):
        if not session.get('logged_in'):
            abort(401)
        if write:
            expected = str(session.get('csrf_token') or '')
            supplied = str(request.headers.get('X-CSRF-Token') or request.form.get('csrf_token') or '')
            if not expected or not hmac.compare_digest(expected, supplied):
                abort(403)

    def known_devices(db):
        devices = set()
        for table in ('sensor_registry', 'registered_switches'):
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if exists:
                devices.update(r[0] for r in db.execute(f'SELECT DISTINCT device FROM {table}'))
        return sorted(devices)

    def number(v):
        if type(v) not in (int, float) or not 0 <= v <= 1:
            abort(400, '坐标必须为 0 到 1')
        return float(v)

    @app.get('/farm-map')
    def farm_map_page():
        guard()
        return render_template('farm_map.html')

    @app.get('/api/farm-map')
    def farm_map_data():
        guard()
        with connect() as db:
            zones = [dict(r) for r in db.execute('SELECT * FROM farm_zones ORDER BY id')]
            positions = [dict(r) for r in db.execute('SELECT * FROM farm_device_positions')]
            devices = known_devices(db)
        return jsonify(zones=zones, positions=[p for p in positions if p['device'] in devices], devices=devices, has_map=map_path.is_file())

    @app.get('/farm-map/image')
    def farm_map_image():
        guard()
        if not map_path.is_file():
            abort(404)
        return send_file(map_path, mimetype='image/jpeg', conditional=True)

    @app.post('/api/farm-map/upload')
    def farm_map_upload():
        guard(True)
        uploaded = request.files.get('map')
        if not uploaded or not uploaded.filename.lower().endswith(('.jpg', '.jpeg')):
            abort(400, '仅支持 JPG')
        data = uploaded.stream.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES or not data.startswith(b'\xff\xd8\xff') or not data.endswith(b'\xff\xd9'):
            abort(400, '无效或过大的 JPG 文件')
        # Decode JPEG to reject malformed files. Pillow is required for map uploads.
        try:
            from PIL import Image
            from io import BytesIO
            image = Image.open(BytesIO(data))
            image.verify()
            image = Image.open(BytesIO(data))
            if image.format != 'JPEG' or image.width * image.height > 30000000:
                abort(400, '地图尺寸过大或格式错误')
        except ImportError:
            abort(500, "请安装 Pillow 以验证 JPG 文件")
        except (OSError, ValueError):
            abort(400, 'JPG 解码失败')
        tmp = map_path.with_suffix('.upload')
        tmp.write_bytes(data)
        os.replace(tmp, map_path)
        # New map invalidates old coordinates; clear annotations deliberately.
        with connect() as db:
            db.execute('DELETE FROM farm_zones')
            db.execute('DELETE FROM farm_device_positions')
        return jsonify(ok=True)

    @app.post('/api/farm-map/zones')
    def farm_map_zone_add():
        guard(True)
        d = request.get_json(silent=True) or {}
        name = str(d.get('name') or '').strip()
        if not 1 <= len(name) <= 60:
            abort(400, '区域名称长度需为 1～60')
        x, y, w, h = (number(d.get(k)) for k in ('x','y','w','h'))
        if w < .005 or h < .005 or x + w > 1.000001 or y + h > 1.000001:
            abort(400, '区域范围不正确')
        with connect() as db:
            cur = db.execute('INSERT INTO farm_zones(name,x,y,w,h) VALUES(?,?,?,?,?)', (name,x,y,w,h))
        return jsonify(ok=True,id=cur.lastrowid)

    @app.patch('/api/farm-map/zones/<int:zone_id>')
    def farm_map_zone_rename(zone_id):
        guard(True)
        name = str((request.get_json(silent=True) or {}).get('name') or '').strip()
        if not 1 <= len(name) <= 60: abort(400)
        with connect() as db:
            cur = db.execute('UPDATE farm_zones SET name=? WHERE id=?', (name,zone_id))
        if not cur.rowcount: abort(404)
        return jsonify(ok=True)

    @app.delete('/api/farm-map/zones/<int:zone_id>')
    def farm_map_zone_delete(zone_id):
        guard(True)
        with connect() as db:
            cur = db.execute('DELETE FROM farm_zones WHERE id=?', (zone_id,))
        if not cur.rowcount: abort(404)
        return jsonify(ok=True)

    @app.put('/api/farm-map/positions')
    def farm_map_position_save():
        guard(True)
        d = request.get_json(silent=True) or {}
        device = str(d.get('device') or '')
        x,y = number(d.get('x')),number(d.get('y'))
        with connect() as db:
            if device not in known_devices(db): abort(400, '设备未注册')
            db.execute('INSERT INTO farm_device_positions(device,x,y) VALUES(?,?,?) ON CONFLICT(device) DO UPDATE SET x=excluded.x,y=excluded.y',(device,x,y))
        return jsonify(ok=True)

    @app.delete('/api/farm-map/positions/<path:device>')
    def farm_map_position_delete(device):
        guard(True)
        with connect() as db:
            db.execute('DELETE FROM farm_device_positions WHERE device=?',(device,))
        return jsonify(ok=True)
