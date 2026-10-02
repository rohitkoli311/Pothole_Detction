import sqlite3
from pathlib import Path
from datetime import datetime,timezone
DB=Path(__file__).resolve().parent/'potholes.db'
def con():
 c=sqlite3.connect(DB);c.row_factory=sqlite3.Row;return c
def init_db():
 with con() as c:c.execute('CREATE TABLE IF NOT EXISTS potholes(id INTEGER PRIMARY KEY AUTOINCREMENT,confidence REAL,latitude REAL,longitude REAL,accel_magnitude REAL,image_name TEXT,source TEXT,created_at TEXT)')
def add_report(confidence,latitude,longitude,accel_magnitude,image_name,source):
 with con() as c:
  x=c.execute('INSERT INTO potholes(confidence,latitude,longitude,accel_magnitude,image_name,source,created_at) VALUES(?,?,?,?,?,?,?)',(confidence,latitude,longitude,accel_magnitude,image_name,source,datetime.now(timezone.utc).isoformat()));return x.lastrowid
def get_reports(limit):
 with con() as c:return [dict(x) for x in c.execute('SELECT * FROM potholes ORDER BY id DESC LIMIT ?',(limit,)).fetchall()]
