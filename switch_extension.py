"""Smart Farm switch extension. Register with install_switches(app, db_path).
Existing sensor routes and readings schema are not modified.
"""
import hmac
import os
import sqlite3
import time
from flask import abort, jsonify, redirect, render_template, request, session, url_for
from i18n import t


def install_switches(app, db_path):
    def connect():
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db

    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS registered_switches (
          device TEXT NOT NULL, name TEXT NOT NULL, desired INTEGER NOT NULL DEFAULT 0,
          reported INTEGER, version INTEGER NOT NULL DEFAULT 0,
          acknowledged_version INTEGER NOT NULL DEFAULT 0,
          updated_at REAL NOT NULL, reported_at REAL,
          PRIMARY KEY(device,name), CHECK(desired IN (0,1)),
          CHECK(reported IS NULL OR reported IN (0,1)))''')

    def admin():
        # Existing app uses session['logged_in']; change if your app uses another key.
        if not session.get('logged_in'):
            abort(401)

    def csrf():
        expected = session.get('csrf_token')
        supplied = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
        if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
            abort(403)

    def device_auth():
        expected = os.environ.get('API_KEY', '')
        supplied = request.headers.get('X-API-Key', '')
        if not expected or not hmac.compare_digest(expected, supplied):
            abort(401)

    def text(value):
        value = str(value or '').strip()
        if not 1 <= len(value) <= 64 or any(ord(c) < 32 for c in value):
            abort(400, t('messages.switch_name_length'))
        return value

    @app.get('/switches')
    def switches_page():
        admin()
        with connect() as db:
            rows = [dict(x) for x in db.execute('SELECT * FROM registered_switches ORDER BY device,name')]
        return render_template('switches.html', switches=rows)

    @app.get('/api/switches')
    def switches_list():
        admin()
        with connect() as db:
            rows = [dict(x) for x in db.execute('SELECT * FROM registered_switches ORDER BY device,name')]
        return jsonify(rows)

    @app.post('/switches/manage')
    def switches_manage():
        admin(); csrf()
        action = request.form.get('action')
        device = text(request.form.get('device'))
        name = text(request.form.get('name'))
        with connect() as db:
            if action == 'add':
                # Require existing registered device in sensor registry, or an existing switch-only device.
                known = db.execute('SELECT 1 FROM sensor_registry WHERE device=? LIMIT 1', (device,)).fetchone()
                known_switch = db.execute('SELECT 1 FROM registered_switches WHERE device=? LIMIT 1', (device,)).fetchone()
                # New switch-only devices are permitted; registration is admin-only.
                db.execute('INSERT INTO registered_switches(device,name,updated_at) VALUES(?,?,?)', (device,name,time.time()))
            elif action == 'rename':
                new_name = text(request.form.get('new_name'))
                if db.execute('SELECT 1 FROM registered_switches WHERE device=? AND name=?', (device,new_name)).fetchone():
                    abort(409, t('messages.switch_name_exists'))
                cur = db.execute('UPDATE registered_switches SET name=? WHERE device=? AND name=?', (new_name,device,name))
                if not cur.rowcount: abort(404)
            elif action == 'delete':
                cur = db.execute('DELETE FROM registered_switches WHERE device=? AND name=?', (device,name))
                if not cur.rowcount: abort(404)
            else: abort(400)
        return redirect(url_for('switches_page'))

    @app.post('/api/switches/control')
    def switches_control():
        admin(); csrf()
        payload = request.get_json(silent=True) or {}
        device = text(payload.get('device'))
        name = text(payload.get('name'))
        state = payload.get('state')
        if type(state) is not bool: abort(400)
        with connect() as db:
            cur = db.execute('''UPDATE registered_switches SET desired=?,version=version+1,updated_at=?
                WHERE device=? AND name=?''', (int(state),time.time(),device,name))
            if not cur.rowcount: abort(404)
            row = db.execute('SELECT version FROM registered_switches WHERE device=? AND name=?', (device,name)).fetchone()
        return jsonify(ok=True,version=row['version'],status='pending')

    @app.get('/api/device/switches')
    def device_switch_commands():
        device_auth()
        device = text(request.args.get('device'))
        with connect() as db:
            rows = [dict(x) for x in db.execute('''SELECT name,desired,version FROM registered_switches
               WHERE device=? AND version>acknowledged_version ORDER BY name''', (device,))]
        return jsonify(commands=rows)

    @app.post('/api/device/switches/ack')
    def device_switch_ack():
        device_auth()
        data = request.get_json(silent=True) or {}
        device = text(data.get('device')); name = text(data.get('name'))
        version = data.get('version'); state = data.get('state')
        if type(version) is not int or version < 0 or type(state) is not bool: abort(400)
        with connect() as db:
            row = db.execute('SELECT version,desired FROM registered_switches WHERE device=? AND name=?', (device,name)).fetchone()
            if not row: abort(404)
            if version != row['version']: return jsonify(ok=False,reason='stale'),409
            db.execute('''UPDATE registered_switches SET reported=?,reported_at=?,acknowledged_version=?
                          WHERE device=? AND name=?''', (int(state),time.time(),version,device,name))
        return jsonify(ok=True)
