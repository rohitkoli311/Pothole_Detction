import os
from pathlib import Path
from ultralytics import YOLO
BASE=Path(__file__).resolve().parent.parent
MODEL=Path(os.environ.get('MODEL_PATH',BASE/'models'/'best.pt'))
model=YOLO(str(MODEL))
def detect_pothole(path):
 r=model(path,verbose=False);out=[]
 for x in r:
  for b in x.boxes:out.append({'confidence':float(b.conf[0])})
 return out
