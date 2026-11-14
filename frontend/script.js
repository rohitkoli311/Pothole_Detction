const $ = id => document.getElementById(id);
let userId = localStorage.getItem('pothole_user_id') || null;
let stream = null, lat = null, lon = null, speed = 0, accel = 0;
let running = false, frameTimer = null, watch = null, frameBusy = false, motionBound = false;
let lastSavedAt = 0, lastSavedLat = null, lastSavedLon = null, lastSavedConfidence = 0;
let latestDetections = [], heartbeatTimer = null;
const settings = {camera:false,location:false,motion:false,showMap:true,showName:true};
function headers(){ return {'ngrok-skip-browser-warning':'true', ...(userId ? {'X-User-Id':userId} : {})}; }
async function api(path,opt={}) { opt.headers={...(opt.headers||{}),...headers()}; const r=await fetch(API_BASE+path,opt); const d=await r.json().catch(()=>({})); if(!r.ok) throw Error(d.error||`Request failed (${r.status})`); return d; }
function setMsg(t,bad=false){ if(!$('nameMsg')) return; $('nameMsg').textContent=t; $('nameMsg').className='msg '+(bad?'bad':''); }
function result(t,bad=false){ $('result').textContent=t; $('result').className='result '+(bad?'bad':''); }
async function boot(){
  $('nameInput').value=localStorage.getItem('pothole_display_name')||'';
  try { const r=await fetch(API_BASE+'/health',{headers:{'ngrok-skip-browser-warning':'true'},cache:'no-store'}); if(!r.ok)throw Error(); $('server').textContent='● AI online'; $('server').classList.add('ok'); }
  catch { $('server').textContent='● Backend offline'; }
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
function syncSwitches(){document.querySelectorAll('.switch').forEach(b=>{const on=!!settings[b.dataset.key];b.textContent=on?'ON':'OFF';b.classList.toggle('on',on)})}
document.querySelectorAll('.switch').forEach(b=>b.onclick=()=>setSetting(b.dataset.key));
async function setSetting(k){
 if(k==='camera'){settings.camera=!settings.camera;if(settings.camera)await startCamera();else stopCamera();}
 else if(k==='location'){settings.location=!settings.location;if(settings.location)startLocation();else stopLocation();}
 else if(k==='motion'){settings.motion=!settings.motion;if(settings.motion)await startMotion();}
 else if(k==='showMap'||k==='showName'){settings[k]=!settings[k];if(userId)await api('/privacy',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({show_on_map:settings.showMap,show_name:settings.showName})}).catch(()=>{});}
 syncSwitches();
}
async function startCamera(){
 try{stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'},width:{ideal:1280},height:{ideal:720}},audio:false});$('camera').srcObject=stream;await $('camera').play();$('cameraLabel').textContent='Camera is live';$('cameraHint').textContent='AI checks one frame per second';}
 catch(e){settings.camera=false;result('Camera permission was not granted.',true);syncSwitches();}
}
function stopCamera(){if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;$('camera').srcObject=null;$('cameraLabel').textContent='Camera off';$('cameraHint').textContent='Turn camera on to scan';clearOverlay();if(running){running=false;clearInterval(frameTimer);$('monitor').textContent='Start monitoring';}}
function acceptPosition(p){lat=p.coords.latitude;lon=p.coords.longitude;localStorage.setItem('pothole_lat',lat);localStorage.setItem('pothole_lon',lon);speed=p.coords.speed&&p.coords.speed>0?p.coords.speed*3.6:0;$('gps').textContent='ACTIVE';$('coords').textContent=lat.toFixed(5)+', '+lon.toFixed(5);$('speedPill').textContent=speed?Math.round(speed)+' km/h':'GPS active';if(userId)api('/location',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({latitude:lat,longitude:lon})}).then(()=>{setMsg('Location active · your blue rider dot can appear on the map.');}).catch(()=>{});}
function locationError(err){settings.location=false;if(watch!==null)navigator.geolocation.clearWatch(watch);watch=null;syncSwitches();$('gps').textContent=err&&err.code===1?'DENIED':'UNAVAILABLE';const secure=window.isSecureContext;let msg;if(!secure)msg='GPS requires HTTPS. Open the published Netlify https:// website, not a local file or http link.';else if(err&&err.code===1)msg='GPS permission is blocked. In your phone browser site settings, allow Location for this website, then reload and turn Location ON again.';else if(err&&err.code===2)msg='Phone could not determine location. Turn on device Location/GPS and try outdoors.';else msg='GPS timed out. Turn on phone Location/GPS and try again.';setMsg(msg,true);}
function startLocation(){if(!navigator.geolocation){locationError({code:2});return;}if(!window.isSecureContext){locationError({code:1});return;}if(watch!==null)navigator.geolocation.clearWatch(watch);watch=navigator.geolocation.watchPosition(acceptPosition,locationError,{enableHighAccuracy:true,maximumAge:0,timeout:25000});$('gps').textContent='WAITING…';setMsg('Waiting for your phone GPS. Keep this page open and allow Location if prompted.');}
function stopLocation(){if(watch!==null&&navigator.geolocation)navigator.geolocation.clearWatch(watch);watch=null;lat=null;lon=null;$('gps').textContent='OFF';$('coords').textContent='—';$('speedPill').textContent='GPS —';}
async function startMotion(){if(typeof DeviceMotionEvent==='undefined'){settings.motion=false;syncSwitches();return;}try{if(typeof DeviceMotionEvent.requestPermission==='function'&&await DeviceMotionEvent.requestPermission()!=='granted')throw Error();if(!motionBound){window.addEventListener('devicemotion',e=>{if(!settings.motion)return;const a=e.accelerationIncludingGravity;if(!a)return;accel=Math.sqrt((a.x||0)**2+(a.y||0)**2+(a.z||0)**2);$('motion').textContent='ACTIVE';$('accel').textContent=accel.toFixed(1)+' m/s²';},{passive:true});motionBound=true;} $('motion').textContent='ACTIVE';}catch{settings.motion=false;$('motion').textContent='DENIED';syncSwitches();}}
function captureBlob(){const v=$('camera'),c=document.createElement('canvas');c.width=v.videoWidth||1280;c.height=v.videoHeight||720;c.getContext('2d').drawImage(v,0,0,c.width,c.height);return new Promise(res=>c.toBlob(b=>res(new File([b],'road-frame.jpg',{type:'image/jpeg'})),'image/jpeg',.82));}
async function annotateImage(blob,ds){const bmp=await createImageBitmap(blob);const c=document.createElement('canvas');c.width=bmp.width;c.height=bmp.height;const ctx=c.getContext('2d');ctx.drawImage(bmp,0,0);ctx.strokeStyle='#ffcf45';ctx.fillStyle='#ffcf45';ctx.lineWidth=Math.max(4,bmp.width/300);ctx.font='700 '+Math.max(18,bmp.width/65)+'px system-ui';ds.forEach(d=>{const x=d.x1*bmp.width,y=d.y1*bmp.height,w=(d.x2-d.x1)*bmp.width,h=(d.y2-d.y1)*bmp.height;ctx.strokeRect(x,y,w,h);const label='Pothole '+Math.round(d.confidence*100)+'%';const yy=Math.max(28,y-8);const tw=ctx.measureText(label).width;ctx.fillRect(x,Math.max(0,yy-24),tw+14,28);ctx.fillStyle='#20251f';ctx.fillText(label,x+7,yy-4);ctx.fillStyle='#ffcf45';});const rider=(localStorage.getItem('pothole_display_name')||$('nameInput').value||'Anonymous rider').trim()||'Anonymous rider';const gpsText=lat!=null&&lon!=null?`GPS ${lat.toFixed(6)}, ${lon.toFixed(6)}`:'GPS unavailable';const footerH=Math.max(56,bmp.height*.075);ctx.fillStyle='rgba(12,18,24,.88)';ctx.fillRect(0,bmp.height-footerH,bmp.width,footerH);ctx.fillStyle='#fff';ctx.font='600 '+Math.max(15,bmp.width/75)+'px system-ui';ctx.fillText(rider.slice(0,42),12,bmp.height-footerH/2-2);ctx.fillStyle='#ffcf45';ctx.font='500 '+Math.max(12,bmp.width/95)+'px system-ui';ctx.fillText(gpsText+' · '+new Date().toLocaleString(),12,bmp.height-10);return new Promise(res=>c.toBlob(b=>res(new File([b],'pothole-evidence.jpg',{type:'image/jpeg'})),'image/jpeg',.9));}
$('file').onchange=async e=>{const f=e.target.files[0];if(f)await analyzeUpload(f);e.target.value='';};
async function analyzeUpload(file){
  $('confidence').textContent='…';
  result('AI verifying image…');
  try{
    const fd=new FormData();
    fd.append('image',file);
    if(lat!=null){fd.append('latitude',lat);fd.append('longitude',lon);}
    fd.append('save','0');
    const d=await api('/detect',{method:'POST',body:fd});
    if(d.pothole_detected&&d.confidence>=.45){
      const annotated=await annotateImage(file,d.detections||[]);
      await saveEvidence(annotated,d.confidence,d.detections||[],true);
      drawBoxes(d.detections||[]);
      $('confidence').textContent=Math.round(d.confidence*100)+'%';
      result('✅ Verified pothole analyzed and saved to database & map!');
    }else{
      clearOverlay();
      const reason = d.error || 'AI Filter: No genuine road pothole found. Not added to database or map.';
      result(reason, true);
      $('confidence').textContent='—';
    }
  }catch(e){result(e.message,true);}
}
function shouldSave(conf){if(conf<.50)return false;if(!lastSavedAt)return true;const time=Date.now()-lastSavedAt;const distance=lat!=null&&lastSavedLat!=null?geoDistance(lat,lon,lastSavedLat,lastSavedLon):0;return time>=10000||distance>=15;}
function geoDistance(a,b,c,d){const R=6371000,p=Math.PI/180,x=(c-a)*p,y=(d-b)*p;const q=Math.sin(x/2)**2+Math.cos(a*p)*Math.cos(c*p)*Math.sin(y/2)**2;return 2*R*Math.asin(Math.sqrt(q));}
async function previewFrame(){
  if(frameBusy||!stream||$('camera').readyState<2)return;
  frameBusy=true;
  try{
    const blob=await captureBlob();
    const fd=new FormData();
    fd.append('image',blob);
    if(lat!=null){fd.append('latitude',lat);fd.append('longitude',lon);}
    fd.append('accel_magnitude',accel);
    fd.append('save','0');
    const d=await api('/detect',{method:'POST',body:fd});
    latestDetections=d.detections||[];
    drawBoxes(latestDetections);
    if(d.pothole_detected&&d.confidence>=.50){
      $('confidence').textContent=Math.round(d.confidence*100)+'%';
      $('hazardBanner').hidden=false;
      result('Pothole detected · '+Math.round(d.confidence*100)+'% confidence');
      if(shouldSave(d.confidence)){
        const evidence=await annotateImage(blob,latestDetections);
        await saveEvidence(evidence,d.confidence,latestDetections,false);
      }
    }else{
      $('confidence').textContent='—';
      $('hazardBanner').hidden=true;
      if(d.filtered_by_ai && d.error && !d.error.includes('No pothole pattern')){
        result(d.error, false);
      } else {
        result('Scanning road…');
      }
    }
  }catch(e){result('AI scan unavailable · '+e.message,true);}
  finally{frameBusy=false;}
}
async function saveEvidence(file,confidence,ds,isUpload=false){
  let useLat=lat,useLon=lon;
  if(useLat==null||useLon==null){
    const sLat=localStorage.getItem('pothole_lat'),sLon=localStorage.getItem('pothole_lon');
    if(sLat&&sLon){useLat=parseFloat(sLat);useLon=parseFloat(sLon);}
  }
  const fd=new FormData();
  fd.append('image',file);
  fd.append('save','1');
  fd.append('evidence','1');
  if(isUpload)fd.append('source','upload');
  fd.append('confidence',String(confidence));
  fd.append('detections',JSON.stringify(ds));
  if(useLat!=null)fd.append('latitude',useLat);
  if(useLon!=null)fd.append('longitude',useLon);
  fd.append('display_name',(localStorage.getItem('pothole_display_name')||$('nameInput').value||'Anonymous rider').trim()||'Anonymous rider');
  fd.append('accel_magnitude',accel);
  const d=await api('/detect',{method:'POST',body:fd});
  lastSavedAt=Date.now();lastSavedLat=useLat;lastSavedLon=useLon;lastSavedConfidence=confidence;
  if(d.pothole_detected && d.saved){
    $('savedStatus').innerHTML='Evidence saved · <a href="dashboard.html" style="color:#ffcf45;text-decoration:underline;font-weight:700;">Report to Municipality 🏛️</a>';
    result('✅ Pothole saved to database & map! (Report #'+d.report_id+')',false);
  }else if(!d.pothole_detected){
    $('savedStatus').textContent='Filtered out by AI';
    result(d.error||'Not a genuine pothole. Not added to database or map.',true);
  }else{
    $('savedStatus').textContent='Evidence updated on map';
  }
}

function drawBoxes(ds){const c=$('overlay'),v=$('camera');const rect=v.getBoundingClientRect();const w=Math.max(1,rect.width),h=Math.max(1,rect.height);if(c.width!==Math.round(w*devicePixelRatio)||c.height!==Math.round(h*devicePixelRatio)){c.width=Math.round(w*devicePixelRatio);c.height=Math.round(h*devicePixelRatio);}c.style.width=w+'px';c.style.height=h+'px';const ctx=c.getContext('2d');ctx.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);ctx.clearRect(0,0,w,h);c.dataset.boxes=JSON.stringify(ds);ds.forEach(d=>{const x=d.x1*w,y=d.y1*h,bw=(d.x2-d.x1)*w,bh=(d.y2-d.y1)*h;ctx.strokeStyle='#ffcf45';ctx.lineWidth=3;ctx.strokeRect(x,y,bw,bh);const label=Math.round(d.confidence*100)+'% POTHOLE';ctx.font='700 12px system-ui';const tw=ctx.measureText(label).width;ctx.fillStyle='#ffcf45';ctx.fillRect(x,Math.max(0,y-23),tw+14,22);ctx.fillStyle='#20251f';ctx.fillText(label,x+7,Math.max(15,y-8));});}
function clearOverlay(){const c=$('overlay');if(!c)return;c.getContext('2d').clearRect(0,0,c.width,c.height);c.dataset.boxes='[]';}
$('cameraBtn').onclick=async()=>{settings.camera=!settings.camera;if(settings.camera)await startCamera();else stopCamera();syncSwitches();};
$('monitor').onclick=()=>{if(running){running=false;clearInterval(frameTimer);$('monitor').textContent='Start monitoring';return;}if(!stream){result('Turn the camera on first.',true);return;}running=true;$('monitor').textContent='Stop monitoring';previewFrame();frameTimer=setInterval(previewFrame,1000);};
$('fullscreen').onclick=async()=>{const box=$('cameraBox');try{if(!document.fullscreenElement)await box.requestFullscreen?.();else await document.exitFullscreen?.();}catch{result('Fullscreen is not supported by this browser.',true);}};
if('serviceWorker'in navigator)navigator.serviceWorker.register('sw.js').catch(()=>{});boot();
