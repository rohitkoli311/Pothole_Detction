import os, uuid, json
from pathlib import Path
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from detector import verify_and_detect_pothole, detect_pothole
from reporter import send_pothole_complaint, load_email_config, save_email_config
from database import (init_db, get_or_create_user, get_user, touch_user, update_user_location,
                      update_privacy, get_active_users, add_report, get_reports, cleanup_orphan_uploads,
                      sync_potholes_with_disk, delete_pothole_report)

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
    return jsonify(status='ok')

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

    f = request.files['image']
    name = str(uuid.uuid4()) + '.jpg'
    path = UPLOAD / name
    f.save(path)

    # Run Intelligent AI Verification Filter
    # min_conf=0.45: rejects random noise, persons, indoor objects, non-asphalt surfaces
    check = verify_and_detect_pothole(str(path), min_conf=0.45)
    if not check['is_pothole']:
        path.unlink(missing_ok=True)
        return jsonify(
            pothole_detected=False,
            saved=False,
            confidence=check['confidence'],
            error=check['reason'],
            filtered_by_ai=True
        ), 200

    confidence = check['confidence']
    detections = check['detections']
    lat = request.form.get('latitude', type=float)
    lon = request.form.get('longitude', type=float)
    acc = request.form.get('accel_magnitude', type=float) or 0.0

    if evidence and save:
        # Fallback to user's saved location in database if GPS coordinates were not attached to the form
        if (lat is None or lon is None) and u:
            if u.get('latitude') is not None and u.get('longitude') is not None:
                lat = float(u['latitude'])
                lon = float(u['longitude'])

        reported_by = (request.form.get('display_name') or (u['name'] if u else 'Anonymous rider')).strip()[:60] or 'Anonymous rider'
        rid, discarded, kept = add_report(confidence, lat, lon, acc, name, source, u['id'] if u else None, reported_by)
        if discarded:
            try:
                (UPLOAD / discarded).unlink(missing_ok=True)
            except Exception:
                pass
        if not kept:
            path.unlink(missing_ok=True)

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
            message=check['reason']
        )

    if evidence:
        path.unlink(missing_ok=True)
        return jsonify(error='Evidence uploads require save=1.'), 400

    # Live preview / scanner detection frame (not saving)
    path.unlink(missing_ok=True)
    return jsonify(
        pothole_detected=True,
        confidence=confidence,
        report_id=None,
        latitude=lat,
        longitude=lon,
        accel_magnitude=acc,
        detections=detections,
        image_url=None,
        saved=False,
        message=check['reason']
    )

@app.get('/reports')
def reports():
    sync_potholes_with_disk(UPLOAD)
    limit = max(1, min(request.args.get('limit', 100, type=int), 500))
    return jsonify(reports=get_reports(limit=limit, upload_dir=UPLOAD))

@app.delete('/reports/<int:report_id>')
def delete_report(report_id):
    ok = delete_pothole_report(report_id, UPLOAD)
    if ok:
        return jsonify(success=True, id=report_id)
    return jsonify(error='Report not found'), 404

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
        default_recipient=cfg.get('default_recipient', 'pmc.roadcomplaints@gmail.com')
    )

@app.post('/email/config')
def update_email_config():
    d = request.get_json(silent=True) or {}
    cfg = load_email_config()
    if 'sender_email' in d: cfg['sender_email'] = d['sender_email'].strip()
    if 'default_recipient' in d: cfg['default_recipient'] = d['default_recipient'].strip()
    save_email_config(cfg)
    return jsonify(ok=True)

@app.post('/reports/cleanup')
def cleanup_reports():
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
