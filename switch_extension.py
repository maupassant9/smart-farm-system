"""Smart Farm switch extension. Register with install_switches(app, db_path).
Existing sensor routes and readings schema are not modified.
"""
import math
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

    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS registered_analogs (
          device TEXT NOT NULL, name TEXT NOT NULL,
          min_value REAL NOT NULL, max_value REAL NOT NULL,
          desired REAL, reported REAL, version INTEGER NOT NULL DEFAULT 0,
          acknowledged_version INTEGER NOT NULL DEFAULT 0,
          updated_at REAL NOT NULL, reported_at REAL,
          PRIMARY KEY(device,name), CHECK(min_value < max_value))''')
    def permitted(db, device, component):
        row = db.execute('SELECT device_type FROM registered_devices WHERE name=?',(device,)).fetchone()
        if not row: abort(404, t('messages.device_not_found'))
        if row['device_type'] not in (('input','mixed') if component=='sensor' else ('output','mixed')):
            abort(400, t('messages.device_type_forbidden'))
    def finite_number(value):
        if isinstance(value, bool): abort(400, t('messages.analog_invalid'))
        try: result = float(value)
        except (TypeError,ValueError,OverflowError): abort(400, t('messages.analog_invalid'))
        if not math.isfinite(result): abort(400, t('messages.analog_invalid'))
        return result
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
        with connect() as db:
            analogs = [dict(r) for r in db.execute('SELECT * FROM registered_analogs ORDER BY device,name')]
        # Keep switch registration count unchanged; combine pending counts across both kinds.
        registered_switch_count = len(rows)
        registered_analog_count = len(analogs)
        pending_confirmation_count = (
            sum(int(s['version']) > int(s['acknowledged_version']) for s in rows)
            + sum(int(a['version']) > int(a['acknowledged_version']) for a in analogs)
        )
        return render_template('switches.html', switches=rows, analogs=analogs,
                               registered_switch_count=registered_switch_count,
                               registered_analog_count=registered_analog_count,
                               pending_confirmation_count=pending_confirmation_count)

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
                # Only registered output-capable devices may have switches.
                permitted(db, device, 'output')
                db.execute('INSERT INTO registered_switches(device,name,updated_at) VALUES(?,?,?)', (device,name,time.time()))
            elif action == 'rename':
                new_name = text(request.form.get('new_name'))
                if new_name != name and db.execute('SELECT 1 FROM registered_switches WHERE device=? AND name=?', (device,new_name)).fetchone():
                    abort(409, t('messages.switch_name_exists'))
                cur = db.execute('UPDATE registered_switches SET name=? WHERE device=? AND name=?', (new_name,device,name))
                if not cur.rowcount: abort(404)
            elif action == 'delete':
                cur = db.execute('DELETE FROM registered_switches WHERE device=? AND name=?', (device,name))
                if not cur.rowcount: abort(404)
            else: abort(400)
        return redirect(url_for('manage_registry'))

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

    @app.post('/api/device/switches/report')
    def device_switch_report():
        device_auth()
        data = request.get_json(silent=True) or {}
        device = text(data.get('device')); name = text(data.get('name'))
        state = data.get('state')
        if type(state) is not bool: abort(400)
        now = time.time()
        with connect() as db:
            cur = db.execute('''UPDATE registered_switches
                                SET reported=?,reported_at=?,
                                    desired=CASE WHEN version=acknowledged_version THEN ? ELSE desired END,
                                    updated_at=CASE WHEN version=acknowledged_version THEN ? ELSE updated_at END
                                WHERE device=? AND name=?''', (int(state), now, int(state), now, device, name))
            if not cur.rowcount: abort(404)
        return jsonify(ok=True)

    @app.post('/analogs/manage')
    def analogs_manage():
        admin(); csrf()
        action = request.form.get('action')
        device = text(request.form.get('device'))
        name = text(request.form.get('name'))
        with connect() as db:
            if action == 'add':
                permitted(db, device, 'output')
                minimum = finite_number(request.form.get('min_value'))
                maximum = finite_number(request.form.get('max_value'))
                if minimum >= maximum: abort(400, t('messages.analog_range_invalid'))
                db.execute('INSERT INTO registered_analogs(device,name,min_value,max_value,updated_at) VALUES(?,?,?,?,?)',
                           (device,name,minimum,maximum,time.time()))
            elif action == 'delete':
                if request.form.get('confirmation') != device + '/' + name: abort(400,t('messages.delete_confirm_mismatch'))
                cur = db.execute('DELETE FROM registered_analogs WHERE device=? AND name=?',(device,name))
                if not cur.rowcount: abort(404)
            elif action == 'rename':
                new_name = text(request.form.get('new_name'))
                if not db.execute('SELECT 1 FROM registered_analogs WHERE device=? AND name=?', (device,name)).fetchone():
                    abort(404)
                if new_name != name:
                    if db.execute('SELECT 1 FROM registered_analogs WHERE device=? AND name=?', (device,new_name)).fetchone():
                        abort(409, t('messages.analog_name_exists'))
                    db.execute('UPDATE registered_analogs SET name=? WHERE device=? AND name=?',
                               (new_name,device,name))
            else: abort(400)
        return redirect(url_for('manage_registry'))

    @app.post('/api/analogs/control')
    def analogs_control():
        admin(); csrf()
        data = request.get_json(silent=True) or {}
        device = text(data.get('device')); name = text(data.get('name'))
        value = finite_number(data.get('value'))
        with connect() as db:
            row = db.execute('SELECT min_value,max_value FROM registered_analogs WHERE device=? AND name=?',(device,name)).fetchone()
            if not row: abort(404)
            if not row['min_value'] <= value <= row['max_value']: abort(400,t('messages.analog_out_of_range'))
            db.execute('UPDATE registered_analogs SET desired=?,version=version+1,updated_at=? WHERE device=? AND name=?',
                       (value,time.time(),device,name))
            version = db.execute('SELECT version FROM registered_analogs WHERE device=? AND name=?',(device,name)).fetchone()['version']
        return jsonify(ok=True,version=version,status='pending')

    @app.get('/api/device/analogs')
    def device_analog_commands():
        device_auth(); device=text(request.args.get('device'))
        with connect() as db:
            rows=[dict(r) for r in db.execute('SELECT name,desired AS value,version FROM registered_analogs WHERE device=? AND version>acknowledged_version ORDER BY name',(device,))]
        return jsonify(commands=rows)

    @app.post('/api/device/analogs/ack')
    def device_analog_ack():
        device_auth()
        data=request.get_json(silent=True) or {}
        device=text(data.get('device')); name=text(data.get('name'))
        version=data.get('version'); value=finite_number(data.get('value'))
        if type(version) is not int or version < 0: abort(400)
        with connect() as db:
            row=db.execute('SELECT version,min_value,max_value FROM registered_analogs WHERE device=? AND name=?',(device,name)).fetchone()
            if not row: abort(404)
            if version != row['version']: return jsonify(ok=False,reason='stale'),409
            if not row['min_value'] <= value <= row['max_value']: abort(400,t('messages.analog_out_of_range'))
            db.execute('UPDATE registered_analogs SET reported=?,reported_at=?,acknowledged_version=? WHERE device=? AND name=?',
                       (value,time.time(),version,device,name))
        return jsonify(ok=True)

    @app.post('/api/device/analogs/report')
    def device_analog_report():
        device_auth()
        data = request.get_json(silent=True) or {}
        device = text(data.get('device')); name = text(data.get('name'))
        value = finite_number(data.get('value'))
        now = time.time()
        with connect() as db:
            row = db.execute('SELECT min_value,max_value FROM registered_analogs WHERE device=? AND name=?', (device, name)).fetchone()
            if not row: abort(404)
            if not row['min_value'] <= value <= row['max_value']: abort(400, t('messages.analog_out_of_range'))
            db.execute('''UPDATE registered_analogs
                          SET reported=?,reported_at=?,
                              desired=CASE WHEN version=acknowledged_version THEN ? ELSE desired END,
                              updated_at=CASE WHEN version=acknowledged_version THEN ? ELSE updated_at END
                          WHERE device=? AND name=?''',
                       (value, now, value, now, device, name))
        return jsonify(ok=True)
