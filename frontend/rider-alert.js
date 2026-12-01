/**
 * Shared Next-Rider Pothole Warning System
 * Alerts approaching riders on the same road with live distance countdown,
 * radar pulse animation, pothole evidence thumbnail, sound chime, and vibration.
 */
(function () {
  const DEFAULT_MIN_RADIUS_M = 65;
  const MAX_RADIUS_M = 220;
  const OWN_REPORT_GRACE_MS = 45000;
  const DISMISS_RESET_M = 260;

  let cachedReports = [];
  let myCreatedIds = new Map(); // id -> timestamp
  let dismissedIds = new Set();
  let lastAlertedId = null;
  let activeAlertReport = null;
  let currentPos = null; // { lat, lon, speedKmh }
  let onAlertChangeCb = null;
  let syncTimer = null;
  let hudEl = null;

  function geoDistanceM(lat1, lon1, lat2, lon2) {
    const R = 6371000;
    const p = Math.PI / 180;
    const dLat = (lat2 - lat1) * p;
    const dLon = (lon2 - lon1) * p;
    const a =
      Math.sin(dLat / 2) ** 2 +
      Math.cos(lat1 * p) * Math.cos(lat2 * p) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(Math.min(1, a)));
  }

  function playWarningChime() {
    try {
      if (navigator.vibrate) {
        navigator.vibrate([200, 90, 220]);
      }
    } catch (_) {}

    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const now = ctx.currentTime;

      const beep = (freq, start, dur) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, start);
        gain.gain.setValueAtTime(0.001, start);
        gain.gain.exponentialRampToValueAtTime(0.18, start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.001, start + dur);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(start);
        osc.stop(start + dur);
      };

      beep(880, now, 0.14);
      beep(660, now + 0.17, 0.18);
      setTimeout(() => ctx.close().catch(() => {}), 500);
    } catch (_) {}
  }

  function ensureHud() {
    if (hudEl) return hudEl;
    hudEl = document.createElement('div');
    hudEl.id = 'riderAlertBanner';
    hudEl.className = 'rider-alert-hud';
    hudEl.setAttribute('role', 'alert');
    hudEl.setAttribute('aria-live', 'assertive');
    document.body.appendChild(hudEl);
    return hudEl;
  }

  function timeAgo(iso) {
    if (!iso) return 'Recently';
    const sec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
    if (sec < 60) return `${sec}s ago`;
    if (sec < 3600) return `${Math.floor(sec / 60)}m ago`;
    if (sec < 86400) return `${Math.floor(sec / 3600)}h ago`;
    return `${Math.floor(sec / 86400)}d ago`;
  }

  function escHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
  }

  function renderHud(report, distM, radiusM, isPreview) {
    const el = ensureHud();
    if (!report) {
      el.className = 'rider-alert-hud';
      el.innerHTML = '';
      if (activeAlertReport !== null) {
        activeAlertReport = null;
        if (onAlertChangeCb) onAlertChangeCb(null);
      }
      return;
    }

    const dRounded = Math.max(1, Math.round(distM));
    const isCritical = dRounded <= 30;
    const pct = Math.max(10, Math.min(100, Math.round((1 - dRounded / Math.max(radiusM, 60)) * 100)));
    const confPct = Math.round(Number(report.confidence || 0.75) * 100);
    const reporter = escHtml(report.user_name || report.reported_by || 'Another rider');
    const imgSrc = report.image_name ? `${API_BASE || ''}/uploads/${encodeURIComponent(report.image_name)}` : '';

    el.className = `rider-alert-hud visible${isCritical ? ' critical' : ''}`;
    el.innerHTML = `
      <div class="hud-radar">
        <div class="hud-radar-ring"></div>
        <div class="hud-radar-ring r2"></div>
        <div class="hud-icon-core">⚠️</div>
      </div>
      <div class="hud-body">
        <div class="hud-kicker">
          <span>${isCritical ? 'CRITICAL HAZARD · SLOW DOWN' : 'ROAD HAZARD AHEAD'}</span>
          ${isPreview ? '<span style="background:rgba(0,0,0,.3);padding:1px 6px;border-radius:99px;">PREVIEW</span>' : ''}
        </div>
        <div class="hud-title">Pothole ${dRounded}m ahead</div>
        <div class="hud-meta">${confPct}% severity · By ${reporter} · ${timeAgo(report.created_at)}</div>
        <div class="hud-meter"><div class="hud-meter-fill" style="width:${pct}%"></div></div>
      </div>
      <div class="hud-right">
        ${imgSrc ? `<img class="hud-thumb" src="${imgSrc}" alt="Pothole ahead">` : ''}
        <button class="hud-dismiss" type="button">Dismiss</button>
      </div>
    `;

    el.querySelector('.hud-dismiss').onclick = () => {
      if (report.id != null) dismissedIds.add(String(report.id));
      renderHud(null, 0, radiusM, false);
    };

    const changed = !activeAlertReport || activeAlertReport.id !== report.id;
    activeAlertReport = report;
    if (changed) {
      if (report.id != null && lastAlertedId !== report.id) {
        lastAlertedId = report.id;
        playWarningChime();
      }
      if (onAlertChangeCb) onAlertChangeCb({ report, distanceM: dRounded });
    } else if (onAlertChangeCb) {
      onAlertChangeCb({ report, distanceM: dRounded });
    }
  }

  function evaluateProximity() {
    if (!currentPos || !cachedReports.length) return;
    const { lat, lon, speedKmh } = currentPos;
    const warnRadius = Math.max(DEFAULT_MIN_RADIUS_M, Math.min(MAX_RADIUS_M, (speedKmh || 0) * 3.0));
    const myUid = localStorage.getItem('pothole_user_id');
    const now = Date.now();

    // Expire old own-session suppressions
    for (const [id, ts] of myCreatedIds.entries()) {
      if (now - ts > OWN_REPORT_GRACE_MS) myCreatedIds.delete(id);
    }

    let closest = null;
    let closestDist = Infinity;

    for (const r of cachedReports) {
      if (r.latitude == null || r.longitude == null) continue;
      const rid = String(r.id);

      // Skip pothole just saved by this exact device seconds ago
      if (myCreatedIds.has(rid)) continue;

      // Also skip very recent potholes uploaded by the exact same logged-in user_id
      if (myUid && r.user_id != null && String(r.user_id) === String(myUid) && r.created_at) {
        const ageMs = now - new Date(r.created_at).getTime();
        if (ageMs < OWN_REPORT_GRACE_MS) continue;
      }

      const d = geoDistanceM(lat, lon, Number(r.latitude), Number(r.longitude));

      // Clear dismissal once rider has driven well past the pothole
      if (dismissedIds.has(rid) && d > DISMISS_RESET_M) {
        dismissedIds.delete(rid);
      }
      if (dismissedIds.has(rid)) continue;

      if (d <= warnRadius && d < closestDist) {
        closestDist = d;
        closest = r;
      }
    }

    if (closest) {
      renderHud(closest, closestDist, warnRadius, false);
    } else {
      if (activeAlertReport && !activeAlertReport._isPreview) {
        lastAlertedId = null;
        renderHud(null, 0, warnRadius, false);
      }
    }
  }

  async function fetchReports() {
    try {
      const base = typeof API_BASE !== 'undefined' ? API_BASE : '';
      const r = await fetch(`${base}/reports?limit=200`, {
        headers: { 'ngrok-skip-browser-warning': 'true' },
        cache: 'no-store'
      });
      if (!r.ok) return;
      const d = await r.json();
      if (Array.isArray(d.reports)) {
        cachedReports = d.reports;
        evaluateProximity();
      }
    } catch (_) {}
  }

  window.RiderAlert = {
    init(opts = {}) {
      onAlertChangeCb = opts.onAlertChange || null;
      if (!opts.skipPolling && !syncTimer) {
        fetchReports();
        syncTimer = setInterval(fetchReports, 6000);
      }
    },
    updatePosition(lat, lon, speedKmh = 0) {
      if (lat == null || lon == null) return;
      currentPos = { lat: Number(lat), lon: Number(lon), speedKmh: Number(speedKmh || 0) };
      evaluateProximity();
    },
    updateReports(reports) {
      if (Array.isArray(reports)) {
        cachedReports = reports;
        evaluateProximity();
      }
    },
    markOwnDetection(reportId) {
      if (reportId != null) {
        myCreatedIds.set(String(reportId), Date.now());
      }
    },
    previewWarning() {
      const target =
        cachedReports.find((r) => r.latitude != null && r.longitude != null) || {
          id: 'preview',
          confidence: 0.89,
          latitude: currentPos ? currentPos.lat : 18.5204,
          longitude: currentPos ? currentPos.lon : 73.8567,
          user_name: 'Ahead Rider',
          created_at: new Date(Date.now() - 90000).toISOString(),
          image_name: cachedReports[0]?.image_name || ''
        };
      const fake = Object.assign({}, target, { _isPreview: true });
      dismissedIds.delete(String(fake.id));
      lastAlertedId = null;
      renderHud(fake, 38, 120, true);
      setTimeout(() => {
        if (activeAlertReport && activeAlertReport._isPreview) {
          renderHud(null, 0, 120, false);
        }
      }, 6500);
    }
  };
})();
