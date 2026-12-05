import math
import re
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import requests
from database import get_reports

OSRM_BASE = "https://router.project-osrm.org/route/v1/driving"
NOMINIM_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_URL = "https://photon.komoot.io/api/"
ARCGIS_FIND_URL = "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates"
REQ_HEADERS = {"User-Agent": "PotholeAI-SafeRoute/2.0"}

# In-memory cache so repeated autocomplete/route lookups are instant
_GEOCODE_CACHE = {}

_TYPO_MAP = {
    "isckon": "iskcon",
    "iskon": "iskcon",
    "tmple": "temple",
    "temlpe": "temple",
    "tample": "temple",
    "mandir": "temple",
    "enginnering": "engineering",
    "enginering": "engineering",
    "engineeering": "engineering",
    "engg": "engineering",
    "colg": "college",
    "clg": "college",
    "clge": "college",
    "unversity": "university",
    "univ": "university",
    "stn": "station",
    "sttn": "station",
    "rd": "road",
    "hwy": "highway",
    "hosp": "hospital",
    "mkt": "market",
    "katarj": "katraj",
    "katrj": "katraj",
    "swargat": "swargate",
    "shivjinagar": "shivajinagar",
}


def _normalize_query(q):
    cleaned = re.sub(r"[^\w\s,.-]", " ", q).strip()
    tokens = re.split(r"(\s+|,)", cleaned)
    fixed = []
    for tok in tokens:
        low = tok.lower()
        fixed.append(_TYPO_MAP.get(low, tok))
    norm = re.sub(r"\s+", " ", "".join(fixed)).strip(" ,")
    return norm


def _photon_search(q, bias_lat, bias_lon):
    try:
        r = requests.get(
            PHOTON_URL,
            params={"q": q, "lat": bias_lat, "lon": bias_lon, "limit": 5},
            headers=REQ_HEADERS,
            timeout=(2.5, 3.5),
        )
        if r.status_code != 200:
            return []
        out = []
        for f in r.json().get("features", []):
            props = f.get("properties", {})
            coords = f.get("geometry", {}).get("coordinates", [])
            if len(coords) < 2:
                continue
            title = props.get("name") or props.get("street") or props.get("city") or q
            sub_parts = [p for p in (props.get("street"), props.get("district"), props.get("city"), props.get("state")) if p and p != title]
            sub = ", ".join(dict.fromkeys(sub_parts))
            out.append({
                "title": title,
                "subtitle": sub,
                "name": f"{title}, {sub}" if sub else title,
                "lat": float(coords[1]),
                "lon": float(coords[0]),
                "source": "photon",
            })
        return out
    except Exception:
        return []


def _arcgis_search(q, bias_lat, bias_lon):
    try:
        r = requests.get(
            ARCGIS_FIND_URL,
            params={
                "SingleLine": q,
                "location": f"{bias_lon},{bias_lat}",
                "f": "json",
                "maxLocations": 5,
                "outFields": "PlaceName,Place_addr,City,Region",
            },
            headers=REQ_HEADERS,
            timeout=(2.5, 3.5),
        )
        if r.status_code != 200:
            return []
        out = []
        for c in r.json().get("candidates", []):
            if float(c.get("score", 0)) < 65:
                continue
            loc = c.get("location", {})
            if "y" not in loc or "x" not in loc:
                continue
            attrs = c.get("attributes", {})
            addr = c.get("address", q)
            title = attrs.get("PlaceName") or addr.split(",")[0].strip()
            sub = attrs.get("Place_addr") or ", ".join(p.strip() for p in addr.split(",")[1:]).strip()
            out.append({
                "title": title,
                "subtitle": sub,
                "name": addr,
                "lat": float(loc["y"]),
                "lon": float(loc["x"]),
                "source": "arcgis",
            })
        return out
    except Exception:
        return []


def _nominatim_search(q, bias_lat=None, bias_lon=None):
    try:
        params = {"q": q, "format": "json", "limit": 4}
        if bias_lat is not None and bias_lon is not None:
            params["viewbox"] = f"{bias_lon - 0.5},{bias_lat + 0.5},{bias_lon + 0.5},{bias_lat - 0.5}"
        r = requests.get(NOMINIM_URL, params=params, headers=REQ_HEADERS, timeout=(2.5, 4.0))
        if r.status_code != 200:
            return []
        out = []
        for item in r.json():
            disp = item.get("display_name", q)
            parts = [p.strip() for p in disp.split(",")]
            title = parts[0]
            sub = ", ".join(parts[1:4])
            out.append({
                "title": title,
                "subtitle": sub,
                "name": disp,
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "source": "nominatim",
            })
        return out
    except Exception:
        return []


def _dist_deg_sq(lat1, lon1, lat2, lon2):
    return (lat1 - lat2) ** 2 + (lon1 - lon2) ** 2


def geocode_place(query, bias_lat=18.5204, bias_lon=73.8567):
    """
    Google-Maps-style fuzzy & location-biased place lookup and autocomplete.
    Handles spelling typos (e.g. 'Isckon Tmple', 'enginnering'), coordinates, and partial phrases.
    """
    q = (query or "").strip()
    if not q:
        return []

    if "," in q:
        parts = [p.strip() for p in q.split(",")]
        if len(parts) == 2:
            try:
                lat, lon = float(parts[0]), float(parts[1])
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    return [{"title": f"{lat:.5f}, {lon:.5f}", "subtitle": "Pinned Coordinates", "name": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}]
            except ValueError:
                pass

    norm_q = _normalize_query(q)
    cache_key = (norm_q.lower(), round(float(bias_lat or 18.5204), 2), round(float(bias_lon or 73.8567), 2))
    if cache_key in _GEOCODE_CACHE:
        return _GEOCODE_CACHE[cache_key]

    b_lat = float(bias_lat if bias_lat is not None else 18.5204)
    b_lon = float(bias_lon if bias_lon is not None else 73.8567)

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_arc = pool.submit(_arcgis_search, norm_q, b_lat, b_lon)
        f_pho = pool.submit(_photon_search, norm_q, b_lat, b_lon)
        f_nom = pool.submit(_nominatim_search, norm_q, b_lat, b_lon)
        combined = f_arc.result() + f_pho.result() + f_nom.result()

    # Fallback: if full string had extra misspelled words, try key words (first 2 words or before comma)
    if not combined:
        words = [w for w in re.split(r"[\s,]+", norm_q) if len(w) >= 2]
        if len(words) >= 2:
            short_q = " ".join(words[:2])
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_arc2 = pool.submit(_arcgis_search, short_q, b_lat, b_lon)
                f_pho2 = pool.submit(_photon_search, short_q, b_lat, b_lon)
                combined = f_arc2.result() + f_pho2.result()

    # Deduplicate nearby identical places (< ~120m apart with similar names)
    dedup = []
    for item in combined:
        dup = False
        for existing in dedup:
            if abs(item["lat"] - existing["lat"]) < 0.0012 and abs(item["lon"] - existing["lon"]) < 0.0012:
                dup = True
                break
        if not dup:
            dedup.append(item)

    # Score by how well place title/name matches query keywords AND proximity to user's region
    q_words = [w.lower() for w in re.split(r"[\s,.-]+", norm_q) if len(w) >= 3 and w.lower() not in {"the", "and", "near", "road"}]
    lead_word = q_words[0] if q_words else ""

    def _rank_key(it):
        name_l = it.get("name", "").lower()
        title_l = it.get("title", "").lower()
        token_hits = sum(1 for w in q_words if w in name_l)
        lead_hit = 1 if (lead_word and lead_word in title_l) else 0
        dsq = _dist_deg_sq(it["lat"], it["lon"], b_lat, b_lon)
        is_local = 1 if dsq < 1.5 else 0
        return (-is_local, -lead_hit, -token_hits, dsq)

    dedup.sort(key=_rank_key)

    results = dedup[:6]
    if results:
        if len(_GEOCODE_CACHE) > 200:
            _GEOCODE_CACHE.clear()
        _GEOCODE_CACHE[cache_key] = results
    return results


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
    y = (pts[:, 0] - plat) * 111320.0
    x = (pts[:, 1] - plon) * 111320.0 * cos_lat

    x1, y1 = x[:-1], y[:-1]
    x2, y2 = x[1:], y[1:]
    dx = x2 - x1
    dy = y2 - y1
    seg_len_sq = dx * dx + dy * dy

    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(seg_len_sq > 1e-6, -(x1 * dx + y1 * dy) / seg_len_sq, 0.0)
    t = np.clip(t, 0.0, 1.0)
    px = x1 + t * dx
    py = y1 + t * dy
    dists = np.hypot(px, py)
    return float(np.min(dists))


def _format_step_instruction(step):
    man = step.get("maneuver", {})
    mtype = man.get("type", "turn")
    mod = man.get("modifier", "")
    road = step.get("name") or "road"
    dist = round(float(step.get("distance", 0)))
    dist_txt = f"{dist} m" if dist < 1000 else f"{dist/1000:.1f} km"

    if mtype == "depart":
        text = f"Head {mod or 'straight'} on {road}"
    elif mtype == "arrive":
        text = f"Arrive at {road}"
    elif mtype == "roundabout":
        ex = man.get("exit", 1)
        text = f"Take exit {ex} at roundabout onto {road}"
    elif mod:
        text = f"{mtype.capitalize()} {mod} onto {road}"
    else:
        text = f"Continue onto {road}"
    return {"instruction": text, "distance_text": dist_txt, "modifier": mod or mtype}


def _fetch_osrm_routes(waypoints_lonlat, alternatives="3"):
    coords_str = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in waypoints_lonlat)
    try:
        r = requests.get(
            f"{OSRM_BASE}/{coords_str}",
            params={
                "alternatives": alternatives,
                "overview": "full",
                "geometries": "geojson",
                "steps": "true",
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

    shift_m = max(250.0, min(2200.0, trip_m * 0.18))
    ux, uy = -dy_m / trip_m, dx_m / trip_m

    vias = []
    for sign in (1.0, -1.0):
        v_lat = mid_lat + (sign * uy * shift_m) / 111320.0
        v_lon = mid_lon + (sign * ux * shift_m) / (111320.0 * cos_lat)
        vias.append((v_lon, v_lat))
    return vias


def _google_maps_url(start_lat, start_lon, end_lat, end_lon, poly_latlon):
    base = f"https://www.google.com/maps/dir/?api=1&origin={start_lat:.6f},{start_lon:.6f}&destination={end_lat:.6f},{end_lon:.6f}&travelmode=driving"
    if len(poly_latlon) >= 6:
        mid = poly_latlon[len(poly_latlon) // 2]
        base += f"&waypoints={mid[0]:.6f},{mid[1]:.6f}"
    return base


def _route_fingerprint(poly_latlon, distance_m):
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
    extract turn-by-turn steps, and rank routes from Safest (fewest potholes) to Most Hazardous.
    """
    raw_routes = _fetch_osrm_routes([(start_lon, start_lat), (end_lon, end_lat)], alternatives="3")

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
        raise ValueError("Could not find a drivable road route between these points.")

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

        # Primary road name summary
        legs = rt.get("legs", [])
        steps_out = []
        road_names = []
        for leg in legs:
            for st in leg.get("steps", []):
                steps_out.append(_format_step_instruction(st))
                rname = (st.get("name") or "").strip()
                if rname and rname not in road_names:
                    road_names.append(rname)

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
            "via_road": " → ".join(road_names[:2]) if road_names else "City Road",
            "steps": steps_out[:25],
            "distance_km": round(dist_m / 1000.0, 2),
            "distance_m": round(dist_m),
            "duration_min": max(1, round(dur_s / 60.0)),
            "duration_s": round(dur_s),
            "coordinates": poly_latlon,
            "google_maps_url": _google_maps_url(start_lat, start_lon, end_lat, end_lon, poly_latlon),
        })

    evaluated.sort(key=lambda r: (r["pothole_count"], r["hazard_score"], r["duration_s"]))
    evaluated = evaluated[:3]

    if not evaluated:
        raise ValueError("No valid road routes returned for these coordinates.")

    best_count = evaluated[0]["pothole_count"]
    worst_count = max(r["pothole_count"] for r in evaluated)

    # Place each route's map callout bubble at distinct positions along the curve so pills don't stack
    label_fractions = [0.50, 0.34, 0.66]
    for idx, r in enumerate(evaluated):
        r["rank"] = idx + 1
        r["recommended"] = (idx == 0)
        pts = r["coordinates"]
        r["label_pos"] = pts[min(len(pts) - 1, int(len(pts) * label_fractions[idx % len(label_fractions)]))]
        if idx == 0:
            if r["pothole_count"] == 0:
                r["badge"] = "Pothole-Free Road"
            elif r["pothole_count"] < worst_count:
                r["badge"] = f"Safest · Avoids {worst_count - r['pothole_count']} pothole(s)"
            else:
                r["badge"] = "Best Route"
        else:
            extra = r["pothole_count"] - best_count
            r["badge"] = f"+{extra} more pothole(s)" if extra > 0 else "Alternate Road"

    return {
        "routes": evaluated,
        "total_db_potholes": len(gps_potholes),
        "safest_pothole_count": best_count,
    }
