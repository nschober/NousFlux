"""LAN-only browser dashboard for NousFlux adaptive RF measurement.

The service owns the serial receivers while the Pi is headless.  It deliberately
reports only measured/calibrated positions; raw CSI changes remain motion scores.
"""
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import json
import math
import os
from pathlib import Path
import threading
import time
import sys
from urllib.parse import parse_qs, urlparse

from .recon_csi import CSI
from .ambient_field import ambient_change_field
from .pi_wifi_link import PiWifiLink
from .rf_zone_model import RFZoneModel
from .rf_direction_model import RFDirectionModel
from .setup import SETUP_PAGE, device_inventory, flash_matching_firmware, probe_esp32


def state_directory():
    """Return an operating-system-appropriate private directory for local data."""
    configured = os.environ.get('NOUSFLUX_STATE_DIR')
    if configured:
        root = Path(configured)
    elif os.name == 'nt':
        root = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'NousFlux'
    elif sys.platform == 'darwin':
        root = Path.home() / 'Library' / 'Application Support' / 'NousFlux'
    else:
        root = Path.home() / '.local' / 'state' / 'nousflux'
    root.mkdir(parents=True, exist_ok=True)
    return root


PAGE = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>
<title>Verdant Radar</title><style>
*{box-sizing:border-box}body{margin:0;background:#07131d;color:#e8f4f2;font:16px system-ui,sans-serif}main{max-width:1000px;margin:auto;padding:24px}h1{margin:0;color:#74e6e8;font-size:1.8rem}.sub{color:#9ab5b9;margin:.35rem 0 1.4rem}.grid{display:grid;grid-template-columns:minmax(0,2fr) minmax(260px,1fr);gap:18px}.card{background:#102534;border:1px solid #315364;border-radius:14px;padding:16px}canvas{width:100%;aspect-ratio:1;background:#061018;border-radius:10px}.value{font-size:1.7rem;color:#74e6e8;font-weight:700}.muted{color:#9ab5b9}.ok{color:#8ff0b1}.warn{color:#ffca75}button{background:#155064;color:#e8f4f2;border:1px solid #74e6e8;border-radius:8px;padding:.55rem .7rem;font-weight:700;cursor:pointer}button:hover{background:#1a647b}.plane-board{margin-top:10px;border:1px solid #315364;border-radius:10px;padding:8px}.plane-title{text-align:center;font-weight:800;letter-spacing:.08em;color:#bceff0;margin:0 0 6px}.direction-board{display:grid;grid-template-columns:repeat(3,1fr);gap:5px}.direction-board button{padding:.45rem}.direction-board .center{background:#273d46;font-size:.78rem;line-height:1.05}ul{padding-left:1.2rem;margin:.6rem 0}code{color:#bceff0}@media(max-width:680px){main{padding:14px}.grid{grid-template-columns:1fr}}</style></head><body><main>
<header class=topbar><h1>FIELD SENSOR</h1><div id=pi-link>● PI LINK / CONNECTING</div></header><main><p class=sub id=status>Connecting to Pi sensor service…</p><section class=field-deck><section class="card radar-card"><canvas id=radar width=680 height=680></canvas><div class=readout><span id=metric-label>RF VARIATION</span><span id=score>—</span><span id=direction>RF CHANGE</span><span id=position>Location unavailable</span></div></section><section class=control-console><section class=plane-grid><section class=plane-panel><h2>ABOVE DEVICE</h2><div id=plane-above></div></section><section class=plane-panel><h2>DEVICE</h2><div id=plane-device></div></section><section class=plane-panel><h2>BELOW DEVICE</h2><div id=plane-below></div></section></section></section></section><section class=stream-panel><div class=stream-grid><div><h3>RECIPROCAL ESP32 LINK</h3><pre id=stream-esp>waiting</pre></div><div><h3>PI WI-FI UPLINK</h3><pre id=stream-pi>waiting</pre></div><div><h3>LOCAL INFERENCE ENGINE</h3><pre id=stream-ai>waiting</pre></div><div><h3>ACQUISITION STATISTICS</h3><pre id=stream-stats>waiting</pre></div></div></section><section class="terminal"><div><h2>ABOVE DEVICE</h2><pre id=terminal-above>waiting</pre></div><div><h2>DEVICE</h2><pre id=terminal-device>waiting</pre></div><div><h2>BELOW DEVICE</h2><pre id=terminal-below>waiting</pre></div></section><span id=calibration hidden></span><span id=annotation hidden></span><span id=health hidden></span></main>
<script>const c=document.querySelector('#radar'),x=c.getContext('2d');function ring(){let w=c.width,h=c.height,q=Math.min(w,h)/2;x.clearRect(0,0,w,h);x.strokeStyle='#20495a';x.lineWidth=2;for(let r=1;r<5;r++){x.beginPath();x.arc(w/2,h/2,q*r/5,0,Math.PI*2);x.stroke()}x.beginPath();x.moveTo(w/2,0);x.lineTo(w/2,h);x.moveTo(0,h/2);x.lineTo(w,h/2);x.stroke();return q}function draw(d){let q=ring(),w=c.width,h=c.height,score=d.motion_score||0;x.fillStyle=score>27?'#ff8178':'#74e6e8';let r=8+score/7;x.beginPath();x.arc(w/2,h/2,r,0,Math.PI*2);x.fill();if(d.position&&d.position.status==='estimated'){let p=d.position,scale=q/Math.max(1,p.uncertainty_m*4);let px=w/2+p.x_m*scale,py=h/2-p.y_m*scale;x.strokeStyle='#ffca75';x.setLineDash([6,5]);x.beginPath();x.arc(px,py,Math.max(10,p.uncertainty_m*scale),0,Math.PI*2);x.stroke();x.setLineDash([]);x.fillStyle='#ffca75';x.beginPath();x.arc(px,py,9,0,Math.PI*2);x.fill()}}async function tick(){try{let d=await(await fetch('/api/state',{cache:'no-store'})).json();document.querySelector('#status').textContent=d.status;document.querySelector('#score').textContent=d.motion_score+'/100';document.querySelector('#health').textContent=d.health;document.querySelector('#direction').textContent=d.direction||'No direction estimate';document.querySelector('#receivers').innerHTML=d.receivers.map(r=>`<li><code>${r.id}</code> · ch ${r.channel} · score ${r.score}</li>`).join('')||'<li>Waiting for receiver frames</li>';document.querySelector('#position').textContent=d.position&&d.position.status==='estimated'?`Calibrated cell ${d.position.cell}: ${d.position.x_m} m, ${d.position.y_m} m ±${d.position.uncertainty_m} m (${d.position.confidence}% confidence)`:'No calibrated location estimate; showing live CSI motion only.';draw(d)}catch(e){document.querySelector('#status').textContent='Pi sensor service unavailable'}setTimeout(tick,750)}tick()</script></body></html>"""

# The Waveshare's horizontal desktop is only 400 pixels high. Keep the scope
# and all three status panels visible without requiring a page scroll.
PAGE = PAGE.replace('</style>', '''
@media (min-width:900px) and (max-height:600px) {
  html,body {height:100%;overflow:hidden}
  main {max-width:none;width:100%;height:100dvh;padding:8px 12px;display:flex;flex-direction:column}
  h1 {font-size:1.1rem;line-height:1.25}
  .sub {font-size:.8rem;margin:2px 0 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .grid {flex:1;min-height:0;grid-template-columns:minmax(0,330px) minmax(0,1fr);gap:10px}
  .grid>.card {min-width:0;min-height:0;display:flex;align-items:center;gap:8px;padding:8px}
  canvas {width:min(calc(100dvh - 70px),310px);height:min(calc(100dvh - 70px),310px);flex:none}
  #position {display:none}
  .grid>div:last-child {min-width:0;min-height:0;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
  .grid>div:last-child>.card {min-width:0;min-height:0;overflow:auto;padding:10px}
  .value {font-size:1.45rem}
  ul {overflow-wrap:anywhere}
}
@media (max-width:680px) {
  main {padding:10px}
  .grid {gap:10px}
  canvas {max-width:100%;height:auto}
  .card {padding:12px}
}
.grid {grid-template-columns:minmax(260px,360px) minmax(0,1fr);align-items:start}
.radar-card {padding:12px}.radar-card canvas{width:100%;height:auto;max-height:330px}
.controls{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.controls>.card:last-child{grid-column:1/-1}
.terminal{margin-top:10px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.terminal>div{background:#03090d;border:1px solid #315364;border-radius:10px;padding:8px;min-height:76px}.terminal h2{font-size:.72rem;letter-spacing:.1em;color:#74e6e8;margin:0 0 5px}.terminal pre{white-space:pre-wrap;overflow:auto;max-height:68px;margin:0;color:#9fffb2;font:11px ui-monospace,SFMono-Regular,monospace;line-height:1.25}
.terminal pre .confidence-low{color:#ff4141}.terminal pre .confidence-mid{color:#ff9f1c}.terminal pre .confidence-high{color:#55ff66}.terminal pre .accepted-line{color:#55ff66}.terminal pre .rejected-line{color:#ff4141}.terminal pre span{display:block}
button.accepted{background:#176b3a;border-color:#8ff0b1;color:#fff}button.rejected{background:#7a2525;border-color:#ff8178;color:#fff}
@media(max-width:800px){.grid,.controls,.terminal{grid-template-columns:1fr}.controls>.card:last-child{grid-column:auto}}
.topbar{display:flex;align-items:center;justify-content:space-between;background:linear-gradient(100deg,#1e2e15,#0b1009);border:1px solid #87955f;border-radius:10px;padding:8px 18px}.topbar h1{margin:0;letter-spacing:.12em;color:#e8ddaf}.topbar #pi-link{font-weight:800;color:#bde998}.field-deck{display:grid;grid-template-columns:minmax(220px,300px) minmax(0,1fr);gap:10px;margin-top:10px}.control-console{min-width:0}.stream-panel{background:#070b06;border:1px solid #728651;border-radius:9px;padding:8px 10px;margin:10px 0;min-height:58px}.stream-grid{display:grid;grid-template-columns:2fr 1.15fr 1.15fr 1fr;gap:10px}.stream-grid>div{min-width:0;border-right:1px solid #48563c;padding-right:8px}.stream-grid>div:last-child{border:0}.stream-grid h3{margin:0 0 3px;color:#e8ddaf;font-size:.67rem;letter-spacing:.09em}.stream-grid pre{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;color:#cdd8a5;font:11px ui-monospace,monospace;line-height:1.25}.plane-grid{display:grid;grid-template-columns:repeat(3,minmax(190px,1fr));gap:10px}.radar-card{padding:10px;background:#07120a;border-color:#6b8748}.radar-card canvas{width:100%;height:auto}.readout{display:grid;gap:3px;text-align:center;font:12px ui-monospace,monospace;color:#bde998}.readout #score{font-size:1.5rem;font-weight:800;color:#64ff67}.plane-panel{background:#202519;border:1px solid #7b875c;border-radius:10px;padding:10px;box-shadow:inset 0 0 24px #000}.plane-panel h2{color:#e8ddaf;text-align:center;margin:0 0 8px;font-size:1.05rem;letter-spacing:.06em}.direction-board{margin:0}.direction-board button{min-height:54px;font-size:1rem;background:linear-gradient(#3b3d34,#151614);border-color:#777565;color:#e8ddaf}.direction-board .center{font-size:.68rem;color:#e8ddaf}.system-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0;padding:9px;background:#10160e;border:1px solid #657849;border-radius:9px}.system-row span{font-size:.78rem;color:#bfd2b0}.accepted{box-shadow:0 0 18px #58ff62!important}.rejected{box-shadow:0 0 18px #ff3838!important}@media(max-width:900px){.field-deck{grid-template-columns:1fr}.plane-grid{grid-template-columns:repeat(3,minmax(160px,1fr))}.stream-grid{grid-template-columns:repeat(2,1fr)}}@media(max-width:600px){.plane-grid,.stream-grid{grid-template-columns:1fr}.stream-grid>div{border-right:0;border-bottom:1px solid #48563c;padding-bottom:5px}.topbar h1{font-size:1.3rem}}
html,body{min-height:100%;background:radial-gradient(ellipse at top,#1a2415 0,#081008 45%,#030604 100%)}body{background-image:linear-gradient(135deg,rgba(172,185,117,.04) 25%,transparent 25%,transparent 50%,rgba(172,185,117,.04) 50%,rgba(172,185,117,.04) 75%,transparent 75%);background-size:8px 8px}main{max-width:none!important;width:100%;min-height:100vh;margin:0;padding:12px 16px}.topbar{width:100%;border:2px solid #7d8e55;border-radius:4px;box-shadow:inset 0 0 0 3px #151b0e,0 3px 12px #000;background:linear-gradient(100deg,#151b0e,#344022 50%,#151b0e)}.topbar h1{text-shadow:2px 2px #000}.sub,.readout{display:none}.field-deck{grid-template-columns:minmax(290px,25vw) minmax(0,1fr);gap:12px}.radar-card,.plane-panel,.stream-panel,.terminal>div{border:2px solid #69794a;border-radius:4px;box-shadow:inset 0 0 0 2px #11170d,inset 0 0 24px #000,0 2px 8px #000}.radar-card{min-height:460px;display:flex;flex-direction:column;justify-content:center}.control-console,.plane-grid{height:100%}.plane-grid{gap:12px}.plane-panel{display:flex;flex-direction:column;padding:12px}.plane-panel h2{background:#1d2814;border:1px solid #708052;border-radius:3px;padding:7px;flex:none}.plane-panel>div{display:flex;flex:1;min-height:0}.direction-board{grid-template-rows:repeat(3,minmax(0,1fr));gap:7px;flex:1;min-height:0;width:100%}.direction-board button{min-height:0;height:100%;border:2px solid #68695b;border-radius:4px;text-shadow:1px 1px #000;box-shadow:inset 0 0 10px #000,0 2px 3px #000}.stream-panel{margin:12px 0;padding:10px 14px}.terminal{margin-top:0;gap:12px}.terminal>div{min-height:100px;padding:10px}.terminal h2{background:#1d2814;border-bottom:1px solid #758557;padding:4px}.terminal pre{max-height:100px;font-size:12px;line-height:1.35}@media(max-width:900px){main{padding:8px}.field-deck{grid-template-columns:1fr}.radar-card{min-height:0}}
@media (min-width:900px) and (max-height:600px){html,body{height:100%;overflow:hidden}main{height:100dvh;padding:5px 8px;overflow:hidden}.topbar{min-height:38px;padding:4px 12px}.topbar h1{font-size:1.15rem}.sub{display:none}.field-deck{height:204px;margin-top:5px;grid-template-columns:255px minmax(0,1fr);gap:7px}.radar-card{min-height:0;padding:5px}.radar-card canvas{height:174px;width:174px;align-self:center}.readout{display:none}.plane-grid{height:100%;gap:7px}.plane-panel{padding:5px}.plane-panel h2{font-size:.78rem;padding:3px;margin:0 0 4px}.direction-board{gap:4px}.direction-board button{min-height:38px;font-size:.78rem;padding:2px}.direction-board .center{font-size:.56rem}.stream-panel{height:52px;min-height:52px;margin:5px 0;padding:5px 8px}.stream-grid{gap:6px}.stream-grid h3{font-size:.55rem;margin-bottom:1px}.stream-grid pre{font-size:9px;line-height:1.1}.terminal{height:75px;margin:0;gap:7px}.terminal>div{min-height:75px;height:75px;padding:5px}.terminal h2{font-size:.58rem;padding:2px;margin:0 0 2px}.terminal pre{max-height:48px;font-size:9px;line-height:1.15}}
@media (min-width:900px) and (max-height:600px){.field-deck{height:270px;grid-template-columns:270px minmax(0,1fr)}.radar-card{height:270px;min-height:270px}.radar-card canvas{width:218px;height:218px}.control-console,.plane-grid,.plane-panel{height:100%}.plane-panel{display:flex;flex-direction:column}.direction-board{flex:none}.direction-board button{min-height:40px;font-size:.84rem}.panel-log{display:block;flex:1;min-height:0;max-height:none;margin:5px 0 0;padding:5px;background:#020704;border:1px solid #5d713d;color:#bce8a4;font:10px ui-monospace,monospace;line-height:1.25;white-space:pre-wrap;overflow:auto}.stream-panel{height:72px;min-height:72px;margin:4px 0;padding:6px 8px}.stream-grid pre{font-size:9px;line-height:1.18}.terminal{display:none}.readout{display:none}}
@media (min-width:900px) and (max-height:600px){.panel-log span{display:block}.panel-log{scrollbar-color:#849c58 #020704;scrollbar-width:thin}}
@media (min-width:900px) and (max-height:600px){body>main>main{height:auto!important;min-height:0!important;padding:0!important;margin:0!important;overflow:visible!important}body>main{height:100dvh!important;padding:5px 8px!important;overflow:hidden}.field-deck{height:204px;grid-template-columns:255px minmax(0,1fr);gap:7px}.radar-card{height:204px;min-height:204px}.radar-card canvas{width:174px;height:174px}.control-console,.plane-grid,.plane-panel{height:100%}.plane-panel{display:flex;padding:5px}.plane-panel h2{font-size:.78rem;padding:3px;margin:0 0 4px;flex:none}.plane-panel>div{display:flex;flex:1;min-height:0}.direction-board{display:grid;grid-template-rows:repeat(3,minmax(0,1fr));gap:4px;flex:1;min-height:0;width:100%}.direction-board button{min-height:0;height:100%;font-size:.78rem;padding:2px}.direction-board .center{font-size:.56rem}.stream-panel{height:52px;min-height:52px;margin:5px 0;padding:5px 8px}.stream-grid pre{font-size:9px;line-height:1.1}.terminal{display:grid;height:75px;margin:0;gap:7px}.terminal>div{display:block;min-height:75px;height:75px;padding:5px}.terminal h2{font-size:.58rem;padding:2px;margin:0 0 2px}.terminal pre{max-height:48px;font-size:9px;line-height:1.15}.panel-log{display:none}}
</style>''')
PAGE = PAGE.replace('<div class=muted>MOTION SCORE</div>',
                    '<div class=muted id=metric-label>MOTION SCORE</div>')
PAGE = PAGE.replace('<title>Verdant Radar</title>', '<title>NOUSFLUX</title>')
PAGE = PAGE.replace('<h1>FIELD SENSOR</h1>', '<h1>NOUSFLUX</h1>')
PAGE = PAGE.replace('PI LINK / CONNECTING', 'LOCAL LINK / CONNECTING')

# Render the attached TX/RX firmware as a packet link monitor. Its RSSI values
# are useful live telemetry, but cannot be plotted as person positions.
PAGE = PAGE[:PAGE.index('<script>')] + '''<script>
const canvas = document.querySelector('#radar');
const ctx = canvas.getContext('2d');
const $ = selector => document.querySelector(selector);
function scope() {
  const w=canvas.width, h=canvas.height, radius=Math.min(w,h)/2;
  ctx.clearRect(0,0,w,h);
  ctx.strokeStyle='#30c952'; ctx.lineWidth=2.5;
  for(let n=1;n<5;n++) {
    ctx.beginPath();ctx.arc(w/2,h/2,radius*n/5,0,Math.PI*2);ctx.stroke();
  }
  ctx.beginPath();ctx.moveTo(w/2,0);ctx.lineTo(w/2,h);
  ctx.moveTo(0,h/2);ctx.lineTo(w,h/2);ctx.stroke();
  return radius;
}
function draw(data) {
  const radius=scope(), w=canvas.width, h=canvas.height;
  if(data.mode==='radio_link') {
    const vectors={N:[0,-1],NE:[.707,-.707],E:[1,0],SE:[.707,.707],S:[0,1],SW:[-.707,.707],W:[-1,0],NW:[-.707,-.707]};
    const symbols={above_device:'↑',device_level:'•',below_device:'↓'};
    const confidenceColor=value=>value<=60?'#ff4141':value<=80?'#ff9f1c':'#55ff66';
    const blips=data.manual_blips||[];
    ctx.textAlign='center';
    for(const blip of blips) {
      const vector=vectors[blip.direction], symbol=symbols[blip.layer];if(!vector||!symbol)continue;
      const alpha=Math.max(.15,1-blip.age_s/30), distance=radius*.56;
      const px=w/2+vector[0]*distance,py=h/2+vector[1]*distance;
      ctx.globalAlpha=alpha;ctx.fillStyle='#55ff66';ctx.shadowColor='#55ff66';ctx.shadowBlur=18;
      if(symbol==='•'){ctx.beginPath();ctx.arc(px,py,11,0,Math.PI*2);ctx.fill();}else{ctx.font='bold 54px system-ui';ctx.fillText(symbol,px,py+18);}
      ctx.shadowBlur=0;
    }
    for(const blip of (data.automatic_blips||[])) {
      const vector=vectors[blip.direction], symbol=symbols[blip.layer];if(!vector||!symbol)continue;
      const distance=radius*.56,px=w/2+vector[0]*distance,py=h/2+vector[1]*distance;
      ctx.globalAlpha=.9;
      ctx.fillStyle=confidenceColor(blip.confidence);if(symbol==='•'){ctx.beginPath();ctx.arc(px,py,11,0,Math.PI*2);ctx.fill();}else{ctx.font='bold 54px system-ui';ctx.fillText(symbol,px,py+18);}
    }
    ctx.globalAlpha=1;
    return;
  }
  ctx.fillStyle='#74e6e8';ctx.beginPath();ctx.arc(w/2,h/2,7,0,Math.PI*2);ctx.fill();
  const p=data.position;
  if(p && p.status==='estimated') {
    const scale=radius/Math.max(1,p.uncertainty_m*4);
    const px=w/2+p.x_m*scale, py=h/2-p.y_m*scale;
    ctx.strokeStyle='#ffca75';ctx.setLineDash([6,5]);ctx.beginPath();
    ctx.arc(px,py,Math.max(10,p.uncertainty_m*scale),0,Math.PI*2);
    ctx.stroke();ctx.setLineDash([]);ctx.fillStyle='#ffca75';
    ctx.beginPath();ctx.arc(px,py,9,0,Math.PI*2);ctx.fill();
  }
}
function deviceList(items) {
  const list=$('#receivers');if(!list)return;list.replaceChildren();
  for(const value of items) {
    const li=document.createElement('li');li.textContent=value;list.append(li);
  }
  if(!items.length) {
    const li=document.createElement('li');li.textContent='Waiting for receiver frames';list.append(li);
  }
}
async function tick() {
  try {
    const response=await fetch('/api/state',{cache:'no-store'});
    if(!response.ok)throw new Error('API unavailable');
    const data=await response.json();
    $('#status').textContent=data.status;
    $('#health').textContent=data.health;
    if(data.mode==='radio_link') {
      const reciprocal=(data.radio_link||[]).find(device=>device.role==='reciprocal');
      $('#metric-label').textContent='RF VARIATION';
      $('#score').textContent=data.calibration&&data.calibration.state==='ready' ? data.motion_score+'/100' : '—';
      $('#direction').textContent=reciprocal
        ? 'Bidirectional packet-RSSI change; not a location or person detector'
        : 'Waiting for reciprocal received packets';
      $('#position').textContent='This display shows calibrated link change only. A room location needs additional spatial measurements.';
      deviceList(data.radio_link.map(device=>
        device.port+' · '+device.role.toUpperCase()+' · '+device.packets+' packets'+
        (device.role==='reciprocal' ? ' · '+Object.entries(device.directions).map(([name,value])=>name+' '+(value.rssi_dbm??'—')+' dBm').join(' / ') :
         device.role==='pi_wifi' ? ' · '+(device.available ? device.rssi_dbm+' dBm · '+(device.rx_mbps??'—')+' Mbps RX' : (device.error||'unavailable')) : '')));
    } else {
      $('#metric-label').textContent='MOTION SCORE';
      $('#score').textContent=data.motion_score+'/100';
      $('#direction').textContent=data.direction||'No direction estimate';
      const p=data.position;
      $('#position').textContent=p&&p.status==='estimated'
        ? 'Calibrated cell '+p.cell+': '+p.x_m+' m, '+p.y_m+' m ±'+p.uncertainty_m+' m'
        : 'No calibrated location estimate; showing live CSI motion only.';
      deviceList(data.receivers.map(device=>
        device.id+' · ch '+device.channel+' · score '+device.score));
    }
    const calibration=data.calibration;
    if(calibration) {
      const counts=Object.entries(calibration.sample_counts||{}).map(([key,value])=>key+' '+value+'/'+calibration.required_samples_per_direction).join(' · ');
      $('#calibration').textContent=calibration.state==='ready'
        ? 'Empty-room baselines ready: '+calibration.baseline_directions.length+' ESP32 directions + Pi Wi-Fi.'
        : calibration.state==='collecting' ? 'Collecting quiet-room samples: '+(counts||'waiting for ESP32 packets')+' · Pi '+calibration.pi_wifi.samples+'/'+calibration.pi_wifi.required_samples
        : 'Calibrate while the room is empty and the link is stable.';
    } else {
      $('#calibration').textContent='Calibration is available only for reciprocal packet telemetry.';
    }
    const esp=(data.radio_link||[]).filter(device=>device.role==='reciprocal');
    const espText=esp.map(device=>device.port+'\\n'+Object.entries(device.directions).map(([name,value])=>name+' TX '+value.tx+' RX '+value.rx+' RSSI '+(value.rssi_dbm??'—')+' dBm').join('\\n')).join('\\n\\n')||'waiting for ESP32 packets';
    const pi=(data.radio_link||[]).find(device=>device.role==='pi_wifi');
    const piText=pi&&pi.available ? 'PI LINK READY\\nRSSI '+pi.rssi_dbm+' dBm\\nRX '+pi.rx_mbps+' Mbps\\nTX '+pi.tx_mbps+' Mbps\\nSamples '+pi.packets : 'Pi Wi-Fi unavailable';
    $('#pi-link').textContent=pi&&pi.available?'● PI LINK READY':'● PI LINK DOWN';
    const history=data.control_history||[];
    const planeLog=layer=>history.filter(item=>item.layer===layer).slice(-4).map(item=>new Date(item.timestamp*1000).toLocaleTimeString()+' '+item.detail+' '+(item.accepted?'ACCEPTED':'REJECTED')).join('\\n')||'No accepted/rejected events yet';
    const ai=data.ai_status||{};
    const aiFor=layer=>ai.status==='automatic' && ai.layer===layer
      ? {text:'AI: '+layer.replace('_',' ').toUpperCase()+' / '+ai.direction+' / '+ai.confidence+'%',className:ai.confidence<=60?'confidence-low':ai.confidence<=80?'confidence-mid':'confidence-high'}
      : {text:'AI HOLD: '+(ai.reason||'learning'),className:'confidence-hold'};
    const stats=data.stats||{};
    $('#stream-esp').textContent=espText;
    $('#stream-pi').textContent=piText;
    $('#stream-ai').textContent=ai.status==='automatic'
      ? ai.layer.replace('_',' ').toUpperCase()+' / '+ai.direction+' / '+ai.confidence+'%'
      : 'HOLD: '+(ai.reason||'learning');
    $('#stream-stats').textContent='UPTIME: '+stats.uptime_s+' s · DATA POINTS: '+stats.serial_data_points+'\\nRF PACKETS: '+stats.radio_packets+' · MANUAL LABELS: '+stats.manual_labels+' · EVENTS: '+stats.control_events;
    function renderLevelLog(selector,layer) {
      const target=$(selector);target.replaceChildren();
      const controls=(data.control_history||[]).filter(item=>item.layer===layer).map(item=>({timestamp:item.timestamp,text:item.detail+' '+(item.accepted?'ACCEPTED':'REJECTED'),className:item.accepted?'accepted-line':'rejected-line'}));
      const decisions=(data.ai_history||[]).filter(item=>item.layer===layer).map(item=>({timestamp:item.timestamp,text:'AI '+item.direction+' '+item.confidence+'%',className:item.confidence<=60?'confidence-low':item.confidence<=80?'confidence-mid':'confidence-high'}));
      const entries=[...controls,...decisions].sort((a,b)=>a.timestamp-b.timestamp).slice(-12);
      if(!entries.length) {target.textContent='Waiting for accepted labels or AI decisions';return;}
      const stamp=timestamp=>{const date=new Date(timestamp*1000),two=value=>String(value).padStart(2,'0');return date.getFullYear()+'-'+two(date.getMonth()+1)+'-'+two(date.getDate())+' '+two(date.getHours())+':'+two(date.getMinutes())+':'+two(date.getSeconds());};
      for(const entry of entries) {const line=document.createElement('span');line.className=entry.className;line.textContent=stamp(entry.timestamp)+' '+entry.text;target.append(line);}
      target.scrollTop=target.scrollHeight;
    }
    renderLevelLog('#terminal-above','above_device');
    renderLevelLog('#terminal-device','device_level');
    renderLevelLog('#terminal-below','below_device');
    draw(data);
  } catch(error) {
    $('#status').textContent='Pi sensor service unavailable';
  }
  setTimeout(tick,750);
}
function flash(button, accepted) { button.classList.remove('accepted','rejected');button.classList.add(accepted?'accepted':'rejected');setTimeout(()=>button.classList.remove('accepted','rejected'),3000); }
async function postControl(button,url,payload) {
  try { const response=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});flash(button,response.ok);if(!response.ok)throw new Error('rejected');return response; }
  catch(error) { flash(button,false);throw error; }
}
function directionBoards() {
  const planes=[['above_device','ABOVE DEVICE'],['device_level','DEVICE'],['below_device','BELOW DEVICE']];
  const directions=[['NW','↖ NW'],['N','↑ N'],['NE','↗ NE'],['W','← W'],['E','→ E'],['SW','↙ SW'],['S','↓ S'],['SE','↘ SE']];
  for(const [layer,title] of planes) {
    const target=$(layer==='above_device'?'#plane-above':layer==='device_level'?'#plane-device':'#plane-below');
    const grid=document.createElement('div');grid.className='direction-board';
    for(const index of [0,1,2,3]) { const [direction,label]=directions[index];grid.append(directionButton(layer,direction,label)); }
    const center=document.createElement('button');center.className='center';center.innerHTML='CALIBRATE<br>EMPTY';center.addEventListener('click',async event=>{
      try { await postControl(event.currentTarget,'/api/calibration',{action:'start',layer}); $('#annotation').textContent='Started global empty-room baseline from '+title+'.'; }
      catch(error) { $('#annotation').textContent='Could not start empty-room calibration.'; }
    });grid.append(center);
    for(const index of [4,5,6,7]) { const [direction,label]=directions[index];grid.append(directionButton(layer,direction,label)); }
    target.append(grid);
  }
}
function directionButton(layer,direction,label) {
  const button=document.createElement('button');button.textContent=label;button.addEventListener('click',async event=>{
    try {
      await postControl(event.currentTarget,'/api/annotation',{action:'direction',direction,layer});
      $('#annotation').textContent='Recorded '+layer.replace('_',' ')+' / '+direction+' manual label.';
    } catch(error) { $('#annotation').textContent='Could not record direction label.'; }
  });return button;
}
directionBoards();
tick();
</script></body></html>'''


class RadarService:
    def __init__(self):
        self.csi = CSI()
        self.started_at = time.monotonic()
        self.pi_wifi = PiWifiLink()
        self.state_dir = state_directory()
        self.zone_model = RFZoneModel(self.state_dir / 'rf-zone-model.json')
        self.training_label = None
        self.training_last_at = 0.0
        self.annotation_path = self.state_dir / 'movement-notes.jsonl'
        self.direction_model = RFDirectionModel(self.annotation_path)
        self.ai_history = deque(maxlen=60)
        self.last_ai_signature = None
        self.control_log_path = self.state_dir / 'web-controls.jsonl'
        self.last_control = None
        self.control_history = deque(maxlen=60)
        self.load_control_history()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.positions = deque(maxlen=8)
        self.thread = threading.Thread(target=self._run, name='nousflux-radar', daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=2)
        self.csi.close()

    def start_radio_calibration(self):
        with self.lock:
            self.csi.start_radio_calibration()
            self.pi_wifi.start_calibration()
            self.start_zone_training('empty')

    def clear_radio_calibration(self):
        with self.lock:
            self.csi.clear_radio_calibration()
            self.pi_wifi.clear_calibration()

    def features(self):
        return self.csi.radio_features() | self.pi_wifi.features()

    def start_zone_training(self, label):
        if label not in ('empty', 'local_room', 'upstairs'):
            raise ValueError('unsupported training label')
        self.training_label = label
        self.training_last_at = 0.0

    def stop_zone_training(self):
        self.training_label = None
        self.zone_model.save()

    def annotate_direction(self, direction, layer):
        if direction not in {'N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW', 'STILL'}:
            raise ValueError('unsupported direction')
        if layer not in {'above_device', 'device_level', 'below_device'}:
            raise ValueError('unsupported direction layer')
        now = time.time()
        entry = {'timestamp': now, 'direction': direction, 'layer': layer, 'features': self.features(),
                 'zone_training': self.training_label,
                 'zone_estimate': self.zone_model.classify(self.features())}
        self.annotation_path.parent.mkdir(parents=True, exist_ok=True)
        with self.annotation_path.open('a') as output:
            output.write(json.dumps(entry, separators=(',', ':')) + '\n')
        self.direction_model.reload()
        return entry

    def record_control(self, control, accepted, detail='', layer=None):
        entry = {'timestamp': time.time(), 'control': control, 'accepted': bool(accepted),
                 'detail': detail, 'layer': layer}
        self.control_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.control_log_path.open('a') as output:
            output.write(json.dumps(entry, separators=(',', ':')) + '\n')
        self.last_control = entry
        self.control_history.append(entry)
        return entry

    def load_control_history(self):
        try:
            entries = [json.loads(line) for line in self.control_log_path.read_text().splitlines()]
            valid = [entry for entry in entries if isinstance(entry, dict)
                     and isinstance(entry.get('timestamp'), (int, float))
                     and isinstance(entry.get('accepted'), bool)]
        except (OSError, ValueError, TypeError):
            valid = []
        self.control_history.extend(valid[-self.control_history.maxlen:])
        self.last_control = self.control_history[-1] if self.control_history else None

    def _run(self):
        while not self.stop.is_set():
            with self.lock:
                self.csi.poll()
                self.pi_wifi.poll()
                now = time.monotonic()
                if self.training_label and now - self.training_last_at >= 1.0:
                    features = self.features()
                    if features:
                        self.zone_model.add(self.training_label, features)
                        self.training_last_at = now
                position = self.csi.locator.position_estimate
                if position.get('status') == 'estimated':
                    point = (time.monotonic(), position['x_m'], position['y_m'], position['uncertainty_m'])
                    if not self.positions or point[1:3] != self.positions[-1][1:3]:
                        self.positions.append(point)
            time.sleep(.05)

    def snapshot(self):
        with self.lock:
            diagnostics = self.csi.diagnostics()
            radio = self.csi.radio_diagnostics()
            pi_wifi = self.pi_wifi.diagnostics()
            radio.append(pi_wifi)
            total_packets = sum(item.get('packets', 0) for item in radio)
            radio_mode = bool(radio) and not any(
                time.monotonic() - item['at'] < 3 for item in self.csi.links.values())
            receivers = []
            now = time.monotonic()
            for (_, receiver, _, channel), item in self.csi.links.items():
                if now - item['at'] < 3:
                    receivers.append({'id': receiver, 'channel': channel, 'score': item['score']})
            receivers.sort(key=lambda value: value['id'])
            csi_score = max((item['score'] for item in self.csi.links.values()
                             if now - item['at'] < 3), default=0)
            esp_calibration = self.csi.radio_calibration_status()
            pi_calibration = {'state': self.pi_wifi.calibration_state,
                              'samples': len(self.pi_wifi.calibration_samples),
                              'required_samples': self.pi_wifi.required_samples}
            states = {esp_calibration['state'], pi_calibration['state']}
            calibration = {'state': 'ready' if states == {'ready'} else
                           'collecting' if 'collecting' in states or 'ready' in states else
                           'not_calibrated',
                           'esp32': esp_calibration, 'pi_wifi': pi_calibration,
                           # Backward-compatible fields consumed by the page.
                           'required_samples_per_direction': esp_calibration['required_samples_per_direction'],
                           'sample_counts': esp_calibration['sample_counts'],
                           'baseline_directions': esp_calibration['baseline_directions']}
            score = (max(self.csi.radio_motion_score(), self.pi_wifi.score())
                     if radio_mode else csi_score)
            direction = None
            if len(self.positions) >= 2:
                _, ax, ay, ar = self.positions[-2]
                _, bx, by, br = self.positions[-1]
                dx, dy = bx-ax, by-ay
                if math.hypot(dx, dy) > max(ar, br):
                    direction = f'Motion bearing {round(math.degrees(math.atan2(dy, dx)) % 360)}°'
            health = (f"{diagnostics['ports']} serial devices · "
                      f"{diagnostics['frames']} valid CSI frames · "
                      f"{diagnostics['lines']} serial lines")
            if diagnostics['note']:
                health += f" · {diagnostics['note']}"
            if radio_mode:
                health += ' · ESP32 reciprocal + Pi Wi-Fi RSSI; not CSI or ranging'
            # The live ESP32 reciprocal path has no anchor coordinates or
            # source-specific ambient measurements, so ARCF must reject a room
            # position rather than render a made-up blip.
            rf_map = ambient_change_field([], None)
            wall_now = time.time()
            features = self.features()
            prediction = self.direction_model.predict(features) if features else {'status':'insufficient','reason':'waiting for features','counts':{}}
            activity = max((item.get('variation_score', 0) for item in radio), default=0)
            automatic_blips = []
            if prediction.get('status') == 'automatic' and activity >= 20:
                automatic_blips.append(prediction | {'source':'learned','activity':activity})
                signature = (prediction['layer'], prediction['direction'],
                             'low' if prediction['confidence'] <= 60 else
                             'mid' if prediction['confidence'] <= 80 else 'high')
                if signature != self.last_ai_signature:
                    self.ai_history.append({'timestamp': wall_now, 'layer': prediction['layer'],
                                            'direction': prediction['direction'],
                                            'confidence': prediction['confidence']})
                    self.last_ai_signature = signature
            elif prediction.get('status') != 'automatic':
                self.last_ai_signature = None
            zone = self.zone_model.classify(features) if features else {
                'zone': 'unknown', 'reason': 'waiting for live link features', 'confidence': 0,
                'samples': self.zone_model.status()}
            zone['training'] = self.training_label
            manual_blips = [
                {'direction': item['detail'], 'layer': item['layer'],
                 'age_s': round(wall_now - item['timestamp'], 1)}
                for item in self.control_history
                if (item['accepted'] and item['control'] == '/api/annotation:direction'
                    and item['layer'] in {'above_device', 'device_level', 'below_device'}
                    and wall_now - item['timestamp'] <= 30)
            ]
            return {'status': diagnostics['status'], 'health': health,
                    'mode': 'radio_link' if radio_mode else 'csi',
                    'radio_link': radio, 'motion_score': score,
                    'calibration': calibration,
                    'rf_map': rf_map,
                    'zone': zone,
                    'last_control': self.last_control,
                    'control_history': list(self.control_history),
                    'stats': {'uptime_s': round(time.monotonic() - self.started_at),
                              'serial_data_points': diagnostics['lines'],
                              'radio_packets': total_packets,
                              'manual_labels': len(self.direction_model.samples),
                              'control_events': len(self.control_history)},
                    'manual_blips': manual_blips,
                    'automatic_blips': automatic_blips,
                    'ai_status': prediction,
                    'ai_history': list(self.ai_history),
                    'receivers': receivers,
                    'position': self.csi.locator.position_estimate if not radio_mode
                    else {'status': 'unknown'},
                    'direction': direction if not radio_mode else None,
                    'diagnostics': diagnostics}


def serve(host, port, ready=None, stop_event=None):
    """Run the local dashboard until interrupted or ``stop_event`` is set.

    ``ready`` receives the selected port.  Desktop launchers use port 0 to
    request a private ephemeral port rather than assuming 8765 is available.
    """
    radar = RadarService(); radar.start()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            if self.path == '/':
                self.send_response(HTTPStatus.OK); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(PAGE.encode()); return
            if self.path == '/setup':
                self.send_response(HTTPStatus.OK); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(SETUP_PAGE.encode()); return
            if self.path == '/api/setup/devices':
                payload = json.dumps({'devices': device_inventory()}).encode()
                self.send_response(HTTPStatus.OK); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(payload); return
            if self.path.startswith('/api/setup/verify'):
                requested = parse_qs(urlparse(self.path).query).get('port', [''])[0]
                with radar.lock:
                    radar.csi.suspend_serial(True)
                try:
                    result = probe_esp32(requested)
                finally:
                    with radar.lock:
                        radar.csi.suspend_serial(False)
                payload = json.dumps(result).encode()
                self.send_response(HTTPStatus.OK); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(payload); return
            if self.path == '/api/state':
                payload = json.dumps(radar.snapshot()).encode()
                self.send_response(HTTPStatus.OK); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(payload); return
            self.send_error(HTTPStatus.NOT_FOUND)
        def do_POST(self):
            if self.path.startswith('/api/setup/flash'):
                requested = parse_qs(urlparse(self.path).query).get('port', [''])[0]
                with radar.lock:
                    radar.csi.suspend_serial(True)
                try:
                    result = flash_matching_firmware(requested)
                finally:
                    with radar.lock:
                        radar.csi.suspend_serial(False)
                payload = json.dumps(result).encode()
                self.send_response(HTTPStatus.OK); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(payload); return
            if self.path not in ('/api/calibration', '/api/training', '/api/annotation'):
                self.send_error(HTTPStatus.NOT_FOUND); return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 1024:
                    raise ValueError
                request = json.loads(self.rfile.read(length))
                if not isinstance(request, dict):
                    raise ValueError
                action = request.get('action')
                if self.path == '/api/calibration' and action == 'start':
                    radar.start_radio_calibration()
                elif self.path == '/api/calibration' and action == 'clear':
                    radar.clear_radio_calibration()
                elif self.path == '/api/training' and action == 'start':
                    with radar.lock:
                        radar.start_zone_training(request.get('label'))
                elif self.path == '/api/training' and action == 'stop':
                    with radar.lock:
                        radar.stop_zone_training()
                elif self.path == '/api/annotation' and action == 'direction':
                    with radar.lock:
                        radar.annotate_direction(request.get('direction'), request.get('layer'))
                else:
                    raise ValueError
            except (ValueError, TypeError, json.JSONDecodeError):
                radar.record_control('invalid_request', False, self.path)
                self.send_error(HTTPStatus.BAD_REQUEST, 'invalid radar-control request'); return
            radar.record_control(f'{self.path}:{action}', True,
                                 request.get('direction') or request.get('label') or '',
                                 request.get('layer'))
            payload = json.dumps(radar.snapshot()).encode()
            self.send_response(HTTPStatus.OK); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(payload)
    server = ThreadingHTTPServer((host, port), Handler)
    server.timeout = .25
    if ready is not None:
        ready(server.server_port)
    try:
        while stop_event is None or not stop_event.is_set():
            server.handle_request()
    finally: radar.close(); server.server_close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Serve the local NousFlux dashboard')
    parser.add_argument('--host', default='0.0.0.0'); parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args(); serve(args.host, args.port)
