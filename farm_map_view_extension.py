"""Read-only map overview. Install after install_farm_map(app, DB_PATH)."""
import sqlite3
import time
from pathlib import Path
from flask import abort, jsonify, render_template, request, session

def install_farm_map_view(app, db_path):
    path = Path(db_path)
    def guard():
        if not session.get('logged_in'):
            abort(401)
    def connect():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        return db
    @app.get('/farm-overview')
    def farm_overview_page():
        guard()
        return render_template('farm_overview.html')
    @app.get('/api/farm-overview/device')
    def farm_overview_device():
        guard()
        device = request.args.get('device', '').strip()
        if not device or len(device) > 150:
            abort(400)
        with connect() as db:
            has_sensor_registry = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sensor_registry'"
            ).fetchone()
            if has_sensor_registry:
                sensors = [r['sensor'] for r in db.execute(
                    'SELECT sensor FROM sensor_registry WHERE device=? ORDER BY sensor', (device,)
                )]
            else:
                sensors = []
            has_switch_registry = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='registered_switches'"
            ).fetchone()
            if has_switch_registry:
                switches = [dict(r) for r in db.execute('''
                    SELECT name, desired, reported, version, acknowledged_version
                    FROM registered_switches
                    WHERE device=?
                    ORDER BY name
                ''', (device,))]
            else:
                switches = []
            has_analog_registry = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='registered_analogs'"
            ).fetchone()
            if has_analog_registry:
                analogs = [dict(r) for r in db.execute('''
                    SELECT name, desired, reported, version, acknowledged_version
                    FROM registered_analogs WHERE device=? ORDER BY name
                ''', (device,))]
            else:
                analogs = []
        return jsonify(device=device, sensors=sensors, switches=switches, analogs=analogs)
    @app.get('/api/farm-overview/history')
    def farm_overview_history():
        guard()
        device = request.args.get('device', '').strip()
        sensor = request.args.get('sensor', '').strip()
        if not device or not sensor or len(device) > 150 or len(sensor) > 150:
            abort(400)
        now = time.time()
        with connect() as db:
            if not db.execute('SELECT 1 FROM sensor_registry WHERE device=? AND sensor=?', (device, sensor)).fetchone():
                abort(404)
            # Return every stored reading from the rolling last 24 hours.
            rows = db.execute('''
                SELECT ts, value FROM readings
                WHERE device=? AND sensor=? AND ts>=? AND ts<=?
                ORDER BY ts ASC, id ASC
            ''', (device, sensor, now - 86400, now)).fetchall()
        return jsonify(device=device, sensor=sensor, points=[{'ts': r['ts'], 'value': r['value']} for r in rows], period_hours=24)
