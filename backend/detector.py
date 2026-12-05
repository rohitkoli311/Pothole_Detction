import os
import urllib.request
import cv2
import numpy as np
from pathlib import Path
import torch
import ultralytics
from ultralytics import YOLO

# Optimize PyTorch CPU execution
if not torch.cuda.is_available():
    cpus = os.cpu_count() or 4
    torch.set_num_threads(min(4, cpus))

BASE = Path(__file__).resolve().parent.parent
_YOLO26_POTHOLE = BASE / 'models' / 'yolo26_best.pt'
_LEGACY_POTHOLE = BASE / 'models' / 'best.pt'
_YOLO26_POTHOLE_URL = "https://huggingface.co/mfranzon/pothole-yolo26/resolve/main/best.pt"

if not _YOLO26_POTHOLE.exists() and not os.environ.get('MODEL_PATH'):
    try:
        _YOLO26_POTHOLE.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading YOLO26 pothole weights to {_YOLO26_POTHOLE}...", flush=True)
        urllib.request.urlretrieve(_YOLO26_POTHOLE_URL, str(_YOLO26_POTHOLE))
    except Exception as _dl_err:
        print(f"YOLO26 download skipped ({_dl_err}), falling back to best.pt", flush=True)

MODEL_PATH = Path(os.environ.get('MODEL_PATH', _YOLO26_POTHOLE if _YOLO26_POTHOLE.exists() else _LEGACY_POTHOLE))

_YOLO26_COCO = BASE / 'models' / 'yolo26n.pt'
_LEGACY_COCO = BASE / 'models' / 'yolov8n.pt'
if _YOLO26_COCO.exists():
    COCO_MODEL_PATH = _YOLO26_COCO
elif _LEGACY_COCO.exists():
    COCO_MODEL_PATH = _LEGACY_COCO
else:
    COCO_MODEL_PATH = BASE / 'yolov8n.pt'

pothole_model = YOLO(str(MODEL_PATH))
coco_model = YOLO(str(COCO_MODEL_PATH)) if COCO_MODEL_PATH.exists() else None

ACTIVE_MODEL_NAME = "YOLO26" if "yolo26" in MODEL_PATH.name.lower() else "YOLO"
MODEL_INFO = {
    "engine": ACTIVE_MODEL_NAME,
    "pothole_weights": MODEL_PATH.name,
    "coco_weights": COCO_MODEL_PATH.name if COCO_MODEL_PATH.exists() else None,
    "ultralytics": ultralytics.__version__,
}

# Non-road subjects that indicate an indoor/personal scene when dominant:
# Note: 'laptop', 'tv', and 'cell phone' are intentionally omitted so pothole photos on screens can still be tested.
SCENE_NON_ROAD_CLASSES = {
    'person', 'cat', 'dog', 'horse', 'sheep', 'cow',
    'couch', 'bed', 'toilet', 'refrigerator',
    'dining table', 'chair', 'potted plant', 'sink', 'oven', 'microwave'
}

# Objects that must NOT overlap a candidate pothole bounding box (stops tires, bumpers, keyboards, cups, hands, etc.)
OVERLAP_NON_ROAD_CLASSES = SCENE_NON_ROAD_CLASSES | {
    'car', 'truck', 'bus', 'motorcycle', 'bicycle',
    'keyboard', 'mouse', 'bottle', 'cup', 'book', 'bowl',
    'backpack', 'handbag', 'suitcase', 'umbrella', 'bench',
    'clock', 'vase', 'sports ball', 'remote', 'tie', 'teddy bear'
}

def _estimate_blur(img_bgr):
    """Fast blur metric on a 160x120 thumbnail (<1ms). Lower value = more motion blur."""
    small = cv2.resize(img_bgr, (160, 120), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())

def _deblur_sharpen(img_bgr):
    """Fast edge-restoring unsharp mask to recover pothole contours from driving motion blur."""
    blur = cv2.GaussianBlur(img_bgr, (0, 0), 1.6)
    return cv2.addWeighted(img_bgr, 1.55, blur, -0.55, 0)

def _box_overlap_ratio(pbox, obox):
    """Fraction of candidate pothole box pbox=(x1,y1,x2,y2) overlapped by object obox=(x1,y1,x2,y2)."""
    ix1 = max(pbox[0], obox[0])
    iy1 = max(pbox[1], obox[1])
    ix2 = min(pbox[2], obox[2])
    iy2 = min(pbox[3], obox[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    p_area = max(1e-6, (pbox[2] - pbox[0]) * (pbox[3] - pbox[1]))
    return inter / p_area

def verify_and_detect_pothole(image_input, min_conf=0.38, fast_mode=False, speed_kmh=0.0, accel_magnitude=0.0):
    """
    Strict Real-Pothole-Only Verification:
    - Accepts either a file path (str/Path) or an in-memory BGR numpy array (from cv2).
    - fast_mode=True optimizes live driving inference (imgsz=416, targeted motion-deblur).
    - Enforces real road asphalt saturation, roughness/edge density, and contrast texture checks
      to reject smooth shadows, walls, tiles, grass, and flat dark surfaces.
    - Uses COCO scene + bounding-box overlap rejection to block people, indoor items, keyboards,
      car wheels, and non-pothole objects while keeping screen-test compatibility.
    """
    # 1. Load image
    if isinstance(image_input, (str, Path)):
        img = cv2.imread(str(image_input))
        if img is None:
            return {
                'is_pothole': False,
                'confidence': 0.0,
                'detections': [],
                'reason': "Unable to read image."
            }
    elif isinstance(image_input, np.ndarray):
        img = image_input
    else:
        return {
            'is_pothole': False,
            'confidence': 0.0,
            'detections': [],
            'reason': "Invalid image format."
        }

    ih, iw = img.shape[:2]
    if ih < 10 or iw < 10:
        return {
            'is_pothole': False,
            'confidence': 0.0,
            'detections': [],
            'reason': "Image resolution too small."
        }

    max_dim = 768 if fast_mode else 1024
    if max(ih, iw) > max_dim:
        scale = float(max_dim) / max(ih, iw)
        proc_img = cv2.resize(img, (int(iw * scale), int(ih * scale)), interpolation=cv2.INTER_AREA)
    else:
        proc_img = img

    is_moving_fast = float(speed_kmh or 0.0) >= 18.0
    has_road_jolt = abs(float(accel_magnitude or 0.0) - 9.81) >= 4.2 if accel_magnitude else False
    if fast_mode or is_moving_fast:
        blur_score = _estimate_blur(proc_img)
        if blur_score < 60.0:
            proc_img = _deblur_sharpen(proc_img)

    # Strict confidence floor to eliminate non-pothole false detections
    infer_sz = 480 if fast_mode else 512
    effective_min_conf = max(0.38, min_conf)
    if fast_mode and (is_moving_fast or has_road_jolt):
        effective_min_conf = 0.35

    # 2. Primary Pothole Inference (YOLO26 end-to-end NMS-free architecture)
    try:
        with torch.inference_mode():
            results = pothole_model(
                proc_img,
                verbose=False,
                imgsz=infer_sz,
                conf=max(0.28, effective_min_conf - 0.05)
            )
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
            x1 = max(0.0, min(1.0, xyxy[0] / w))
            y1 = max(0.0, min(1.0, xyxy[1] / h))
            x2 = max(0.0, min(1.0, xyxy[2] / w))
            y2 = max(0.0, min(1.0, xyxy[3] / h))
            bw, bh = x2 - x1, y2 - y1
            raw_boxes.append({
                'confidence': conf,
                'x1': x1, 'y1': y1, 'x2': x2, 'y2': y2,
                'bw': bw, 'bh': bh
            })

    if not raw_boxes:
        return {
            'is_pothole': False,
            'confidence': 0.0,
            'detections': [],
            'reason': "AI Filter: No real pothole detected."
        }

    # 3. Strict geometric, color, contrast, and broken-edge texture validation
    valid_boxes = []
    for b in raw_boxes:
        conf = b['confidence']
        bw, bh = b['bw'], b['bh']
        area = bw * bh
        ar = bw / (bh + 1e-6)

        if conf < effective_min_conf:
            continue

        # Reject oversized full-frame artifacts and tiny specks
        if bw > 0.92 or bh > 0.92 or area > 0.75 or area < 0.0012:
            continue

        # Accommodate real pothole aspect ratios (including portrait phone frames seeing wide lane potholes)
        if ar < 0.08 or ar > 14.0:
            continue

        # Reject sky/ceiling artifacts
        if b['y2'] < 0.04:
            continue

        # Analyze ROI + slight context margin
        rx1 = max(0, int((b['x1'] - 0.05 * bw) * iw))
        ry1 = max(0, int((b['y1'] - 0.05 * bh) * ih))
        rx2 = min(iw, int((b['x2'] + 0.05 * bw) * iw))
        ry2 = min(ih, int((b['y2'] + 0.05 * bh) * ih))
        roi = img[ry1:ry2, rx1:rx2]
        if roi.size > 0:
            hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
            mean_sat = float(np.mean(hsv[:, :, 1]))
            # Real asphalt/road potholes have muted saturation; blocks grass, colorful clothes, signs, toys
            if mean_sat > 125.0:
                continue

            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            std_gray = float(np.std(gray))
            # Real potholes have contrast/depth variation; blocks flat shadows, smooth walls, plain mats
            if std_gray < 14.0:
                continue

            edge_density = float(np.mean(cv2.Canny(gray, 50, 150) > 0))
            # Real potholes have fractured edges; blocks soft blurred blobs or smooth gradients
            if edge_density < 0.06:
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
            'reason': f"AI Filter: Rejected — does not match real road pothole criteria (confidence: {round(best_raw*100)}%)."
        }

    # 4. Non-road object gating via COCO (both scene-level and per-box overlap)
    if coco_model is not None:
        try:
            with torch.inference_mode():
                coco_res = coco_model(proc_img, verbose=False, imgsz=320, conf=0.45)[0]
            ih_proc, iw_proc = proc_img.shape[:2]
            coco_objects = []
            for b in coco_res.boxes:
                cls_id = int(b.cls[0])
                cls_name = coco_model.names.get(cls_id, '')
                conf = float(b.conf[0])
                c = b.xyxy[0].tolist()
                obox = (c[0] / iw_proc, c[1] / ih_proc, c[2] / iw_proc, c[3] / ih_proc)
                box_area = max(0.0, obox[2] - obox[0]) * max(0.0, obox[3] - obox[1])

                # Reject entire frame if a dominant indoor/personal subject fills the scene
                if cls_name in SCENE_NON_ROAD_CLASSES and conf >= 0.45 and box_area > 0.14:
                    return {
                        'is_pothole': False,
                        'confidence': 0.0,
                        'detections': [],
                        'reason': f"AI Filter: Non-road subject detected ({cls_name}). Only real road potholes are accepted."
                    }

                if cls_name in OVERLAP_NON_ROAD_CLASSES and conf >= 0.45:
                    coco_objects.append((cls_name, obox))

            # Filter out any candidate pothole box that actually belongs to a COCO object (tire, keyboard, cup, etc.)
            if coco_objects:
                filtered_boxes = []
                rejected_names = []
                for vb in valid_boxes:
                    pbox = (vb['x1'], vb['y1'], vb['x2'], vb['y2'])
                    overlapped_by = None
                    for cls_name, obox in coco_objects:
                        if _box_overlap_ratio(pbox, obox) >= 0.25:
                            overlapped_by = cls_name
                            break
                    if overlapped_by:
                        rejected_names.append(overlapped_by)
                    else:
                        filtered_boxes.append(vb)
                valid_boxes = filtered_boxes
                if not valid_boxes:
                    return {
                        'is_pothole': False,
                        'confidence': 0.0,
                        'detections': [],
                        'reason': f"AI Filter: Object detected ({rejected_names[0]}), not a real pothole."
                    }
        except Exception:
            pass

    best_conf = max(b['confidence'] for b in valid_boxes)
    return {
        'is_pothole': True,
        'confidence': best_conf,
        'detections': valid_boxes,
        'reason': f"Verified real pothole ({round(best_conf*100)}% confidence)"
    }

def detect_pothole(path):
    """Backward compatibility wrapper returning list of valid detections."""
    res = verify_and_detect_pothole(path, min_conf=0.40)
    return res['detections'] if res['is_pothole'] else []
