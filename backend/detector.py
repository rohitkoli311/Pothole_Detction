import os
import cv2
import numpy as np
from pathlib import Path
from ultralytics import YOLO

BASE = Path(__file__).resolve().parent.parent
MODEL_PATH = Path(os.environ.get('MODEL_PATH', BASE / 'models' / 'best.pt'))
COCO_MODEL_PATH = BASE / 'models' / 'yolov8n.pt'
if not COCO_MODEL_PATH.exists():
    COCO_MODEL_PATH = BASE / 'yolov8n.pt'

pothole_model = YOLO(str(MODEL_PATH))
coco_model = YOLO(str(COCO_MODEL_PATH)) if COCO_MODEL_PATH.exists() else None

# Common objects that indicate an image is an indoor/personal scene, NOT a road surface:
NON_ROAD_CLASSES = {
    'person', 'cat', 'dog', 'horse', 'sheep', 'cow', 'elephant', 'bear', 'zebra', 'giraffe',
    'chair', 'couch', 'bed', 'dining table', 'toilet',
    'tv', 'laptop', 'mouse', 'remote', 'keyboard', 'cell phone',
    'microwave', 'oven', 'toaster', 'sink', 'refrigerator', 'book', 'clock', 'vase',
    'bottle', 'wine glass', 'cup', 'fork', 'knife', 'spoon', 'bowl', 'banana', 'apple', 'sandwich', 'pizza'
}

def verify_and_detect_pothole(path, min_conf=0.45):
    """
    Intelligent AI verification filter:
    1. Checks if the image contains indoor or non-road dominant objects (person/selfie, furniture, gadgets).
    2. Runs YOLO pothole model and applies physical/geometric plausibility filters.
    3. Analyzes road surface color saturation to reject non-asphalt surfaces (green grass, colorful clothing, etc.).
    Returns: dict(
        is_pothole=bool,
        confidence=float,
        detections=list,
        reason=str
    )
    """
    path = str(path)

    # 1. Non-road object AI check (COCO detector)
    if coco_model is not None:
        try:
            coco_res = coco_model(path, verbose=False)[0]
            for b in coco_res.boxes:
                cls_id = int(b.cls[0])
                cls_name = coco_model.names.get(cls_id, '')
                conf = float(b.conf[0])
                if cls_name in NON_ROAD_CLASSES and conf >= 0.40:
                    return {
                        'is_pothole': False,
                        'confidence': 0.0,
                        'detections': [],
                        'reason': f"AI Filter: Detected non-road object ({cls_name}). Only road potholes can be saved."
                    }
        except Exception:
            pass

    # 2. Pothole Model Detection
    try:
        results = pothole_model(path, verbose=False, conf=0.35)
    except Exception as e:
        return {
            'is_pothole': False,
            'confidence': 0.0,
            'detections': [],
            'reason': f"AI Model execution error: {str(e)}"
        }

    raw_boxes = []
    for r in results:
        w, h = r.orig_shape[1], r.orig_shape[0]
        for b in r.boxes:
            conf = float(b.conf[0])
            xyxy = b.xyxy[0].tolist()
            x1, y1, x2, y2 = xyxy[0]/w, xyxy[1]/h, xyxy[2]/w, xyxy[3]/h
            raw_boxes.append({
                'confidence': conf,
                'x1': x1, 'y1': y1, 'x2': x2, 'y2': y2,
                'bw': x2 - x1, 'bh': y2 - y1
            })

    if not raw_boxes:
        return {
            'is_pothole': False,
            'confidence': 0.0,
            'detections': [],
            'reason': "AI Filter: No pothole pattern detected in this image."
        }

    # 3. Geometric and physical plausibility check
    valid_boxes = []
    for b in raw_boxes:
        conf = b['confidence']
        bw, bh = b['bw'], b['bh']
        area = bw * bh
        ar = bw / (bh + 1e-6)

        # Confidence threshold
        if conf < min_conf:
            continue

        # Check bounds: reject full-screen false positives or tiny single-pixel noise
        if bw > 0.92 or bh > 0.90 or area > 0.72 or area < 0.003:
            continue

        # Aspect ratio check: pothole must be reasonably shaped, not razor-thin line
        if ar < 0.15 or ar > 6.5:
            continue

        # Position check: road potholes do not float in the top 10% (sky/horizon)
        if b['y1'] < 0.05 and b['y2'] < 0.18:
            continue

        valid_boxes.append({
            'confidence': conf,
            'x1': b['x1'], 'y1': b['y1'], 'x2': b['x2'], 'y2': b['y2']
        })

    if not valid_boxes:
        best_raw = max((b['confidence'] for b in raw_boxes), default=0.0)
        return {
            'is_pothole': False,
            'confidence': best_raw,
            'detections': [],
            'reason': f"AI Filter: Region does not match road pothole dimensions (confidence: {round(best_raw*100)}%)."
        }

    # 4. Road surface color saturation & texture check using OpenCV
    try:
        img = cv2.imread(path)
        if img is not None:
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            mean_sat = np.mean(hsv[:, :, 1])
            # High saturation means bright grass, skin, clothes, colorful rooms, etc.
            # Asphalt/road is neutral charcoal/gray with low saturation
            if mean_sat > 115:
                return {
                    'is_pothole': False,
                    'confidence': 0.0,
                    'detections': [],
                    'reason': f"AI Filter: Surface color does not match road asphalt (saturation too high)."
                }
    except Exception:
        pass

    best_conf = max(b['confidence'] for b in valid_boxes)
    return {
        'is_pothole': True,
        'confidence': best_conf,
        'detections': valid_boxes,
        'reason': f"Verified road pothole ({round(best_conf*100)}% confidence)"
    }

def detect_pothole(path):
    """Backward compatibility wrapper returning list of valid detections."""
    res = verify_and_detect_pothole(path, min_conf=0.40)
    return res['detections'] if res['is_pothole'] else []
