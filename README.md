# PotholeAI — final integrated PWA

This version opens directly on the scanner page. The display-name field is on the main page; there is no login, email, or password.

## Put your YOLO model in place

Copy your existing model to `models/best.pt`. The large model is intentionally not included in this ZIP.

## Run the backend (Windows PowerShell)

```powershell
cd "C:\Users\DELL\Desktop\PotholeAI_Final\backend"
python app.py
```

In a second terminal:

```powershell
ngrok http 5000
```

If ngrok gives a different URL, edit `frontend/config.js` and redeploy the `frontend` folder to Netlify. It must contain a plain URL, for example:

```js
const API_BASE = "https://YOUR-NGROK-URL.ngrok-free.dev";
```

## Features and behavior

- PWA install support and mobile-first scanner UI.
- Camera can be full-screen. The detector checks at most one frame per second; it skips a tick if the previous inference is still running.
- The live preview frame is sent for inference only, then deleted by the backend. Only selected evidence at confidence >= 58% is saved, with boxes drawn onto that exact frame. Saved evidence has a visible footer with rider/display name (or Anonymous rider), GPS coordinates, and capture time; the coordinates and reported-by name are also stored in the database.
- Nearby reports within 25 metres over the last 30 minutes are merged. A stronger image may replace older evidence; duplicate files are discarded.
- Unreferenced files in `backend/uploads` are cleaned when the backend starts.
- Enter a display name in the profile card on the main scanner page and press Save name; there is no separate username/front page, login, email, or password.
- Turn Location ON in the scanner and allow browser GPS. The map page also has “Center on me”, which requests GPS and sends your coordinates to the backend. The blue rider dot cannot appear until the browser provides coordinates.
- Pothole evidence is saved only with GPS coordinates so saved reports can be pinned on the map. Username is optional; without one, the report is attributed to Anonymous rider. Detection preview still works without GPS, but it cannot save a mapped evidence report until GPS works.
- Map uses Leaflet + OpenStreetMap and needs no Google Maps API key.
- Blue rider dots require the rider to save a display name, turn on location, and allow geolocation. Active rider count can include a rider whose location is off, but no marker can be drawn without coordinates.

## If the old UI still appears

The service-worker cache version was bumped and app files use network-first loading. After deploying the frontend, hard refresh the site. If an old page persists on Android Chrome, open Site settings → Storage → Clear data, then reopen the Netlify HTTPS address. If installed as a PWA, close it completely and reopen it. Google Search does not store your live website version; this is usually browser/PWA service-worker cache or the wrong Netlify deploy folder.

## Important

Camera/GPS permission prompts must be allowed in the mobile browser. The frontend must be served over HTTPS (Netlify is fine). If GPS says denied, open the Netlify site in Chrome, tap the site-controls icon beside the address → Permissions/Site settings → Location → Allow, enable phone-wide Location, then reload and tap Location ON again. Do not open the HTML as a local file. Keep Flask and ngrok running while using the website. Stop ngrok when you are finished because it exposes your local backend to the internet.
