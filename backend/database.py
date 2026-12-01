import sqlite3
from pathlib import Path
from datetime import datetime, timezone, timedelta
from math import radians, sin, cos, asin, sqrt

DB = Path(__file__).resolve().parent / 'potholes.db'

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def con():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init_db(upload_dir=None):
    with con() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            latitude REAL, longitude REAL, show_on_map INTEGER DEFAULT 1,
            show_name INTEGER DEFAULT 1, last_seen TEXT, created_at TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS potholes(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
            confidence REAL NOT NULL, latitude REAL, longitude REAL,
            accel_magnitude REAL DEFAULT 0, image_name TEXT, source TEXT,
            created_at TEXT NOT NULL, reported_by TEXT, FOREIGN KEY(user_id) REFERENCES users(id))''')
        cols = {r['name'] for r in c.execute('PRAGMA table_info(users)').fetchall()}
        for name, definition in [('latitude','REAL'),('longitude','REAL'),('show_on_map','INTEGER DEFAULT 1'),('show_name','INTEGER DEFAULT 1'),('last_seen','TEXT')]:
            if name not in cols: c.execute(f'ALTER TABLE users ADD COLUMN {name} {definition}')
        pcols = {r['name'] for r in c.execute('PRAGMA table_info(potholes)').fetchall()}
        if 'user_id' not in pcols: c.execute('ALTER TABLE potholes ADD COLUMN user_id INTEGER')
        if 'reported_by' not in pcols: c.execute('ALTER TABLE potholes ADD COLUMN reported_by TEXT')
        if 'complaint_sent_at' not in pcols: c.execute('ALTER TABLE potholes ADD COLUMN complaint_sent_at TEXT')
        if 'complaint_to' not in pcols: c.execute('ALTER TABLE potholes ADD COLUMN complaint_to TEXT')
        c.commit()
    if upload_dir:
        sync_potholes_with_disk(upload_dir)

def sync_potholes_with_disk(upload_dir):
    """
    Check all potholes in the database.
    If the image file was deleted from the uploads directory, remove the row from the database
    so it disappears immediately from the map and dashboard.
    """
    if not upload_dir:
        return 0
    upload_dir = Path(upload_dir)
    with con() as c:
        rows = c.execute('SELECT id, image_name FROM potholes').fetchall()
        to_delete = []
        for r in rows:
            img = r['image_name']
            if img:
                img_path = upload_dir / img
                if not img_path.exists():
                    to_delete.append(r['id'])
        if to_delete:
            c.executemany('DELETE FROM potholes WHERE id=?', [(i,) for i in to_delete])
            c.commit()
    return len(to_delete)

def delete_pothole_report(report_id, upload_dir=None):
    """Delete a single pothole report by ID and clean up its image file from disk."""
    with con() as c:
        row = c.execute('SELECT image_name FROM potholes WHERE id=?', (report_id,)).fetchone()
        if not row:
            return False
        img_name = row['image_name']
        c.execute('DELETE FROM potholes WHERE id=?', (report_id,))
        c.commit()
    if img_name and upload_dir:
        try:
            (Path(upload_dir) / img_name).unlink(missing_ok=True)
        except Exception:
            pass
    return True

def clear_all_reports(upload_dir=None):
    """Admin-only: delete all pothole reports and clear all uploaded evidence images."""
    with con() as c:
        rows = c.execute('SELECT image_name FROM potholes').fetchall()
        count = len(rows)
        c.execute('DELETE FROM potholes')
        c.commit()
    removed_files = 0
    if upload_dir:
        ud = Path(upload_dir)
        for p in ud.iterdir():
            if p.is_file():
                try:
                    p.unlink()
                    removed_files += 1
                except OSError:
                    pass
    return count, removed_files

def get_or_create_user(name):
    name = ' '.join(str(name or '').strip().split())[:30]
    if len(name) < 2: raise ValueError('Enter a display name with at least 2 characters.')
    now = now_iso()
    with con() as c:
        row = c.execute('SELECT id FROM users WHERE name=? COLLATE NOCASE ORDER BY id LIMIT 1', (name,)).fetchone()
        if row:
            uid = row['id']; c.execute('UPDATE users SET last_seen=? WHERE id=?', (now, uid))
        else:
            cur = c.execute('INSERT INTO users(name,last_seen,created_at) VALUES(?,?,?)', (name, now, now)); uid = cur.lastrowid
        c.commit()
    return uid

def get_user(user_id):
    with con() as c:
        row = c.execute('SELECT id,name,show_on_map,show_name,latitude,longitude,last_seen,created_at FROM users WHERE id=?', (user_id,)).fetchone()
        return dict(row) if row else None

def touch_user(user_id):
    with con() as c: c.execute('UPDATE users SET last_seen=? WHERE id=?', (now_iso(), user_id)); c.commit()

def update_user_location(user_id, lat, lon):
    with con() as c: c.execute('UPDATE users SET latitude=?,longitude=?,last_seen=? WHERE id=?', (lat, lon, now_iso(), user_id)); c.commit()

def update_privacy(user_id, show_on_map, show_name):
    with con() as c: c.execute('UPDATE users SET show_on_map=?,show_name=?,last_seen=? WHERE id=?', (int(show_on_map), int(show_name), now_iso(), user_id)); c.commit()

def get_active_users(exclude_user_id=None, seconds=90):
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
    with con() as c:
        q = '''SELECT id,name,latitude,longitude,last_seen,show_name FROM users
               WHERE show_on_map=1 AND last_seen >= ?'''; params=[cutoff]
        if exclude_user_id is not None: q += ' AND id != ?'; params.append(exclude_user_id)
        return [dict(r) for r in c.execute(q, params).fetchall()]

def distance_m(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2): return 1e12
    r=6371000; p=radians
    dlat=p(lat2-lat1); dlon=p(lon2-lon1)
    a=sin(dlat/2)**2+cos(p(lat1))*cos(p(lat2))*sin(dlon/2)**2
    return 2*r*asin(sqrt(min(1,a)))

def add_report(confidence, latitude, longitude, accel_magnitude, image_name, source, user_id=None, reported_by=None):
    """Save pothole evidence. If nearby pothole detected within the last 15 seconds, update with better image; otherwise save as new report."""
    now = now_iso()
    with con() as c:
        # If manual upload, always save
        if source == 'upload':
            cur = c.execute('''INSERT INTO potholes(user_id,confidence,latitude,longitude,accel_magnitude,image_name,source,created_at,reported_by)
                               VALUES(?,?,?,?,?,?,?,?,?)''', (user_id, confidence, latitude, longitude, accel_magnitude, image_name, source, now, (reported_by or 'Anonymous rider')[:60]))
            c.commit(); return cur.lastrowid, None, True

        nearby = None
        if latitude is not None and longitude is not None:
            # Check within last 15 seconds and within 15 meters to prevent burst spam from same frame
            candidates = c.execute('''SELECT * FROM potholes WHERE latitude IS NOT NULL AND longitude IS NOT NULL
                                      AND created_at >= ? ORDER BY id DESC LIMIT 50''',
                                   ((datetime.now(timezone.utc)-timedelta(seconds=15)).isoformat(),)).fetchall()
            for row in candidates:
                if distance_m(latitude, longitude, row['latitude'], row['longitude']) <= 15:
                    nearby = row; break
        if nearby:
            if float(confidence) >= float(nearby['confidence']):
                old_image = nearby['image_name']
                c.execute('UPDATE potholes SET confidence=?,accel_magnitude=?,image_name=?,source=?,user_id=?,reported_by=?,created_at=? WHERE id=?',
                          (confidence, accel_magnitude, image_name, source, user_id, (reported_by or 'Anonymous rider')[:60], now, nearby['id']))
                c.commit()
                return nearby['id'], old_image, True
            c.commit()
            return nearby['id'], image_name, False
        cur = c.execute('''INSERT INTO potholes(user_id,confidence,latitude,longitude,accel_magnitude,image_name,source,created_at,reported_by)
                           VALUES(?,?,?,?,?,?,?,?,?)''', (user_id, confidence, latitude, longitude, accel_magnitude, image_name, source, now, (reported_by or 'Anonymous rider')[:60]))
        c.commit(); return cur.lastrowid, None, True

def get_reports(limit=100, upload_dir=None):
    if upload_dir:
        sync_potholes_with_disk(upload_dir)
    with con() as c:
        rows = c.execute('''SELECT p.*, COALESCE(p.reported_by, u.name, 'Anonymous rider') AS user_name FROM potholes p LEFT JOIN users u ON u.id=p.user_id ORDER BY p.id DESC LIMIT ?''', (limit,)).fetchall()
        return [dict(x) for x in rows]

def cleanup_orphan_uploads(upload_dir):
    """Delete files not referenced by a pothole row, including old failed/duplicate previews."""
    upload_dir = Path(upload_dir)
    with con() as c: keep = {r['image_name'] for r in c.execute('SELECT image_name FROM potholes WHERE image_name IS NOT NULL').fetchall()}
    removed = 0
    for p in upload_dir.iterdir():
        if p.is_file() and p.name not in keep:
            try: p.unlink(); removed += 1
            except OSError: pass
    return removed
