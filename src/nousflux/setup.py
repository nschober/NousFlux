"""First-run device discovery and non-destructive ESP32 readiness checks."""
from __future__ import annotations

import re
import subprocess
import sys

from .recon_csi import USB_BRIDGES


SETUP_PAGE = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>
<title>NOUSFLUX · Setup</title><style>
body{margin:0;background:#071006;color:#edf7de;font:16px system-ui,sans-serif}main{max-width:980px;margin:auto;padding:28px}.top{border:2px solid #86a65e;padding:16px;background:#172311}.eyebrow{color:#b9eb8b;letter-spacing:.15em;font-weight:800}.grid{display:grid;grid-template-columns:1.2fr .8fr;gap:16px;margin-top:16px}.card{border:1px solid #658244;background:#0b1508;padding:18px}.card h2{margin:0 0 10px}.device{border-top:1px solid #405531;padding:12px 0}.device:first-child{border-top:0}.ok{color:#75f38a}.warn{color:#f0bf64}.bad{color:#fa7777}button,a.button{background:#93e878;color:#0a1707;border:0;padding:11px 16px;font-weight:800;cursor:pointer;text-decoration:none;display:inline-block}button:disabled{opacity:.5}.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:16px}code{color:#d5f7af;word-break:break-all}.small{color:#c4d6b5;font-size:.9rem;line-height:1.45}@media(max-width:720px){main{padding:14px}.grid{grid-template-columns:1fr}}</style></head><body><main>
<div class=top><div class=eyebrow>NOUSFLUX · FIRST-RUN WIZARD</div><h1>Verify the sensing chain</h1><div class=small>NousFlux will not mark sensing ready merely because a USB device exists. It needs two accessible ESP32-class nodes, a successful chip probe, and advancing telemetry after the dashboard starts.</div></div>
<div class=grid><section class=card><h2>Connected devices</h2><div id=devices>Scanning serial ports…</div><div class=actions><button id=scan>Rescan devices</button><button id=verify>Probe ESP32 candidates</button></div></section><aside class=card><h2>Readiness</h2><div id=ready class=warn>Waiting for device scan.</div><hr><div class=small><b>Probe safety:</b> the probe reads ESP identification using esptool. It does not erase or flash firmware. A busy port is reported as unavailable; stop another program that owns the port before retrying.</div><div class=actions><a class=button href="/">Open dashboard</a></div></aside></div>
<section class=card style="margin-top:16px"><h2>Next automatic check</h2><div class=small>Once two nodes are probed, open the dashboard. NousFlux then checks that both serial streams are fresh and packet counters advance. A failed check is shown as unavailable sensing, not no movement.</div></section>
</main><script>
const $=s=>document.querySelector(s);let latest=[];
function esc(v){const n=document.createElement('span');n.textContent=v;return n.innerHTML}
function render(items){latest=items;const candidates=items.filter(x=>x.supported_bridge);const good=items.filter(x=>x.probe&&x.probe.ok);$('#devices').innerHTML=items.length?items.map(x=>`<div class=device><b>${esc(x.port)}</b> ${x.supported_bridge?'<span class=ok>supported bridge</span>':'<span class=warn>unrecognized bridge</span>'}<br><span class=small>${esc(x.description||'No description')} · ${esc(x.vid_pid||'no VID/PID')}</span>${x.probe?`<br><span class=${x.probe.ok?'ok':'bad'}>${esc(x.probe.message)}</span>`:''}</div>`).join(''):'<span class=bad>No serial devices found.</span>';$('#ready').className=good.length>=2?'ok':candidates.length>=2?'warn':'bad';$('#ready').textContent=good.length>=2?'Two ESP32 nodes verified. Open the dashboard to verify live telemetry.':candidates.length>=2?'Two likely node bridges found. Run the ESP32 probe.':'Connect two ESP32 nodes through data-capable USB cables.'}
async function scan(){const r=await fetch('/api/setup/devices');render((await r.json()).devices)}
$('#scan').onclick=scan;$('#verify').onclick=async()=>{const b=$('#verify');b.disabled=true;for(const d of latest.filter(x=>x.supported_bridge)){const r=await fetch('/api/setup/verify?port='+encodeURIComponent(d.port));const data=await r.json();d.probe=data}render(latest);b.disabled=false};scan();
</script></body></html>"""


def device_inventory():
    """Return serial devices without opening them."""
    try:
        from serial.tools.list_ports import comports
    except ImportError:
        return []
    devices = []
    for port in sorted(comports(), key=lambda entry: entry.device):
        vid_pid = ((port.vid, port.pid) if port.vid is not None and port.pid is not None else None)
        devices.append({
            'port': port.device,
            'description': port.description or '',
            'vid_pid': f'{port.vid:04x}:{port.pid:04x}' if vid_pid else '',
            'supported_bridge': vid_pid in USB_BRIDGES,
        })
    return devices


def probe_esp32(port: str):
    """Ask esptool for chip identity; no flash or erase action is requested."""
    known = {item['port'] for item in device_inventory()}
    if port not in known:
        return {'ok': False, 'message': 'Selected serial device is no longer present.'}
    try:
        process = subprocess.run(
            [sys.executable, '-m', 'esptool', '--port', port, 'chip_id'],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except subprocess.TimeoutExpired:
        return {'ok': False, 'message': 'Probe timed out. Check cable, boot state, or port ownership.'}
    output = f'{process.stdout}\n{process.stderr}'
    chip = re.search(r'Chip is ([^\n]+)', output)
    mac = re.search(r'MAC:\s*([0-9a-f:]{17})', output, re.I)
    if process.returncode == 0 and chip:
        return {'ok': True, 'chip': chip.group(1).strip(), 'mac': mac.group(1) if mac else '',
                'message': f'Verified {chip.group(1).strip()} {mac.group(1) if mac else ""}'.strip()}
    if 'Resource temporarily unavailable' in output or 'exclusively lock' in output:
        return {'ok': False, 'message': 'Port is busy. Stop the program currently using it, then retry.'}
    message = next((line.strip() for line in output.splitlines() if 'error' in line.lower()), 'ESP32 probe failed.')
    return {'ok': False, 'message': message[:220]}
