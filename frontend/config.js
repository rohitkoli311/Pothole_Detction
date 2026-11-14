// Automatically use same-origin relative URLs on mobile (tunnel) and direct Flask server (:5000)
// When served via python http.server on port 8000, targets local Flask backend (:5000)
const API_BASE = (window.location.port === '8000')
  ? "http://127.0.0.1:5000"
  : "";


