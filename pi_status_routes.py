"""Public, status-only Pi dashboard routes for the Agent Bridge.

These routes intentionally expose no tokens, shell access, files, or account data.
Register them from bridge_v3.py with register_routes(app).
"""
import base64
import re
import secrets
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse


PWA_DIR = Path(__file__).parent / "pwa"


def _service_state(name: str) -> str:
    try:
        result = subprocess.run(
            ["systemctl", "is-active", name], capture_output=True, text=True, timeout=3
        )
        return result.stdout.strip() or "unknown"
    except Exception:
        return "unavailable"


def _temperature_c():
    try:
        raw = Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip()
        return round(int(raw) / 1000, 1)
    except Exception:
        try:
            result = subprocess.run(
                ["vcgencmd", "measure_temp"], capture_output=True, text=True, timeout=3
            )
            return result.stdout.strip()
        except Exception:
            return None


def _bridge_health() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def _admin_authorized(request: Request) -> bool:
    try:
        expected = Path("/home/piuser/agent_bridge/.pi_admin_password").read_text().strip()
        header = request.headers.get("authorization", "")
        if not header.startswith("Basic "):
            return False
        decoded = base64.b64decode(header[6:]).decode("utf-8")
        username, password = decoded.split(":", 1)
        return secrets.compare_digest(username, "admin") and secrets.compare_digest(password, expected)
    except Exception:
        return False


def _unauthorized() -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"detail": "Admin authentication required"},
        headers={"WWW-Authenticate": 'Basic realm="Pi Admin"'},
    )


def _quick_url():
    try:
        text = Path("/home/piuser/agent_bridge/cloudflared.log").read_text(errors="replace")
        urls = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com", text)
        return urls[-1] if urls else None
    except Exception:
        return None


def _bridge_token():
    try:
        return Path("/home/piuser/agent_bridge/.bridge_token").read_text().strip()
    except Exception:
        return None


def status_data() -> dict:
    import psutil

    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return {
        "hostname": socket.gethostname(),
        "uptime_seconds": int(time.time() - psutil.boot_time()),
        "cpu_percent": round(psutil.cpu_percent(interval=0.2), 1),
        "cpu_cores": psutil.cpu_count(logical=True),
        "memory": {
            "percent": round(memory.percent, 1),
            "used_gb": round(memory.used / (1024 ** 3), 1),
            "total_gb": round(memory.total / (1024 ** 3), 1),
        },
        "disk": {
            "percent": round(disk.percent, 1),
            "used_gb": round(disk.used / (1024 ** 3), 1),
            "free_gb": round(disk.free / (1024 ** 3), 1),
            "total_gb": round(disk.total / (1024 ** 3), 1),
        },
        "temperature_c": _temperature_c(),
        "services": {
            "agent-bridge": _service_state("agent-bridge.service"),
            "agent-tunnel": _service_state("agent-tunnel.service"),
        },
        "bridge_health": _bridge_health(),
    }


_STATUS_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b1020">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/pwa-icon-192.png">
<link rel="apple-touch-icon" href="/pwa-icon-192.png">
<title>Pi Status</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--card:#151d33;--text:#eef2ff;--muted:#9aa7c7;--accent:#67e8f9;--ok:#4ade80;--bad:#fb7185}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at top,#172554,var(--bg));color:var(--text);font:16px/1.5 system-ui,sans-serif;min-height:100vh;padding:32px 18px}main{max-width:1050px;margin:auto}header{display:flex;justify-content:space-between;gap:16px;align-items:end;margin-bottom:24px}h1{margin:0;font-size:2rem}small{color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:16px}.card{background:color-mix(in srgb,var(--card) 94%,transparent);border:1px solid #334155;border-radius:18px;padding:20px;box-shadow:0 12px 30px #0003}.label{color:var(--muted);font-size:.85rem;text-transform:uppercase;letter-spacing:.08em}.value{font-size:2rem;font-weight:700;margin:8px 0}.detail{color:var(--muted);font-size:.9rem}.wide{grid-column:1/-1}.services{display:grid;gap:10px}.service{display:flex;justify-content:space-between;border-bottom:1px solid #334155;padding-bottom:8px}.ok{color:var(--ok)}.bad{color:var(--bad)}button,.admin-link{background:var(--accent);color:#082f49;border:0;border-radius:10px;padding:10px 16px;font-weight:700;cursor:pointer}.admin-link{display:inline-block;text-decoration:none;text-align:center}.actions{display:flex;gap:10px;align-items:center}#error{color:var(--bad);min-height:1.5em}footer{color:var(--muted);margin-top:20px;font-size:.85rem}
</style>
</head>
<body><main>
<header><div><h1>Pi Status</h1><small id="hostname">Raspberry Pi</small></div><div class="actions"><button id="install" hidden>Install app</button><a class="admin-link" href="/pi-admin">Admin</a><button id="refresh">Refresh</button></div></header>
<div id="error" role="alert"></div>
<section class="grid">
<div class="card"><div class="label">CPU</div><div class="value" id="cpu">—</div><div class="detail" id="cores"></div></div>
<div class="card"><div class="label">Memory</div><div class="value" id="memory">—</div><div class="detail" id="memory-detail"></div></div>
<div class="card"><div class="label">Storage</div><div class="value" id="disk">—</div><div class="detail" id="disk-detail"></div></div>
<div class="card"><div class="label">Uptime</div><div class="value" id="uptime">—</div><div class="detail">Since boot</div></div>
<div class="card"><div class="label">Temperature</div><div class="value" id="temperature">—</div><div class="detail">Thermal zone</div></div>
<div class="card"><div class="label">Bridge health</div><div class="value" id="health">—</div><div class="detail">Local health endpoint</div></div>
<div class="card wide"><div class="label">Services</div><div class="services" id="services"></div></div>
</section>
<footer>Status only. No credentials, tokens, files, or shell access are shown. Updates every 5 seconds.</footer>
</main>
<script>
const $=id=>document.getElementById(id);
const uptime=s=>{const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);return `${d}d ${h}h ${m}m`};
const state=(el,text)=>{el.textContent=text;el.className=text==='active'?'ok':'bad'};
async function load(){try{const r=await fetch('/api/pi-status',{cache:'no-store'});if(!r.ok)throw new Error('HTTP '+r.status);const d=await r.json();$('error').textContent='';$('hostname').textContent=d.hostname;$('cpu').textContent=d.cpu_percent+'%';$('cores').textContent=d.cpu_cores+' logical cores';$('memory').textContent=d.memory.percent+'%';$('memory-detail').textContent=`${d.memory.used_gb} GB used of ${d.memory.total_gb} GB`;$('disk').textContent=d.disk.percent+'%';$('disk-detail').textContent=`${d.disk.free_gb} GB free of ${d.disk.total_gb} GB`;$('uptime').textContent=uptime(d.uptime_seconds);$('temperature').textContent=d.temperature_c==null?'—':d.temperature_c+' °C';state($('health'),d.bridge_health?'active':'offline');$('health').textContent=d.bridge_health?'Healthy':'Offline';const services=$('services');services.replaceChildren();for(const [name,value] of Object.entries(d.services)){const row=document.createElement('div');row.className='service';const label=document.createElement('span');label.textContent=name;const status=document.createElement('span');status.textContent=value;state(status,value);row.append(label,status);services.append(row)}}catch(e){$('error').textContent='Unable to load status: '+e.message}}
$('refresh').addEventListener('click',load);load();setInterval(load,5000);
let deferredInstallPrompt=null;
const installButton=$('install');
window.addEventListener('beforeinstallprompt',event=>{event.preventDefault();deferredInstallPrompt=event;installButton.hidden=false;});
installButton.addEventListener('click',async()=>{if(!deferredInstallPrompt)return;installButton.hidden=true;await deferredInstallPrompt.prompt();deferredInstallPrompt=null;});
if('serviceWorker' in navigator){window.addEventListener('load',()=>{navigator.serviceWorker.register('/sw.js',{scope:'/'}).catch(()=>{});});}
</script></body></html>"""


_ADMIN_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pi Admin — Private Credentials</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--card:#151d33;--text:#eef2ff;--muted:#9aa7c7;--accent:#67e8f9}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,sans-serif;padding:32px 18px}main{max-width:760px;margin:auto;background:var(--card);border:1px solid #334155;border-radius:18px;padding:26px}h1{margin-top:0}a{color:var(--accent)}label{display:block;color:var(--muted);margin:18px 0 6px}input{width:100%;padding:12px;border-radius:10px;border:1px solid #475569;background:#0b1020;color:var(--text);font:inherit}button{margin-top:10px;background:var(--accent);color:#082f49;border:0;border-radius:10px;padding:10px 16px;font-weight:700;cursor:pointer}.note{color:var(--muted);font-size:.9rem}#error{color:#fb7185;min-height:1.5em}
</style>
</head>
<body><main>
<h1>Pi Admin</h1>
<p class="note">Private credentials. Do not share this page or its contents.</p>
<div id="error" role="alert"></div>
<label for="quick">Quick tunnel URL</label><input id="quick" readonly><button id="copy-quick">Copy quick URL</button>
<label for="token">Pi bridge token</label><input id="token" readonly><button id="copy-token">Copy bridge token</button>
<p><a href="/pi-status" target="_blank" rel="noopener">Open public Pi status</a></p>
</main>
<script>
const $=id=>document.getElementById(id);
async function load(){try{const r=await fetch('/api/pi-admin',{credentials:'same-origin',cache:'no-store'});if(!r.ok)throw new Error('HTTP '+r.status);const d=await r.json();$('quick').value=d.quick_url||'';$('token').value=d.bridge_token||'';$('error').textContent=''}catch(e){$('error').textContent='Unable to load private credentials: '+e.message}}
function copy(id){const el=$(id);el.select();if(navigator.clipboard)navigator.clipboard.writeText(el.value)}
$('copy-quick').addEventListener('click',()=>copy('quick'));$('copy-token').addEventListener('click',()=>copy('token'));load();
</script></body></html>"""


def register_routes(app):
    @app.get("/manifest.webmanifest", include_in_schema=False)
    def pwa_manifest():
        return FileResponse(PWA_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def pwa_service_worker():
        return FileResponse(PWA_DIR / "sw.js", media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})

    @app.get("/pwa-icon-192.png", include_in_schema=False)
    def pwa_icon_192():
        return FileResponse(PWA_DIR / "pwa-icon-192.png", media_type="image/png")

    @app.get("/pwa-icon-512.png", include_in_schema=False)
    def pwa_icon_512():
        return FileResponse(PWA_DIR / "pwa-icon-512.png", media_type="image/png")

    @app.get("/pi-status", include_in_schema=False)
    def pi_status_page():
        return HTMLResponse(_STATUS_HTML)

    @app.get("/api/pi-status", include_in_schema=False)
    def pi_status_api():
        return status_data()

    @app.get("/pi-admin", include_in_schema=False)
    def pi_admin_page(request: Request):
        if not _admin_authorized(request):
            return _unauthorized()
        return HTMLResponse(_ADMIN_HTML)

    @app.get("/api/pi-admin", include_in_schema=False)
    def pi_admin_api(request: Request):
        if not _admin_authorized(request):
            return _unauthorized()
        return {
            "quick_url": _quick_url(),
            "bridge_token": _bridge_token(),
        }
