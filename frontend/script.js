const $ = id => document.getElementById(id);
let userId = localStorage.getItem('pothole_user_id') || null;
let stream = null, lat = null, lon = null, speed = 0, accel = 0;
let running = false, frameTimer = null, watch = null, frameBusy = false, motionBound = false;
let lastSavedAt = 0, lastSavedLat = null, lastSavedLon = null, lastSavedConfidence = 0;
let latestDetections = [], heartbeatTimer = null;
let reportingActive = localStorage.getItem('pothole_reporting_active') === 'true';

const settings = {camera:false,location:false,motion:false,showMap:true,showName:true};
function headers(){ return {'ngrok-skip-browser-warning':'true', ...(userId ? {'X-User-Id':userId} : {})}; }
async function api(path,opt={}) { opt.headers={...(opt.headers||{}),...headers()}; const r=await fetch(API_BASE+path,opt); const d=await r.json().catch(()=>({})); if(!r.ok) throw Error(d.error||`Request failed (${r.status})`); return d; }
function setMsg(t,bad=false){ if(!$('nameMsg')) return; $('nameMsg').textContent=t; $('nameMsg').className='msg '+(bad?'bad':''); }
function result(t,bad=false){ $('result').textContent=t; $('result').className='result '+(bad?'bad':''); }

function syncReportingUI(){
  const btn = $('reportToggleBtn');
  const pill = $('reportingPill');
  const sw = $('reportingSwitch');
  const desc = $('reportDesc');
  const rec = localStorage.getItem('pothole_recipient_email') || 'pmc.roadcomplaints@gmail.com';
  const label = rec.includes('pmc') ? 'PMC Pune' : (rec.includes('pcmc') ? 'PCMC' : 'Municipality');

  if(btn){
    if(reportingActive){
      btn.textContent = `🏛️ Reporting: ON (${label})`;
      btn.classList.add('on');
    } else {
      btn.textContent = '🚨 Start Reporting';
      btn.classList.remove('on');
    }
  }
  if(pill) pill.style.display = reportingActive ? 'inline-block' : 'none';
  if(sw){
    sw.textContent = reportingActive ? 'ON' : 'OFF';
    sw.classList.toggle('on', reportingActive);
  }
  if(desc){
    desc.textContent = reportingActive ? `Auto-reporting ON · Sending to ${rec}` : `Email verified hazards to ${rec}`;
  }
}

async function toggleReporting(){
  if(!reportingActive){
    const sender = localStorage.getItem('pothole_sender_email');
    if(!sender){
      openReportingModal();
      return;
    }
    reportingActive = true;
    localStorage.setItem('pothole_reporting_active', 'true');
    syncReportingUI();
    result('🏛️ Municipal Reporting ACTIVE: Verified potholes will be emailed to authorities with photo & GPS.');
  } else {
    reportingActive = false;
    localStorage.setItem('pothole_reporting_active', 'false');
    syncReportingUI();
    result('Municipal Reporting paused. Potholes will be saved to map only.');
  }
}
if($('reportToggleBtn')) $('reportToggleBtn').onclick = toggleReporting;

function openReportingModal(){
  const s = localStorage.getItem('pothole_sender_email') || '';
  const r = localStorage.getItem('pothole_recipient_email') || 'pmc.roadcomplaints@gmail.com';
  $('cfgSenderEmail').value = s;
  $('cfgRecipientEmail').value = r;
  $('cfgVerifyStatus').style.display = 'none';
  $('reportingSetupModal').style.display = 'flex';
}
window.openReportingModal = openReportingModal;

function closeReportingModal(){
  $('reportingSetupModal').style.display = 'none';
}
window.closeReportingModal = closeReportingModal;

function onCfgAuthorityChange(){
  const v = $('cfgAuthoritySelect').value;
  if(v !== 'custom'){
    $('cfgRecipientEmail').value = v;
  } else {
    $('cfgRecipientEmail').value = '';
    $('cfgRecipientEmail').focus();
  }
}
window.onCfgAuthorityChange = onCfgAuthorityChange;

async function testEmailLogin(){
  const email = $('cfgSenderEmail').value.trim();
  const st = $('cfgVerifyStatus');
  if(!email || !email.includes('@')){
    st.className = 'status-pill-err';
    st.textContent = 'Please enter a valid Gmail address.';
    st.style.display = 'block';
    return;
  }
  st.className = 'status-pill-ok';
  st.textContent = '⏳ Testing Gmail SMTP login...';
  st.style.display = 'block';
  try {
    const res = await fetch(API_BASE + '/email/verify', {
      method: 'POST',
      headers: {...headers(), 'Content-Type': 'application/json'},
      body: JSON.stringify({sender_email: email})
    });
    const d = await res.json();
    if(d.success){
      st.className = 'status-pill-ok';
      st.textContent = '✅ SMTP Authentication Success! App password verified.';
    } else {
      st.className = 'status-pill-err';
      st.textContent = '⚠️ ' + (d.error || 'Login failed.');
    }
  } catch(e) {
    st.className = 'status-pill-err';
    st.textContent = 'Network error testing login: ' + e.message;
  }
}
window.testEmailLogin = testEmailLogin;

async function saveAndEnableReporting(){
  const email = $('cfgSenderEmail').value.trim();
  const recipient = $('cfgRecipientEmail').value.trim() || 'pmc.roadcomplaints@gmail.com';
  const st = $('cfgVerifyStatus');
  if(!email || !email.includes('@')){
    st.className = 'status-pill-err';
    st.textContent = 'Please enter your Gmail address to activate municipal reporting.';
    st.style.display = 'block';
    return;
  }
  localStorage.setItem('pothole_sender_email', email);
  localStorage.setItem('pothole_recipient_email', recipient);
  reportingActive = true;
  localStorage.setItem('pothole_reporting_active', 'true');

  fetch(API_BASE + '/email/config', {
    method: 'POST',
    headers: {...headers(), 'Content-Type': 'application/json'},
    body: JSON.stringify({sender_email: email, default_recipient: recipient, auto_report_enabled: true})
  }).catch(()=>{});

  closeReportingModal();
  syncReportingUI();
  result('🏛️ Municipal Reporting ACTIVE! Detected potholes will be emailed to ' + recipient);
}
window.saveAndEnableReporting = saveAndEnableReporting;

async function quickReport(reportId){
  const sender = localStorage.getItem('pothole_sender_email');
  if(!sender){
    openReportingModal();
    return;
  }
  const recipient = localStorage.getItem('pothole_recipient_email') || 'pmc.roadcomplaints@gmail.com';
  result('⏳ Sending official complaint email for report #' + reportId + '...');
  try {
    const res = await fetch(API_BASE + `/reports/${reportId}/report`, {
      method: 'POST',
      headers: {...headers(), 'Content-Type': 'application/json'},
      body: JSON.stringify({sender_email: sender, recipient_email: recipient})
    });
    const d = await res.json();
    if(!res.ok) throw Error(d.error || 'Failed to dispatch email');
    result('✅ Official complaint #' + reportId + ' dispatched to ' + recipient + '!', false);
    $('savedStatus').innerHTML = '✅ Emailed to PMC · <a href="dashboard.html" style="color:#ffcf45;font-weight:700;">View Map 🏛️</a>';
  } catch(e) {
    result('Email error: ' + e.message, true);
  }
}
window.quickReport = quickReport;

async function boot(){
  $('nameInput').value=localStorage.getItem('pothole_display_name')||'';
  syncReportingUI();
  if(window.RiderAlert) window.RiderAlert.init();
  try {
    if(navigator.permissions && navigator.permissions.query){
      const perm = await navigator.permissions.query({name:'geolocation'});
      if(perm.state === 'granted'){
        settings.location = true;
        syncSwitches();
        startLocation();
      }
    }
  } catch(_) {}
  try { const r=await fetch(API_BASE+'/health',{headers:{'ngrok-skip-browser-warning':'true'},cache:'no-store'}); if(!r.ok)throw Error(); const hd=await r.json().catch(()=>({})); $('server').textContent='● '+(hd.engine||'AI')+' online'; $('server').classList.add('ok'); }
  catch { $('server').textContent='● Backend offline'; }

  fetch(API_BASE+'/email/config', {headers:headers()}).then(r=>r.json()).then(cfg=>{
    if(cfg.sender_email && !localStorage.getItem('pothole_sender_email')){
      localStorage.setItem('pothole_sender_email', cfg.sender_email);
    }
    if(cfg.default_recipient){
      localStorage.setItem('pothole_recipient_email', cfg.default_recipient);
    }
    syncReportingUI();
  }).catch(()=>{});

  if(userId){ try { const d=await api('/me'); if(d.user)applyUser(d.user); else throw Error(); } catch { userId=null; localStorage.removeItem('pothole_user_id'); } }
  if(!userId && $('nameInput').value.trim().length>=2) await saveName(true);
  if(userId){ startHeartbeat(); setMsg('Welcome back, '+(localStorage.getItem('pothole_display_name')||'rider')+'. Your profile is ready.'); }
}

function startHeartbeat(){ if(heartbeatTimer) return; api('/ping',{method:'POST'}).catch(()=>{}); heartbeatTimer=setInterval(()=>{if(userId)api('/ping',{method:'POST'}).catch(()=>{});},20000); }
function applyUser(u){
  userId=String(u.id); localStorage.setItem('pothole_user_id',userId); localStorage.setItem('pothole_display_name',u.name); $('nameInput').value=u.name;
  settings.showMap=!!u.show_on_map; settings.showName=!!u.show_name; syncSwitches(); setMsg('Profile ready · '+u.name);
}
async function saveName(silent=false){
  const name=$('nameInput').value.trim(); if(!name){userId=null;localStorage.removeItem('pothole_user_id');localStorage.removeItem('pothole_display_name');setMsg('Username cleared. Reports will be saved as Anonymous rider when GPS is active.');return;} if(name.length<2){setMsg('Use at least 2 characters, or leave it blank.',true);return;}
  try { const d=await fetch(API_BASE+'/user',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})}); const j=await d.json(); if(!d.ok)throw Error(j.error||'Could not save name'); applyUser(j.user); if(!silent) setMsg('Display name saved. You can start scanning.'); startHeartbeat(); }
  catch(e){setMsg('Could not save name: '+e.message,true);}
}
$('nameBtn').onclick=()=>saveName(false);
$('nameInput').addEventListener('keydown',e=>{if(e.key==='Enter')saveName(false)});

function syncSwitches(){document.querySelectorAll('.switch').forEach(b=>{if(b.dataset.key==='municipalReporting')return;const on=!!settings[b.dataset.key];b.textContent=on?'ON':'OFF';b.classList.toggle('on',on)})}
document.querySelectorAll('.switch').forEach(b=>b.onclick=()=>setSetting(b.dataset.key));

async function setSetting(k){
 if(k==='camera'){settings.camera=!settings.camera;if(settings.camera)await startCamera();else stopCamera();}
 else if(k==='location'){settings.location=!settings.location;if(settings.location)startLocation();else stopLocation();}
 else if(k==='motion'){settings.motion=!settings.motion;if(settings.motion)await startMotion();}
 else if(k==='showMap'||k==='showName'){settings[k]=!settings[k];if(userId)await api('/privacy',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({show_on_map:settings.showMap,show_name:settings.showName})}).catch(()=>{});}
 else if(k==='municipalReporting'){toggleReporting();}
 syncSwitches();
}

async function startCamera(){
 try{
   try {
     stream=await navigator.mediaDevices.getUserMedia({
       video:{facingMode:{ideal:'environment'},width:{ideal:960},height:{ideal:540},frameRate:{ideal:60,min:30}},
       audio:false
     });
   } catch(_) {
     stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'}},audio:false});
   }
   $('camera').srcObject=stream;await $('camera').play();
   $('cameraLabel').textContent='Camera is live';
   $('cameraHint').textContent='High-speed AI scanner ready';
 }
 catch(e){settings.camera=false;result('Camera permission was not granted.',true);syncSwitches();}
}
function stopCamera(){if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;$('camera').srcObject=null;$('cameraLabel').textContent='Camera off';$('cameraHint').textContent='Turn camera on to scan';clearOverlay();if(running){running=false;if(frameTimer){clearTimeout(frameTimer);frameTimer=null;}$('monitor').textContent='Start monitoring';}}
function acceptPosition(p){
  lat=p.coords.latitude;lon=p.coords.longitude;
  localStorage.setItem('pothole_lat',lat);localStorage.setItem('pothole_lon',lon);
  speed=p.coords.speed&&p.coords.speed>0?p.coords.speed*3.6:0;
  $('gps').textContent='ACTIVE';
  $('coords').textContent=lat.toFixed(5)+', '+lon.toFixed(5);
  $('speedPill').textContent=speed?Math.round(speed)+' km/h · FAST AI':'GPS active';
  if(window.RiderAlert) window.RiderAlert.updatePosition(lat, lon, speed);
  if(userId)api('/location',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({latitude:lat,longitude:lon})}).then(()=>{setMsg('Location active · your blue rider dot can appear on the map.');}).catch(()=>{});
}
function locationError(err){settings.location=false;if(watch!==null)navigator.geolocation.clearWatch(watch);watch=null;syncSwitches();$('gps').textContent=err&&err.code===1?'DENIED':'UNAVAILABLE';const secure=window.isSecureContext;let msg;if(!secure)msg='GPS requires HTTPS. Open the published Netlify https:// website, not a local file or http link.';else if(err&&err.code===1)msg='GPS permission is blocked. In your phone browser site settings, allow Location for this website, then reload and turn Location ON again.';else if(err&&err.code===2)msg='Phone could not determine location. Turn on device Location/GPS and try outdoors.';else msg='GPS timed out. Turn on phone Location/GPS and try again.';setMsg(msg,true);}
function startLocation(){if(!navigator.geolocation){locationError({code:2});return;}if(!window.isSecureContext){locationError({code:1});return;}if(watch!==null)navigator.geolocation.clearWatch(watch);watch=navigator.geolocation.watchPosition(acceptPosition,locationError,{enableHighAccuracy:true,maximumAge:0,timeout:25000});$('gps').textContent='WAITING…';setMsg('Waiting for your phone GPS. Keep this page open and allow Location if prompted.');}
function stopLocation(){if(watch!==null&&navigator.geolocation)navigator.geolocation.clearWatch(watch);watch=null;lat=null;lon=null;$('gps').textContent='OFF';$('coords').textContent='—';$('speedPill').textContent='GPS —';}
async function startMotion(){if(typeof DeviceMotionEvent==='undefined'){settings.motion=false;syncSwitches();return;}try{if(typeof DeviceMotionEvent.requestPermission==='function'&&await DeviceMotionEvent.requestPermission()!=='granted')throw Error();if(!motionBound){window.addEventListener('devicemotion',e=>{if(!settings.motion)return;const a=e.accelerationIncludingGravity;if(!a)return;accel=Math.sqrt((a.x||0)**2+(a.y||0)**2+(a.z||0)**2);$('motion').textContent='ACTIVE';$('accel').textContent=accel.toFixed(1)+' m/s²';if(running&&!frameBusy&&Math.abs(accel-9.81)>4.5){if(frameTimer){clearTimeout(frameTimer);frameTimer=null;}previewFrame();}},{passive:true});motionBound=true;} $('motion').textContent='ACTIVE';}catch{settings.motion=false;$('motion').textContent='DENIED';syncSwitches();}}

function captureBlob(maxDim=640, quality=0.70){
  const v=$('camera');
  const vw=v.videoWidth||1280, vh=v.videoHeight||720;
  let targetW=vw, targetH=vh;
  if(Math.max(vw, vh) > maxDim){
    if(vw >= vh){
      targetW = maxDim;
      targetH = Math.round((vh / vw) * maxDim);
    } else {
      targetH = maxDim;
      targetW = Math.round((vw / vh) * maxDim);
    }
  }
  const c=document.createElement('canvas');
  c.width=targetW; c.height=targetH;
  c.getContext('2d').drawImage(v,0,0,targetW,targetH);
  return new Promise(res=>c.toBlob(b=>res(new File([b],'road-frame.jpg',{type:'image/jpeg'})),'image/jpeg',quality));
}

function downscaleImageFile(file, maxDim = 1024, quality = 0.78) {
  return new Promise((resolve) => {
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => {
      URL.revokeObjectURL(url);
      const w = img.naturalWidth || img.width;
      const h = img.naturalHeight || img.height;
      let tw = w, th = h;
      if (Math.max(w, h) > maxDim) {
        if (w >= h) {
          tw = maxDim;
          th = Math.round((h / w) * maxDim);
        } else {
          th = maxDim;
          tw = Math.round((w / h) * maxDim);
        }
      }
      const canvas = document.createElement('canvas');
      canvas.width = tw;
      canvas.height = th;
      const ctx = canvas.getContext('2d');
      ctx.drawImage(img, 0, 0, tw, th);
      canvas.toBlob((blob) => {
        resolve(new File([blob], 'upload.jpg', { type: 'image/jpeg' }));
      }, 'image/jpeg', quality);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(file);
    };
    img.src = url;
  });
}

$('file').onchange=async e=>{const f=e.target.files[0];if(f)await analyzeUpload(f);e.target.value='';};

function resolveSaveCoords(){
  let useLat=lat,useLon=lon;
  if(useLat==null||useLon==null){
    const sLat=localStorage.getItem('pothole_lat'),sLon=localStorage.getItem('pothole_lon');
    if(sLat&&sLon){useLat=parseFloat(sLat);useLon=parseFloat(sLon);}
  }
  if(useLat==null||useLon==null){useLat=18.5204;useLon=73.8567;}
  return {useLat,useLon};
}

function appendReportingFields(fd){
  fd.append('display_name',(localStorage.getItem('pothole_display_name')||$('nameInput').value||'Anonymous rider').trim()||'Anonymous rider');
  if(reportingActive){
    fd.append('auto_report', '1');
    const sMail = localStorage.getItem('pothole_sender_email');
    const rMail = localStorage.getItem('pothole_recipient_email') || 'pmc.roadcomplaints@gmail.com';
    if(sMail) fd.append('sender_email', sMail);
    if(rMail) fd.append('recipient_email', rMail);
  }
}

function handleSavedUI(d, conf){
  if(window.RiderAlert && d.report_id) window.RiderAlert.markOwnDetection(d.report_id);
  const pct = Math.round(conf * 100);
  if(d.complaint_sent){
    $('savedStatus').innerHTML='✅ Saved & Emailed · <a href="dashboard.html" style="color:#ffcf45;text-decoration:underline;font-weight:700;">View Map 🏛️</a>';
    result('🚨 Pothole ('+pct+'%) saved & Official Complaint emailed to Municipal Corporation! (Report #'+d.report_id+')',false);
  } else {
    $('savedStatus').innerHTML='Evidence saved · <button onclick="quickReport('+d.report_id+')" style="background:#dc2626;color:#fff;border:none;border-radius:6px;padding:3px 8px;font-size:11px;font-weight:700;cursor:pointer;margin-left:4px;">Report to Municipality ✉️</button>';
    result('✅ Pothole ('+pct+'%) captured & saved to database & map! (Report #'+d.report_id+')',false);
  }
}

async function analyzeUpload(file){
  $('confidence').textContent='…';
  result('⚡ AI analyzing image…');
  try{
    const scaled = await downscaleImageFile(file, 1024, 0.78);
    const {useLat, useLon} = resolveSaveCoords();
    const fd=new FormData();
    fd.append('image', scaled);
    fd.append('save', '1');
    fd.append('evidence', '1');
    fd.append('source', 'upload');
    fd.append('latitude', useLat);
    fd.append('longitude', useLon);
    fd.append('accel_magnitude', accel);
    appendReportingFields(fd);

    const d=await api('/detect', {method:'POST', body:fd});
    if(d.pothole_detected && d.confidence>=.38){
      drawBoxes(d.detections||[]);
      $('confidence').textContent=Math.round(d.confidence*100)+'%';
      handleSavedUI(d, d.confidence);
    }else{
      clearOverlay();
      const reason = d.error || 'AI Filter: No genuine road pothole found. Not added to database or map.';
      result(reason, true);
      $('confidence').textContent='—';
      $('savedStatus').textContent='Not saved';
    }
  }catch(e){result('Upload failed: '+e.message, true);}
}

function shouldSaveReady(){
  if(!lastSavedAt) return true;
  const time = Date.now() - lastSavedAt;
  const distance = (lat!=null && lastSavedLat!=null) ? geoDistance(lat,lon,lastSavedLat,lastSavedLon) : 0;
  return time >= 4000 || distance >= 12;
}
function geoDistance(a,b,c,d){const R=6371000,p=Math.PI/180,x=(c-a)*p,y=(d-b)*p;const q=Math.sin(x/2)**2+Math.cos(a*p)*Math.cos(c*p)*Math.sin(y/2)**2;return 2*R*Math.asin(Math.sqrt(q));}

async function previewFrame(){
  if(frameBusy||!stream||$('camera').readyState<2||!running)return;
  frameBusy=true;
  const t0 = performance.now();
  try{
    const blob=await captureBlob(640, 0.72);
    const wantSave = shouldSaveReady();
    const {useLat, useLon} = resolveSaveCoords();

    const fd=new FormData();
    fd.append('image',blob);
    fd.append('fast','1');
    fd.append('speed_kmh',String(Math.round(speed||0)));
    fd.append('accel_magnitude',String(accel||0));
    if(lat!=null || wantSave){fd.append('latitude',useLat);fd.append('longitude',useLon);}
    fd.append('save', wantSave ? '1' : '0');
    fd.append('evidence', wantSave ? '1' : '0');
    if(wantSave) appendReportingFields(fd);

    const d=await api('/detect',{method:'POST',body:fd});
    if(!running) return;
    const ms = Math.round(performance.now() - t0);
    if($('cameraHint')) $('cameraHint').textContent = `${speed ? Math.round(speed)+' km/h · ' : ''}High-speed scan (${ms}ms)`;

    latestDetections=d.detections||[];
    drawBoxes(latestDetections);
    const minLiveConf = (speed >= 18) ? 0.35 : 0.38;
    if(d.pothole_detected && d.confidence >= minLiveConf){
      $('confidence').textContent=Math.round(d.confidence*100)+'%';
      $('hazardBanner').hidden=false;
      if(d.saved){
        lastSavedAt=Date.now();lastSavedLat=useLat;lastSavedLon=useLon;lastSavedConfidence=d.confidence;
        handleSavedUI(d, d.confidence);
      } else {
        result('⚠️ Pothole detected · '+Math.round(d.confidence*100)+'% confidence');
      }
    }else{
      $('confidence').textContent='—';
      $('hazardBanner').hidden=true;
      if(d.filtered_by_ai && d.error && !d.error.includes('No pothole pattern') && !d.error.includes('criteria')){
        result(d.error, false);
      } else {
        result('Scanning road at live speed…');
      }
    }
  }catch(e){
    if(running) result('AI scan temporarily unavailable · '+e.message,true);
  }finally{
    frameBusy=false;
    if(running){
      if(frameTimer) clearTimeout(frameTimer);
      frameTimer=setTimeout(previewFrame, 10);
    }
  }
}

function drawBoxes(ds){const c=$('overlay'),v=$('camera');const rect=v.getBoundingClientRect();const w=Math.max(1,rect.width),h=Math.max(1,rect.height);if(c.width!==Math.round(w*devicePixelRatio)||c.height!==Math.round(h*devicePixelRatio)){c.width=Math.round(w*devicePixelRatio);c.height=Math.round(h*devicePixelRatio);}c.style.width=w+'px';c.style.height=h+'px';const ctx=c.getContext('2d');ctx.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);ctx.clearRect(0,0,w,h);c.dataset.boxes=JSON.stringify(ds);ds.forEach(d=>{const x=d.x1*w,y=d.y1*h,bw=(d.x2-d.x1)*w,bh=(d.y2-d.y1)*h;ctx.strokeStyle='#ffcf45';ctx.lineWidth=3;ctx.strokeRect(x,y,bw,bh);const label=Math.round(d.confidence*100)+'% POTHOLE';ctx.font='700 12px system-ui';const tw=ctx.measureText(label).width;ctx.fillStyle='#ffcf45';ctx.fillRect(x,Math.max(0,y-23),tw+14,22);ctx.fillStyle='#20251f';ctx.fillText(label,x+7,Math.max(15,y-8));});}
function clearOverlay(){const c=$('overlay');if(!c)return;c.getContext('2d').clearRect(0,0,c.width,c.height);c.dataset.boxes='[]';}

$('cameraBtn').onclick=async()=>{settings.camera=!settings.camera;if(settings.camera)await startCamera();else stopCamera();syncSwitches();};
$('monitor').onclick=()=>{if(running){running=false;if(frameTimer){clearTimeout(frameTimer);frameTimer=null;}$('monitor').textContent='Start monitoring';return;}if(!stream){result('Turn the camera on first.',true);return;}if(!settings.location&&$('gps').textContent!=='DENIED'){settings.location=true;syncSwitches();startLocation();}running=true;$('monitor').textContent='Stop monitoring';previewFrame();};
$('fullscreen').onclick=async()=>{const box=$('cameraBox');try{if(!document.fullscreenElement)await box.requestFullscreen?.();else await document.exitFullscreen?.();}catch{result('Fullscreen is not supported by this browser.',true);}};
if('serviceWorker'in navigator)navigator.serviceWorker.register('sw.js').catch(()=>{});
boot();
