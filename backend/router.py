import math
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import requests
from database import get_reports

OSRM_BASE = "https://router.project-osrm.org/route/v1/driving"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
REQ_HEADERS = {"User-Agent": "PotholeAI-SafeRoute/1.0"}


def geocode_place(query):
    """Resolve a human-readable place name/address into coordinates using OpenStreetMap Nominatim."""
    q = (query or "").strip()
    if not q:
        return []
    # Support direct "lat, lon" input cleanly
    if "," in q:
        parts = [p.strip() for p in q.split(",")]
        if len(parts) == 2:
            try:
                lat, lon = float(parts[0]), float(parts[1])
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    return [{"name": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}]
            except ValueError:
                pass
    try:
        r = requests.get(
            NOMINATIM_URL,
            params={"q": q, "format": "json", "limit": 5},
            headers=REQ_HEADERS,
            timeout=8,
        )
        r.raise_for_status()
        out = []
        for item in r.json():
            out.append({
                "name": item.get("display_name", q),
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
            })
        return out
    except Exception:
        return []


def _point_to_polyline_dist_m(plat, plon, poly_latlon):
    """Compute exact minimum distance (meters) from a pothole to any road segment of poly_latlon."""
    if len(poly_latlon) < 2:
        if not poly_latlon:
            return 1e9
        dy = (plat - poly_latlon[0][0]) * 111320.0
        dx = (plon - poly_latlon[0][1]) * 111320.0 * math.cos(math.radians(plat))
        return math.hypot(dx, dy)

    cos_lat = math.cos(math.radians(plat))
    pts = np.asarray(poly_latlon, dtype=np.float64)
    # Local Cartesian coordinates relative to (plat, plon) in meters -> pothole is at (0, 0)
    y = (pts[:, 0] - plat) * 111320.0
    x = (pts[:, 1] - plon) * 111320.0 * cos_lat

    x1, y1 = x[:-1], y[:-1]
    x2, y2 = x[1:], y[1:]
    dx = x2 - x1
    dy = y2 - y1
    seg_len_sq = dx * dx + dy * dy

    # Project origin (0, 0) onto each segment [A, B]: t = clamp(-A . AB / |AB|^2, 0, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(seg_len_sq > 1e-6, -(x1 * dx + y1 * dy) / seg_len_sq, 0.0)
    t = np.clip(t, 0.0, 1.0)
    px = x1 + t * dx
    py = y1 + t * dy
    dists = np.hypot(px, py)
    return float(np.min(dists))


def _fetch_osrm_routes(waypoints_lonlat, alternatives="3"):
    coords_str = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in waypoints_lonlat)
    try:
        r = requests.get(
            f"{OSRM_BASE}/{coords_str}",
            params={
                "alternatives": alternatives,
                "overview": "full",
                "geometries": "geojson",
                "steps": "false",
            },
            headers=REQ_HEADERS,
            timeout=10,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        return data.get("routes", []) if data.get("code") == "Ok" else []
    except Exception:
        return []


def _offset_via_waypoints(start_lat, start_lon, end_lat, end_lon):
    """Generate left and right perpendicular midpoint detours so multiple distinct road options are compared."""
    mid_lat = (start_lat + end_lat) / 2.0
    mid_lon = (start_lon + end_lon) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mid_lat)))

    dy_m = (end_lat - start_lat) * 111320.0
    dx_m = (end_lon - start_lon) * 111320.0 * cos_lat
    trip_m = math.hypot(dx_m, dy_m)
    if trip_m < 120:
        return []

    # Shift perpendicular by ~18% of trip length (clamped between 250m and 2200m)
    shift_m = max(250.0, min(2200.0, trip_m * 0.18))
    ux, uy = -dy_m / trip_m, dx_m / trip_m  # unit perpendicular vector in meters

    vias = []
    for sign in (1.0, -1.0):
        v_lat = mid_lat + (sign * uy * shift_m) / 111320.0
        v_lon = mid_lon + (sign * ux * shift_m) / (111320.0 * cos_lat)
        vias.append((v_lon, v_lat))
    return vias


def _google_maps_url(start_lat, start_lon, end_lat, end_lon, poly_latlon):
    """Build a Google Maps directions URL, adding a midpoint via-point so Google Maps follows the chosen safer road."""
    base = f"https://www.google.com/maps/dir/?api=1&origin={start_lat:.6f},{start_lon:.6f}&destination={end_lat:.6f},{end_lon:.6f}&travelmode=driving"
    if len(poly_latlon) >= 6:
        mid = poly_latlon[len(poly_latlon) // 2]
        base += f"&waypoints={mid[0]:.6f},{mid[1]:.6f}"
    return base


def _route_fingerprint(poly_latlon, distance_m):
    """Deduplicate identical OSRM routes that share start/mid/end points and length."""
    if not poly_latlon:
        return (0, 0, round(distance_m / 60))
    mid = poly_latlon[len(poly_latlon) // 2]
    q1 = poly_latlon[len(poly_latlon) // 4]
    return (
        round(q1[0], 3),
        round(q1[1], 3),
        round(mid[0], 3),
        round(mid[1], 3),
        round(distance_m / 100),
    )


def plan_safest_routes(start_lat, start_lon, end_lat, end_lon, corridor_m=38.0, upload_dir=None):
    """
    Fetch multiple road routes between Start and Destination, count saved potholes along each road,
    and rank routes from Safest (fewest potholes) to Most Hazardous.
    """
    raw_routes = _fetch_osrm_routes([(start_lon, start_lat), (end_lon, end_lat)], alternatives="3")

    # Query lateral detour roads in parallel so users always get alternative path options when available
    vias = _offset_via_waypoints(start_lat, start_lon, end_lat, end_lon)
    if vias:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(_fetch_osrm_routes, [(start_lon, start_lat), via, (end_lon, end_lat)], "false")
                for via in vias
            ]
            for fut in futures:
                raw_routes.extend(fut.result())

    if not raw_routes:
        raise ValueError("Could not find a drivable road route between these points. Please try closer road locations.")

    # Load verified GPS potholes from database
    all_reports = get_reports(limit=500, upload_dir=upload_dir)
    gps_potholes = [
        r for r in all_reports
        if r.get("latitude") is not None and r.get("longitude") is not None
    ]

    seen_fps = set()
    evaluated = []

    for rt in raw_routes:
        coords_lonlat = rt.get("geometry", {}).get("coordinates", [])
        if len(coords_lonlat) < 2:
            continue
        poly_latlon = [[float(c[1]), float(c[0])] for c in coords_lonlat]
        dist_m = float(rt.get("distance", 0.0))
        dur_s = float(rt.get("duration", 0.0))

        fp = _route_fingerprint(poly_latlon, dist_m)
        if fp in seen_fps:
            continue
        seen_fps.add(fp)

        # Count potholes within `corridor_m` meters of this road
        hits = []
        hazard_score = 0.0
        for p in gps_potholes:
            plat = float(p["latitude"])
            plon = float(p["longitude"])
            d_road = _point_to_polyline_dist_m(plat, plon, poly_latlon)
            if d_road <= corridor_m:
                conf = float(p.get("confidence", 0.5))
                hazard_score += conf
                hits.append({
                    "id": p["id"],
                    "latitude": plat,
                    "longitude": plon,
                    "confidence": round(conf, 2),
                    "distance_from_road_m": round(d_road, 1),
                    "image_name": p.get("image_name"),
                })

        evaluated.append({
            "pothole_count": len(hits),
            "hazard_score": round(hazard_score, 3),
            "potholes": hits,
            "distance_km": round(dist_m / 1000.0, 2),
            "distance_m": round(dist_m),
            "duration_min": max(1, round(dur_s / 60.0)),
            "duration_s": round(dur_s),
            "coordinates": poly_latlon,
            "google_maps_url": _google_maps_url(start_lat, start_lon, end_lat, end_lon, poly_latlon),
        })

    # Rank strictly by fewest potholes first, then lower cumulative hazard severity, then faster duration
    evaluated.sort(key=lambda r: (r["pothole_count"], r["hazard_score"], r["duration_s"]))
    evaluated = evaluated[:4]

    if not evaluated:
        raise ValueError("No valid road routes returned for these coordinates.")

    best_count = evaluated[0]["pothole_count"]
    worst_count = max(r["pothole_count"] for r in evaluated)

    for idx, r in enumerate(evaluated):
        r["rank"] = idx + 1
        r["recommended"] = (idx == 0)
        if idx == 0:
            if r["pothole_count"] == 0:
                r["badge"] = "Pothole-Free Road"
            elif r["pothole_count"] < worst_count:
                r["badge"] = f"Safest · Saves {worst_count - r['pothole_count']} pothole(s)"
            else:
                r["badge"] = "Recommended Best Path"
        else:
            extra = r["pothole_count"] - best_count
            r["badge"] = f"+{extra} more pothole(s)" if extra > 0 else "Alternative Route"

    return {
        "routes": evaluated,
        "total_db_potholes": len(gps_potholes),
        "safest_pothole_count": best_count,
    }
