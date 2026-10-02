import os,uuid
from pathlib import Path
from flask import Flask,request,jsonify,send_from_directory
from flask_cors import CORS
from detector import detect_pothole
from database import init_db,add_report,get_reports
BASE=Path(__file__).resolve().parent; UPLOAD=BASE/'uploads';UPLOAD.mkdir(exist_ok=True)
app=Flask(__name__);CORS(app);init_db()
@app.get('/')
def home():return 'PotholeAI backend is running.'
@app.get('/health')
def health():return jsonify(status='ok')
@app.post('/detect')
def detect():
 if 'image' not in request.files:return jsonify(error='No image provided'),400
 f=request.files['image'];name=str(uuid.uuid4())+'.jpg';path=UPLOAD/name;f.save(path)
 ds=detect_pothole(str(path));det=bool(ds);conf=max((x['confidence'] for x in ds),default=0.0)
 lat=request.form.get('latitude',type=float);lon=request.form.get('longitude',type=float);acc=request.form.get('accel_magnitude',type=float) or 0;src=request.form.get('source','web')
 rid=add_report(conf,lat,lon,acc,name,src) if det else None
 return jsonify(pothole_detected=det,confidence=conf,report_id=rid,latitude=lat,longitude=lon,accel_magnitude=acc)
@app.get('/reports')
def reports():return jsonify(reports=get_reports(min(request.args.get('limit',100,type=int),500)))
@app.get('/uploads/<path:name>')
def uploads(name):return send_from_directory(UPLOAD,name)
if __name__=='__main__':app.run(host='0.0.0.0',port=int(os.environ.get('PORT',5000)),debug=False)
