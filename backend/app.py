import os, sys, uuid, json, cv2, numpy as np, hashlib, hmac, secrets, time
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from detector import verify_and_detect_pothole, detect_pothole, MODEL_INFO
from reporter import send_pothole_complaint, load_email_config, save_email_config, verify_smtp_credentials
from router import geocode_place, plan_safest_routes
from database import (init_db, get_or_create_user, get_user, touch_user, update_user_location,
                      update_privacy, get_active_users, add_report, get_reports, cleanup_orphan_uploads,
                      sync_potholes_with_disk, delete_pothole_report, clear_all_reports, distance_m)

BASE = Path(__file__).resolve().parent
FRONTEND = BASE.parent / 'frontend'
UPLOAD = BASE / 'uploads'
UPLOAD.mkdir(exist_ok=True)

app = Flask(__name__)
CORS(app)
app.config['MAX_CONTENT_LENGTH'] = 12 * 1024 * 1024

init_db(UPLOAD)
sync_potholes_with_disk(UPLOAD)
cleanup_orphan_uploads(UPLOAD)

ADMIN_CFG_PATH = BASE / 'admin_config.json'
REVOKED_ADMIN_TOKENS = set()

def _load_admin_cfg():
    default_pw = os.environ.get('ADMIN_PASSWORD', 'Admin@2026')
    cfg = None
    if ADMIN_CFG_PATH.exists():
        try:
            cfg = json.loads(ADMIN_CFG_PATH.read_text(encoding='utf-8'))
        except Exception:
            cfg = None
    if not isinstance(cfg, dict) or not cfg.get('secret') or not (cfg.get('password_hash') or cfg.get('password')):
        cfg = {
            'password_hash': hashlib.sha256(default_pw.encode('utf-8')).hexdigest(),
            'secret': secrets.token_hex(32)
        }
        try:
            ADMIN_CFG_PATH.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        except Exception:
            pass
    return cfg

def _verify_admin_password(pw):
    if not pw:
        return False
    cfg = _load_admin_cfg()
    env_pw = os.environ.get('ADMIN_PASSWORD')
    if env_pw and hmac.compare_digest(pw, env_pw):
        return True
    if cfg.get('password') and hmac.compare_digest(pw, str(cfg['password'])):
        return True
    pw_hash = hashlib.sha256(pw.encode('utf-8')).hexdigest()
    return hmac.compare_digest(pw_hash, str(cfg.get('password_hash', '')))

def _issue_admin_token():
    cfg = _load_admin_cfg()
    exp = int(time.time()) + 86400
    nonce = secrets.token_hex(8)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(cfg['secret'].encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"

def is_admin_request():
    token = request.headers.get('X-Admin-Token', '').strip()
    if not token or token in REVOKED_ADMIN_TOKENS:
        return False
    parts = token.split('.')
    if len(parts) != 3:
        return False
    exp_s, nonce, sig = parts
    if not exp_s.isdigit() or int(exp_s) < int(time.time()):
        return False
    cfg = _load_admin_cfg()
    payload = f"{exp_s}.{nonce}"
    expected = hmac.new(cfg['secret'].encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)

_load_admin_cfg()

def current_user():
    raw = request.headers.get('X-User-Id', '').strip()
    return get_user(int(raw)) if raw.isdigit() else None

@app.get('/')
def home():
    if (FRONTEND / 'index.html').exists():
        return send_from_directory(FRONTEND, 'index.html')
    return 'PotholeAI backend is running.'

@app.get('/health')
def health():
    return jsonify(status='ok', **MODEL_INFO)

@app.post('/user')
def user():
    data = request.get_json(silent=True) or {}
    try:
        uid = get_or_create_user(data.get('name'))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(user=get_user(uid))

@app.get('/me')
def me():
    u = current_user()
    if not u:
        return jsonify(error='Set your display name on the main page.'), 401
    touch_user(u['id'])
    return jsonify(user=get_user(u['id']))

@app.post('/ping')
def ping():
    u = current_user()
    if not u:
        return jsonify(error='Set your display name on the main page.'), 401
    touch_user(u['id'])
    return jsonify(ok=True)

@app.post('/privacy')
def privacy():
    u = current_user()
    if not u:
        return jsonify(error='Set a display name first.'), 401
    d = request.get_json(silent=True) or {}
    update_privacy(u['id'], bool(d.get('show_on_map', True)), bool(d.get('show_name', True)))
    return jsonify(user=get_user(u['id']))

@app.post('/location')
def location():
    u = current_user()
    if not u:
        return jsonify(error='Set a display name first.'), 401
    d = request.get_json(silent=True) or {}
    try:
        lat, lon = float(d['latitude']), float(d['longitude'])
    except Exception:
        return jsonify(error='Location required'), 400
    update_user_location(u['id'], lat, lon)
    return jsonify(ok=True)

@app.get('/users/active')
def active_users():
    u = current_user()
    if u:
        touch_user(u['id'])
    return jsonify(users=get_active_users())

@app.post('/detect')
def detect():
    u = current_user()
    if 'image' not in request.files:
        return jsonify(error='No image provided'), 400

    save = request.form.get('save', '0') == '1'
    evidence = request.form.get('evidence', '0') == '1'
    source = request.form.get('source', 'mobile')
    fast_mode = (request.form.get('fast') == '1') or (source != 'upload')
    speed_kmh = request.form.get('speed_kmh', type=float) or 0.0
    acc = request.form.get('accel_magnitude', type=float) or 0.0

    f = request.files['image']

    # Fast path: Live camera preview scanner (save=0).
    # Process directly in-memory to eliminate disk I/O, file locks, and Windows sync latency.
    if not (evidence and save):
        raw_bytes = f.read()
        nparr = np.frombuffer(raw_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return jsonify(error='Invalid image payload'), 400

        check = verify_and_detect_pothole(
            img,
            min_conf=0.38,
            fast_mode=fast_mode,
            speed_kmh=speed_kmh,
            accel_magnitude=acc
        )
        if not check['is_pothole']:
            return jsonify(
                pothole_detected=False,
                saved=False,
                confidence=check['confidence'],
                error=check['reason'],
                filtered_by_ai=True
            ), 200

        lat = request.form.get('latitude', type=float)
        lon = request.form.get('longitude', type=float)

        return jsonify(
            pothole_detected=True,
            confidence=check['confidence'],
            report_id=None,
            latitude=lat,
            longitude=lon,
            accel_magnitude=acc,
            detections=check['detections'],
            image_url=None,
            saved=False,
            message=check['reason']
        )

    # Evidence path (save=1 and evidence=1):
    raw_bytes = f.read()
    nparr = np.frombuffer(raw_bytes, np.uint8)
    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if img is None:
        return jsonify(error='Invalid image payload'), 400

    # Run verification filter before committing to database
    check = verify_and_detect_pothole(
        img,
        min_conf=0.38,
        fast_mode=fast_mode,
        speed_kmh=speed_kmh,
        accel_magnitude=acc
    )
    if not check['is_pothole']:
        return jsonify(
            pothole_detected=False,
            saved=False,
            confidence=check['confidence'],
            error=check['reason'],
            filtered_by_ai=True
        ), 200

    confidence = check['confidence']
    detections = check['detections']
    name = str(uuid.uuid4()) + '.jpg'
    path = UPLOAD / name

    # Annotate bounding box onto saved evidence photo
    try:
        ih, iw = img.shape[:2]
        annotated = img.copy()
        for d in detections:
            x1 = int(d['x1'] * iw)
            y1 = int(d['y1'] * ih)
            x2 = int(d['x2'] * iw)
            y2 = int(d['y2'] * ih)
            cv2.rectangle(annotated, (x1, y1), (x2, y2), (69, 207, 255), max(3, iw // 300))
            lbl = f"Pothole {round(d['confidence'] * 100)}%"
            cv2.putText(annotated, lbl, (x1, max(25, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, max(0.5, iw / 1200), (69, 207, 255), 2)
        cv2.imwrite(str(path), annotated, [cv2.IMWRITE_JPEG_QUALITY, 85])
    except Exception:
        # Fallback raw write
        with open(path, 'wb') as out_f:
            out_f.write(raw_bytes)
    lat = request.form.get('latitude', type=float)
    lon = request.form.get('longitude', type=float)
    acc = request.form.get('accel_magnitude', type=float) or 0.0

    # Fallback to user's saved location in database if GPS coordinates were not attached to the form
    if (lat is None or lon is None) and u:
        if u.get('latitude') is not None and u.get('longitude') is not None:
            lat = float(u['latitude'])
            lon = float(u['longitude'])

    # Smart fallback for laptops/desktops testing without mobile GPS hardware
    if lat is None or lon is None:
        try:
            from database import con
            with con() as c:
                row = c.execute('SELECT latitude, longitude FROM potholes WHERE latitude IS NOT NULL AND longitude IS NOT NULL ORDER BY id DESC LIMIT 1').fetchone()
                if row and row['latitude'] is not None and row['longitude'] is not None:
                    lat = float(row['latitude'])
                    lon = float(row['longitude'])
                else:
                    lat = 18.5204
                    lon = 73.8567
        except Exception:
            lat = 18.5204
            lon = 73.8567

    reported_by = (request.form.get('display_name') or (u['name'] if u else 'Anonymous rider')).strip()[:60] or 'Anonymous rider'
    rid, discarded, kept = add_report(confidence, lat, lon, acc, name, source, u['id'] if u else None, reported_by)
    if discarded:
        try:
            (UPLOAD / discarded).unlink(missing_ok=True)
        except Exception:
            pass
    if not kept:
        path.unlink(missing_ok=True)

    complaint_sent = False
    complaint_msg = None
    if kept and request.form.get('auto_report') == '1':
        sender = request.form.get('sender_email')
        recipient = request.form.get('recipient_email')
        try:
            c_res = send_pothole_complaint(rid, sender_email=sender, recipient_email=recipient)
            complaint_sent = True
            complaint_msg = f"Official complaint sent to {c_res.get('sent_to')}"
        except Exception as ce:
            complaint_sent = False
            complaint_msg = f"Pothole saved, but email could not be sent: {str(ce)}"

    return jsonify(
        pothole_detected=True,
        confidence=confidence,
        report_id=rid,
        latitude=lat,
        longitude=lon,
        user_name=reported_by,
        accel_magnitude=acc,
        image_url=(f'/uploads/{name}' if kept else None),
        saved=bool(kept),
        duplicate=not kept,
        detections=detections,
        message=check['reason'],
        complaint_sent=complaint_sent,
        complaint_msg=complaint_msg
    )

@app.get('/reports')
def reports():
    sync_potholes_with_disk(UPLOAD)
    limit = max(1, min(request.args.get('limit', 100, type=int), 500))
    return jsonify(reports=get_reports(limit=limit, upload_dir=UPLOAD))

@app.get('/potholes/nearby')
def nearby_potholes():
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    radius = max(10.0, min(request.args.get('radius', 150.0, type=float), 5000.0))
    if lat is None or lon is None:
        return jsonify(error='lat and lon are required'), 400
    all_reports = get_reports(limit=300, upload_dir=UPLOAD)
    matches = []
    for r in all_reports:
        rlat, rlon = r.get('latitude'), r.get('longitude')
        if rlat is None or rlon is None:
            continue
        dist = distance_m(lat, lon, float(rlat), float(rlon))
        if dist <= radius:
            item = dict(r)
            item['distance_m'] = round(dist, 1)
            matches.append(item)
    matches.sort(key=lambda x: x['distance_m'])
    return jsonify(nearby=matches, count=len(matches))

@app.get('/geocode')
def geocode():
    q = request.args.get('q', '').strip()
    if len(q) < 2:
        return jsonify(results=[])
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    return jsonify(results=geocode_place(q, bias_lat=lat, bias_lon=lon))

@app.post('/route/suggest')
def route_suggest():
    data = request.get_json(silent=True) or {}
    start_lat = data.get('start_lat')
    start_lon = data.get('start_lon')
    end_lat = data.get('end_lat')
    end_lon = data.get('end_lon')
    start_name = (data.get('start_query') or '').strip()
    end_name = (data.get('end_query') or '').strip()
    bias_lat = data.get('bias_lat', 18.5204)
    bias_lon = data.get('bias_lon', 73.8567)

    if (start_lat is None or start_lon is None) and start_name:
        res = geocode_place(start_name, bias_lat=bias_lat, bias_lon=bias_lon)
        if not res:
            return jsonify(error=f"Could not find starting place '{start_name}'. Try picking a suggestion from the dropdown or click the map."), 400
        start_lat, start_lon = res[0]['lat'], res[0]['lon']
        start_name = res[0]['name']

    if (end_lat is None or end_lon is None) and end_name:
        res = geocode_place(end_name, bias_lat=start_lat or bias_lat, bias_lon=start_lon or bias_lon)
        if not res:
            return jsonify(error=f"Could not find destination '{end_name}'. Try picking a suggestion from the dropdown or click the map."), 400
        end_lat, end_lon = res[0]['lat'], res[0]['lon']
        end_name = res[0]['name']

    if None in (start_lat, start_lon, end_lat, end_lon):
        return jsonify(error='Please select both a starting point and a destination.'), 400

    try:
        corridor_m = float(data.get('corridor_m', 38.0))
        plan = plan_safest_routes(
            float(start_lat), float(start_lon),
            float(end_lat), float(end_lon),
            corridor_m=max(15.0, min(corridor_m, 150.0)),
            upload_dir=UPLOAD
        )
        return jsonify(
            start={'lat': float(start_lat), 'lon': float(start_lon), 'name': start_name or 'Start Point'},
            end={'lat': float(end_lat), 'lon': float(end_lon), 'name': end_name or 'Destination'},
            **plan
        )
    except ValueError as ve:
        return jsonify(error=str(ve)), 400
    except Exception as e:
        return jsonify(error=f"Routing error: {str(e)}"), 500

@app.post('/admin/login')
def admin_login():
    d = request.get_json(silent=True) or {}
    pw = str(d.get('password', ''))
    if not _verify_admin_password(pw):
        return jsonify(error='Invalid admin password.'), 401
    token = _issue_admin_token()
    return jsonify(success=True, is_admin=True, token=token)

@app.get('/admin/status')
def admin_status():
    return jsonify(is_admin=is_admin_request())

@app.post('/admin/logout')
def admin_logout():
    token = request.headers.get('X-Admin-Token', '').strip()
    if token:
        REVOKED_ADMIN_TOKENS.add(token)
    return jsonify(success=True, is_admin=False)

@app.delete('/reports/<int:report_id>')
def delete_report(report_id):
    if not is_admin_request():
        return jsonify(error='Admin access required to delete pothole photos.'), 403
    ok = delete_pothole_report(report_id, UPLOAD)
    if ok:
        return jsonify(success=True, id=report_id)
    return jsonify(error='Report not found'), 404

@app.post('/admin/reports/clear-all')
def admin_clear_all():
    if not is_admin_request():
        return jsonify(error='Admin access required to clear all photos.'), 403
    removed_reports, removed_files = clear_all_reports(UPLOAD)
    return jsonify(success=True, removed_reports=removed_reports, removed_files=removed_files)

@app.post('/reports/<int:report_id>/report')
def report_complaint(report_id):
    data = request.get_json(silent=True) or {}
    sender = data.get('sender_email')
    recipient = data.get('recipient_email')
    notes = data.get('notes', '')
    try:
        res = send_pothole_complaint(report_id, sender_email=sender, recipient_email=recipient, notes=notes)
        return jsonify(res)
    except ValueError as ve:
        return jsonify(error=str(ve)), 400
    except Exception as e:
        return jsonify(error=f"Email dispatch error: {str(e)}"), 500

@app.get('/email/config')
def get_email_config():
    cfg = load_email_config()
    return jsonify(
        sender_email=cfg.get('sender_email', ''),
        default_recipient=cfg.get('default_recipient', 'pmc.roadcomplaints@gmail.com'),
        auto_report_enabled=bool(cfg.get('auto_report_enabled', False))
    )

@app.post('/email/config')
def update_email_config():
    d = request.get_json(silent=True) or {}
    cfg = load_email_config()
    if 'sender_email' in d: cfg['sender_email'] = d['sender_email'].strip()
    if 'default_recipient' in d: cfg['default_recipient'] = d['default_recipient'].strip()
    if 'auto_report_enabled' in d: cfg['auto_report_enabled'] = bool(d['auto_report_enabled'])
    save_email_config(cfg)
    return jsonify(ok=True)

@app.post('/email/verify')
def verify_email():
    d = request.get_json(silent=True) or {}
    sender = d.get('sender_email', '').strip()
    pwd = d.get('app_password', '').replace(" ", "").strip()
    res = verify_smtp_credentials(sender, password=pwd if pwd else None)
    return jsonify(res)

@app.post('/reports/cleanup')
def cleanup_reports():
    if not is_admin_request():
        return jsonify(error='Admin access required to clean up photos.'), 403
    removed_records = sync_potholes_with_disk(UPLOAD)
    removed_orphans = cleanup_orphan_uploads(UPLOAD)
    return jsonify(success=True, removed_records=removed_records, removed_orphans=removed_orphans)

@app.get('/uploads/<path:name>')
def uploads(name):
    return send_from_directory(UPLOAD, name)

@app.get('/<path:filename>')
def frontend_static(filename):
    if (FRONTEND / filename).exists():
        return send_from_directory(FRONTEND, filename)
    return jsonify(error='Not found'), 404

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)
