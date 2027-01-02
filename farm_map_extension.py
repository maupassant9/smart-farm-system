"""Register independent farm map routes with install_farm_map(app, db_path).
Requires existing Flask session['logged_in'] and session['csrf_token'].
"""
import json
import hmac
import os
import re
import sqlite3
import time
from pathlib import Path
from flask import Response, abort, jsonify, render_template, request, session
from i18n import t

MAX_BYTES = 8 * 1024 * 1024
DEFAULT_ZONE_COLOR = '#1a774e'
COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')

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
        cols = {r[1] for r in db.execute('PRAGMA table_info(farm_zones)')}
        if 'shape' not in cols:
            db.execute("ALTER TABLE farm_zones ADD COLUMN shape TEXT NOT NULL DEFAULT 'rect'")
        if 'geometry' not in cols:
            db.execute("ALTER TABLE farm_zones ADD COLUMN geometry TEXT NOT NULL DEFAULT '{}'")
        if 'color' not in cols:
            db.execute(f"ALTER TABLE farm_zones ADD COLUMN color TEXT NOT NULL DEFAULT '{DEFAULT_ZONE_COLOR}'")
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
            abort(400, t('map.error_coordinates'))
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
        # Read into memory so the image response never keeps the map file open.
        # This lets a new upload replace the file reliably on Windows as well.
        return Response(map_path.read_bytes(), mimetype='image/jpeg', headers={'Cache-Control': 'no-store'})

    @app.post('/api/farm-map/upload')
    def farm_map_upload():
        guard(True)
        uploaded = request.files.get('map')
        if not uploaded or not uploaded.filename.lower().endswith(('.jpg', '.jpeg')):
            abort(400, t('map.error_only_jpg'))
        data = uploaded.stream.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES or not data.startswith(b'\xff\xd8\xff') or not data.endswith(b'\xff\xd9'):
            abort(400, t('map.error_invalid_jpg'))
        # Decode JPEG to reject malformed files. Pillow is required for map uploads.
        try:
            from PIL import Image
            from io import BytesIO
            image = Image.open(BytesIO(data))
            image.verify()
            image = Image.open(BytesIO(data))
            if image.format != 'JPEG' or image.width * image.height > 30000000:
                abort(400, t('map.error_too_large'))
        except ImportError:
            abort(500, t('map.error_pillow'))
        except (OSError, ValueError):
            abort(400, t('map.error_decode'))
        tmp = map_path.with_suffix('.upload')
        tmp.write_bytes(data)
        # A browser may still be finishing an image request when a replacement is
        # uploaded. Retry briefly if Windows reports the destination as in use.
        for attempt in range(20):
            try:
                os.replace(tmp, map_path)
                break
            except PermissionError as replace_error:
                if attempt == 19:
                    # Some Windows file-system filters keep denying an atomic
                    # rename while still allowing an ordinary overwrite.
                    try:
                        with open(map_path, 'wb') as target_file:
                            target_file.write(data)
                    except OSError:
                        raise replace_error
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    break
                time.sleep(0.1)
        # New map invalidates old coordinates; clear annotations deliberately.
        with connect() as db:
            db.execute('DELETE FROM farm_zones')
            db.execute('DELETE FROM farm_device_positions')
        return jsonify(ok=True)

    def zone_color(value, default=DEFAULT_ZONE_COLOR):
        if value is None or value == '':
            return default
        color = str(value).strip().lower()
        if not COLOR_RE.match(color):
            abort(400, t('map.error_zone_color'))
        return color

    def zone_payload(d):
        name = str(d.get('name') or '').strip()
        if not 1 <= len(name) <= 60: abort(400, t('map.error_zone_name'))
        shape = d.get('shape', 'rect')
        if shape not in ('rect', 'circle', 'ellipse', 'polygon'): abort(400, t('map.error_zone_shape'))
        if shape == 'rect':
            x,y,w,h = (number(d.get(k)) for k in ('x','y','w','h'))
            if w < .005 or h < .005 or x+w > 1 or y+h > 1: abort(400)
            geo = dict(x=x,y=y,w=w,h=h)
        elif shape == 'circle':
            x,y,r = (number(d.get(k)) for k in ('x','y','r'))
            if r < .005 or x-r < 0 or y-r < 0 or x+r > 1 or y+r > 1: abort(400)
            geo = dict(x=x,y=y,r=r)
        elif shape == 'ellipse':
            x,y,rx,ry = (number(d.get(k)) for k in ('x','y','rx','ry'))
            if rx < .0025 or ry < .0025 or x-rx < 0 or y-ry < 0 or x+rx > 1 or y+ry > 1: abort(400, t('map.error_ellipse_bounds'))
            geo = dict(x=x,y=y,rx=rx,ry=ry)
        else:
            pts = d.get('points')
            if not isinstance(pts,list) or not 3 <= len(pts) <= 60: abort(400, t('map.error_polygon_vertices'))
            geo = {'points': [[number(p[0]),number(p[1])] for p in pts if isinstance(p,list) and len(p)==2]}
            if len(geo['points']) != len(pts): abort(400)
            if abs(sum(geo['points'][i][0]*geo['points'][(i+1)%len(pts)][1]-geo['points'][(i+1)%len(pts)][0]*geo['points'][i][1] for i in range(len(pts)))) < .0001: abort(400,t('map.error_polygon_area'))
        return name,shape,geo

    @app.post('/api/farm-map/zones')
    def farm_map_zone_add():
        guard(True)
        d = request.get_json(silent=True) or {}
        name,shape,geo=zone_payload(d)
        color=zone_color(d.get('color'))
        with connect() as db:
            cur=db.execute('INSERT INTO farm_zones(name,x,y,w,h,shape,geometry,color) VALUES(?,?,?,?,?,?,?,?)',
                (name,geo.get('x',0),geo.get('y',0),geo.get('w',0),geo.get('h',0),shape,json.dumps(geo),color))
        return jsonify(ok=True,id=cur.lastrowid)

    @app.patch('/api/farm-map/zones/<int:zone_id>')
    def farm_map_zone_rename(zone_id):
        guard(True)
        d=request.get_json(silent=True) or {}
        with connect() as db:
            row=db.execute('SELECT * FROM farm_zones WHERE id=?',(zone_id,)).fetchone()
            if not row: abort(404)
            if 'shape' not in d and 'points' not in d and 'x' not in d:
                updates = []
                params = []
                if 'name' in d:
                    name=str(d.get('name') or '').strip()
                    if not 1<=len(name)<=60:abort(400)
                    updates.append('name=?')
                    params.append(name)
                if 'color' in d:
                    updates.append('color=?')
                    params.append(zone_color(d.get('color'), row['color'] or DEFAULT_ZONE_COLOR))
                if not updates:
                    abort(400)
                params.append(zone_id)
                db.execute(f"UPDATE farm_zones SET {', '.join(updates)} WHERE id=?", params)
            else:
                name,shape,geo=zone_payload(d)
                color=zone_color(d.get('color'), row['color'] or DEFAULT_ZONE_COLOR)
                db.execute('UPDATE farm_zones SET name=?,shape=?,geometry=?,x=?,y=?,w=?,h=?,color=? WHERE id=?',
                    (name,shape,json.dumps(geo),geo.get('x',0),geo.get('y',0),geo.get('w',0),geo.get('h',0),color,zone_id))
        return jsonify(ok=True)

    def inside_zone(shape, geo, x, y):
        if shape == 'rect':
            return geo['x'] <= x <= geo['x'] + geo['w'] and geo['y'] <= y <= geo['y'] + geo['h']
        if shape in ('circle', 'ellipse'):
            rx = geo['r'] if shape == 'circle' else geo['rx']
            ry = geo['r'] if shape == 'circle' else geo['ry']
            return ((x-geo['x'])/rx)**2 + ((y-geo['y'])/ry)**2 <= 1
        pts = geo['points']
        inside = False
        j = len(pts)-1
        for i in range(len(pts)):
            xi,yi = pts[i]; xj,yj = pts[j]
            if (yi > y) != (yj > y) and x < (xj-xi)*(y-yi)/(yj-yi)+xi:
                inside = not inside
            j=i
        return inside

    @app.post('/api/farm-map/zones/<int:zone_id>/move')
    def farm_map_move_with_devices(zone_id):
        guard(True)
        d = request.get_json(silent=True) or {}
        dx,dy = d.get('dx'),d.get('dy')
        if any(type(v) not in (int,float) or not -1 <= v <= 1 for v in (dx,dy)): abort(400, t('map.error_move_distance'))
        dx,dy=float(dx),float(dy)
        with connect() as db:
            row=db.execute('SELECT * FROM farm_zones WHERE id=?',(zone_id,)).fetchone()
            if not row: abort(404)
            shape=row['shape'] or 'rect'
            old=json.loads(row['geometry'] or '{}')
            if not old: old=dict(x=row['x'],y=row['y'],w=row['w'],h=row['h'])
            geo=json.loads(json.dumps(old))
            if shape=='polygon':
                geo['points']=[[x+dx,y+dy] for x,y in old['points']]
                if any(x<0 or x>1 or y<0 or y>1 for x,y in geo['points']): abort(400,t('map.error_zone_outside'))
            else:
                geo['x']+=dx;geo['y']+=dy
                if shape=='rect':
                    valid=geo['x']>=0 and geo['y']>=0 and geo['x']+geo['w']<=1 and geo['y']+geo['h']<=1
                else:
                    rx=geo['rx'] if shape=='ellipse' else geo['r']
                    ry=geo['ry'] if shape=='ellipse' else geo['r']
                    valid=geo['x']-rx>=0 and geo['x']+rx<=1 and geo['y']-ry>=0 and geo['y']+ry<=1
                if not valid: abort(400,t('map.error_zone_outside'))
            positions=list(db.execute('SELECT device,x,y FROM farm_device_positions'))
            affected=[p for p in positions if inside_zone(shape,old,p['x'],p['y'])]
            if any(not (0<=p['x']+dx<=1 and 0<=p['y']+dy<=1) for p in affected): abort(400,t('map.error_device_outside'))
            db.execute('UPDATE farm_zones SET geometry=?,x=?,y=?,w=?,h=? WHERE id=?',
                (json.dumps(geo),geo.get('x',0),geo.get('y',0),geo.get('w',0),geo.get('h',0),zone_id))
            for item in affected:
                db.execute('UPDATE farm_device_positions SET x=?,y=? WHERE device=?',
                    (item['x']+dx,item['y']+dy,item['device']))
        return jsonify(ok=True,moved_devices=len(affected))

    @app.delete('/api/farm-map/zones/<int:zone_id>')
    def farm_map_zone_delete(zone_id):
        guard(True)
        with connect() as db:
            cur=db.execute('DELETE FROM farm_zones WHERE id=?',(zone_id,))
        if not cur.rowcount:abort(404)
        return jsonify(ok=True)

    @app.put('/api/farm-map/positions')
    def farm_map_position_save():
        guard(True)
        d = request.get_json(silent=True) or {}
        device = str(d.get('device') or '')
        x,y = number(d.get('x')),number(d.get('y'))
        with connect() as db:
            if device not in known_devices(db): abort(400, t('map.error_device_unregistered'))
            db.execute('INSERT INTO farm_device_positions(device,x,y) VALUES(?,?,?) ON CONFLICT(device) DO UPDATE SET x=excluded.x,y=excluded.y',(device,x,y))
        return jsonify(ok=True)

    @app.delete('/api/farm-map/positions/<path:device>')
    def farm_map_position_delete(device):
        guard(True)
        with connect() as db:
            db.execute('DELETE FROM farm_device_positions WHERE device=?',(device,))
        return jsonify(ok=True)
