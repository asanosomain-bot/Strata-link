#!/usr/bin/env python3
"""Strata Link - phone remote for a home Strata instance.

PC side only. Stdlib only (Windows Python 3.10+).
- Serves an installable mobile web app (PWA) for Android.
- Proxies chat / status / load / unload to Strata at 127.0.0.1:18500.
- Strata's own API key is discovered locally and never sent to the phone.
- Phone access is gated by a pairing code -> long token (cookie).
- Intended transport: Tailscale (phone + PC on same tailnet).
  Do NOT port-forward this to the public internet.
"""
import json, os, secrets, socket, sys, threading, time
import urllib.request, urllib.error, urllib.parse, webbrowser, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
# When frozen into StrataLink.exe, keep config next to the exe (not in the
# temp extraction dir), so pairing survives restarts.
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else HERE
CONFIG = os.path.join(APP_DIR, "strata-link-config.json")
STRATA = os.environ.get("STRATA_BASE", "http://127.0.0.1:18500")
# Strata's desktop app serves its own UI here; the engine (18500) may not.
STRATA_UI = os.environ.get("STRATA_UI_BASE", "http://127.0.0.1:8791")
PORT = int(os.environ.get("STRATA_LINK_PORT", "18501"))
VERSION = "0.3.0"  # replaced by CI with the release version
UPDATE_REPO = "asanosomain-bot/Strata-link"

def log(*args):
    """Quiet logging: windowed exe has no console, so never rely on print."""
    msg = " ".join(str(a) for a in args)
    try:
        if sys.stdout:
            print(msg, flush=True)
    except Exception:
        pass
    try:
        p = os.path.join(APP_DIR, "strata-link.log")
        if os.path.exists(p) and os.path.getsize(p) > 200_000:
            os.replace(p, p + ".old")
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass

# ---------------------------------------------------------------- config
def load_config():
    if os.path.exists(CONFIG):
        try:
            return json.load(open(CONFIG, encoding="utf-8"))
        except Exception:
            pass
    cfg = {"token": secrets.token_urlsafe(32), "pair_code": f"{secrets.randbelow(1000000):06d}"}
    json.dump(cfg, open(CONFIG, "w", encoding="utf-8"), indent=2)
    return cfg

CFG = load_config()

def rotate_pair_code():
    CFG["pair_code"] = f"{secrets.randbelow(1000000):06d}"
    json.dump(CFG, open(CONFIG, "w", encoding="utf-8"), indent=2)

def qr_svg(url):
    sys.path.insert(0, HERE)
    import segno
    q = segno.make(url, error="m")
    rows = list(q.matrix)
    n = len(rows); quiet = 4; size = n + quiet * 2
    rects = []
    for y, row in enumerate(rows):
        for x, v in enumerate(row):
            if v:
                rects.append(f'<rect x="{x+quiet}" y="{y+quiet}" width="1" height="1"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
            f'style="width:min(78vw,360px);background:#fff;border-radius:16px">'
            f'<g fill="#000">{"".join(rects)}</g></svg>')

# ---------------------------------------------------------------- strata key
_key_cache = {"key": None, "at": 0}

def find_strata_key():
    if _key_cache["key"] and time.time() - _key_cache["at"] < 300:
        return _key_cache["key"]
    home = os.path.expanduser("~")
    roots = [os.path.join(home, ".strata"), os.path.join(home, "Documents", "Strata"),
             os.path.join(home, "AppData", "Local", "Programs", "Strata"),
             os.path.join(home, "AppData", "Roaming", "Strata"),
             os.path.join(home, "AppData", "Local", "Strata")]
    cands = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in ("Models", "packs", "Workspace", "python", "node")]
            if dp.count(os.sep) - root.count(os.sep) > 3:
                dn[:] = []
            for name in fn:
                if not name.endswith(".json") or name == "state.json":
                    continue
                p = os.path.join(dp, name)
                try:
                    if os.path.getsize(p) > 2_000_000:
                        continue
                    d = json.load(open(p, encoding="utf-8", errors="ignore"))
                except Exception:
                    continue
                stack = [d]
                while stack:
                    cur = stack.pop()
                    if isinstance(cur, dict):
                        for k, v in cur.items():
                            if isinstance(v, str) and len(v) >= 16 and "key" in k.lower():
                                if v not in cands:
                                    cands.append(v)
                            stack.append(v)
                    elif isinstance(cur, list):
                        stack.extend(cur)
    for c in cands:
        code, _ = strata_req("GET", "/v1/models", key=c, timeout=5)
        if code == 200:
            _key_cache.update(key=c, at=time.time())
            return c
    return None

def strata_req(method, path, body=None, key="auto", timeout=30):
    if key == "auto":
        key = find_strata_key()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(
        STRATA + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, {"raw": raw[:2000]}
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "replace")[:1000]}
    except Exception as e:
        return None, {"error": f"{type(e).__name__}: {e}"}

# ---------------------------------------------------------------- web app
APP_HTML = r"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0b1020"><link rel="manifest" href="/manifest.webmanifest">
<title>Strata Link</title><style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:radial-gradient(120% 90% at 20% 0%,#243b6b,#0b1020 60%);color:#eef2ff;min-height:100dvh;display:flex;flex-direction:column}
header{padding:14px 16px;display:flex;align-items:center;gap:10px;backdrop-filter:blur(14px);background:rgba(255,255,255,.06);border-bottom:1px solid rgba(255,255,255,.12);position:sticky;top:0}
h1{font-size:18px;margin:0;flex:1}.pill{font-size:12px;padding:4px 10px;border-radius:99px;background:rgba(255,255,255,.12)}
.pill.ok{background:rgba(52,211,153,.25)}.pill.ng{background:rgba(248,113,113,.25)}
#log{flex:1;overflow:auto;padding:16px;display:flex;flex-direction:column;gap:10px}
.msg{max-width:88%;padding:10px 13px;border-radius:18px;line-height:1.55;white-space:pre-wrap;word-break:break-word;background:rgba(255,255,255,.09);border:1px solid rgba(255,255,255,.1)}
.me{align-self:flex-end;background:rgba(96,165,250,.35)}.sys{align-self:center;font-size:12px;opacity:.75;background:none;border:none}
.bar{display:flex;gap:8px;padding:10px 12px calc(10px + env(safe-area-inset-bottom));background:rgba(10,14,28,.75);backdrop-filter:blur(14px)}
textarea{flex:1;border-radius:16px;border:1px solid rgba(255,255,255,.18);background:rgba(255,255,255,.08);color:inherit;padding:11px;font-size:16px;resize:none;max-height:120px}
button{border:none;border-radius:16px;padding:0 16px;background:#60a5fa;color:#06101f;font-weight:700;font-size:15px}
button.ghost{background:rgba(255,255,255,.12);color:inherit;font-weight:600;padding:8px 12px;font-size:13px}
.row{display:flex;gap:8px;padding:8px 12px;flex-wrap:wrap;align-items:center;font-size:13px}
input[type=number]{width:64px;background:rgba(255,255,255,.08);color:inherit;border:1px solid rgba(255,255,255,.18);border-radius:10px;padding:6px}
#pair{margin:auto;text-align:center;padding:24px}#pair input{font-size:28px;letter-spacing:8px;text-align:center;width:220px;padding:12px;border-radius:16px;border:1px solid rgba(255,255,255,.25);background:rgba(255,255,255,.08);color:inherit}
.hidden{display:none!important}
</style></head><body>
<header><h1>☀️ Strata Link</h1><span id="st" class="pill">確認中</span></header>
<div id="pair" class="hidden"><p>PCの画面に出ている<br>6桁のペアリングコードを入れて</p>
<input id="code" inputmode="numeric" maxlength="6" placeholder="000000"><br><br>
<button id="pairbtn" style="padding:12px 28px">接続する</button></div>
<main id="main" class="hidden" style="display:flex;flex-direction:column;flex:1;min-height:0">
<div class="row"><span id="model">model: -</span>
<button class="ghost" id="load">モデル読込</button><button class="ghost" id="unload">解放</button>
<button class="ghost" id="clear">履歴クリア</button></div>
<div class="row"><label>温度 <input type="number" id="temp" step="0.1" min="0" max="2" value="0.7"></label>
<label>最大token <input type="number" id="maxt" step="256" min="64" max="131072" value="8192"></label>
<span id="speed"></span></div>
<div id="log"></div>
<div class="row"><label class="ghost" style="padding:8px 12px;border-radius:16px;background:rgba(255,255,255,.12);cursor:pointer">ファイル添付<input type="file" id="file" class="hidden" accept=".txt,.md,.py,.js,.ts,.html,.css,.json,.csv,.c,.cpp,.h,.rs,.go,.java,.gd,.cs"></label><span id="chars"></span><button class="ghost" id="dl">最後の回答を保存</button></div>
<div class="bar"><textarea id="inp" rows="2" placeholder="家のStrataに聞く…（長文OK）"></textarea><button id="send">送信</button></div>
</main><script>
const $=id=>document.getElementById(id);let history=[],model=null,busy=false;
function add(t,cls){const d=document.createElement('div');d.className='msg '+(cls||'');d.textContent=t;$('log').appendChild(d);$('log').scrollTop=1e9;return d}
async function api(p,opt){const r=await fetch(p,opt);if(r.status===401){$('pair').classList.remove('hidden');$('main').classList.add('hidden');throw new Error('pair')}return r}
async function status(){try{const r=await api('/api/status');const j=await r.json();
 $('main').classList.remove('hidden');$('pair').classList.add('hidden');
 const ok=j.strata_ok;$('st').textContent=ok?(j.loaded?'稼働中':'接続OK・未読込'):'Strata停止中';
 $('st').className='pill '+(ok?'ok':'ng');model=j.model;$('model').textContent='model: '+(model||'-');
}catch(e){if(e.message!=='pair'){$('st').textContent='PCに届かない';$('st').className='pill ng'}}}
$('pairbtn').onclick=async()=>{const r=await fetch('/api/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:$('code').value})});
 if(r.ok){status()}else alert('コードが違うみたい')};
async function act(p,label){add(label+'…','sys');const r=await api(p,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
 add(label+'結果: '+r.status,'sys');status()}
$('load').onclick=()=>act('/api/load','モデル読込');$('unload').onclick=()=>act('/api/unload','モデル解放');
$('clear').onclick=()=>{history=[];saveHist();$('log').innerHTML='';add('履歴をクリアしたよ','sys')};
function esc(t){return t.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function render(el,t){let h=esc(t).replace(/```(\w*)\n([\s\S]*?)(```|$)/g,(m,l,c)=>'<pre style="overflow:auto;background:rgba(0,0,0,.45);padding:10px;border-radius:12px;font-size:13px"><code>'+c+'</code></pre><button class="ghost" onclick="navigator.clipboard.writeText(this.previousElementSibling.innerText)">コードをコピー</button>');
 h=h.replace(/`([^`]+)`/g,'<code style="background:rgba(0,0,0,.4);padding:1px 5px;border-radius:6px">$1</code>');
 h=h.replace(/^### (.*)$/gm,'<b>$1</b>').replace(/\*\*([^*]+)\*\*/g,'<b>$1</b>');
 el.innerHTML=h;$('log').scrollTop=1e9}
function saveHist(){try{localStorage.setItem('sl_hist',JSON.stringify(history.slice(-40)))}catch(e){}}
try{history=JSON.parse(localStorage.getItem('sl_hist')||'[]');
 for(const m of history){const d=add('',m.role==='user'?'me':'');render(d,m.content)}}catch(e){}
$('file').onchange=async e=>{const f=e.target.files[0];if(!f)return;const t=await f.text();
 $('inp').value+=($('inp').value?'\n':'')+'--- '+f.name+' ---\n'+t;updChars()};
function updChars(){$('chars').textContent=$('inp').value.length?$('inp').value.length+'文字':''}
$('inp').addEventListener('input',updChars);
$('dl').onclick=()=>{const last=[...history].reverse().find(m=>m.role==='assistant');if(!last)return;
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([last.content],{type:'text/plain'}));
 a.download='strata-answer.txt';a.click()};
async function send(){if(busy)return;const t=$('inp').value.trim();if(!t)return;$('inp').value='';updChars();busy=true;
 add(t,'me');history.push({role:'user',content:t});const out=add('…');let text='';const t0=performance.now();
 try{for(let round=0;round<8;round++){
  const r=await api('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({messages:history,temperature:parseFloat($('temp').value),max_tokens:parseInt($('maxt').value)})});
  const rd=r.body.getReader(),dec=new TextDecoder();let buf='',finish=null,roundText='';
  while(true){const{done,value}=await rd.read();if(done)break;buf+=dec.decode(value,{stream:true});
   let i;while((i=buf.indexOf('\n'))>=0){const line=buf.slice(0,i);buf=buf.slice(i+1);
    if(line.startsWith('data:')){const ss=line.slice(5).trim();if(ss==='[DONE]')continue;
     try{const j=JSON.parse(ss);const d=j.choices?.[0]?.delta?.content||'';roundText+=d;text+=d;render(out,text);
      finish=j.choices?.[0]?.finish_reason||finish;
      if(j.usage?.completion_tokens){const dt=(performance.now()-t0)/1000;
       $('speed').textContent=(j.usage.completion_tokens/dt).toFixed(1)+' tok/s (全体込み)'}}catch(e){}}}}
  if(finish!=='length')break;
  add('長文のため続きを生成中…','sys');
  history.push({role:'assistant',content:roundText},{role:'user',content:'続きをそのまま書いて。繰り返しなしで。'});
 }
  history.push({role:'assistant',content:text});saveHist();
 }catch(e){out.textContent='エラー: '+e.message}busy=false;status()}
$('send').onclick=send;$('inp').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send()}});
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js');
status();setInterval(status,15000);
</script></body></html>"""

MANIFEST = {"name": "Strata Link", "short_name": "Strata Link", "start_url": "/",
            "display": "standalone", "background_color": "#0b1020", "theme_color": "#0b1020",
            "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}]}
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect width="100" height="100" rx="22" fill="#0b1020"/>'
        '<circle cx="50" cy="58" r="20" fill="#fbbf24"/>'
        '<rect x="8" y="58" width="84" height="34" fill="#0b1020"/></svg>')
SW = "self.addEventListener('fetch',e=>{});"

# ---------------------------------------------------------------- server
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def authed(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        if "sl_token" in c and secrets.compare_digest(c["sl_token"].value, CFG["token"]):
            return True
        auth = self.headers.get("Authorization", "")
        return auth.startswith("Bearer ") and secrets.compare_digest(auth[7:], CFG["token"])

    def send_bytes(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/pair":
            code = urllib.parse.parse_qs(parsed.query).get("code", [""])[0]
            if secrets.compare_digest(code, CFG["pair_code"]):
                rotate_pair_code()  # QR is one-time
                self.send_response(302)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie",
                    f"sl_token={CFG['token']}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax")
                self.end_headers(); return
            return self.send_bytes(403, "コードが古いみたい。PCのQRを読み直して。", "text/plain; charset=utf-8")
        if parsed.path == "/qr":
            if self.client_address[0] not in ("127.0.0.1", "::1") and not self.authed():
                return self.send_bytes(403, {"error": "QR page is PC-local only"})
            blocks = []
            ips = local_ips() or ["127.0.0.1"]
            for ip in ips:
                url = f"http://{ip}:{PORT}/pair?code={CFG['pair_code']}"
                tag = "Tailscale（どこからでも）" if ip.startswith("100.") else "自宅Wi-Fi用"
                blocks.append(f"<h2>{tag}</h2>{qr_svg(url)}<p>{url}</p>")
            html = ("<!doctype html><meta charset=utf-8><title>Strata Link QR</title>"
                    "<body style='font-family:system-ui;text-align:center;background:#0b1020;color:#eef2ff;padding:24px'>"
                    "<h1>☀️ Strata Link</h1><p>スマホのカメラでQRを通すだけで接続できるよ。"
                    "QRは1回使い切り。</p>" + "".join(blocks) + "</body>")
            return self.send_bytes(200, html, "text/html; charset=utf-8")
        if parsed.path.startswith("/s/") or parsed.path == "/s":
            return self.proxy(parsed)
        if parsed.path == "/link":
            return self.send_bytes(200, APP_HTML, "text/html; charset=utf-8")
        if parsed.path == "/":
            if not self.authed():
                return self.send_bytes(200, APP_HTML, "text/html; charset=utf-8")
            # Default screen = Strata's own UI. Fall back to the Link UI
            # only if Strata does not serve a web page at its root.
            if self.ui_base():
                return self.proxy(urllib.parse.urlparse("/s/"))
            return self.send_bytes(200, APP_HTML, "text/html; charset=utf-8")
        if self.path == "/manifest.webmanifest":
            return self.send_bytes(200, MANIFEST, "application/manifest+json")
        if self.path == "/icon.svg":
            return self.send_bytes(200, ICON, "image/svg+xml")
        if self.path == "/sw.js":
            return self.send_bytes(200, SW, "text/javascript")
        if not self.authed():
            return self.send_bytes(401, {"error": "pairing required"})
        if self.path == "/api/status":
            hc, health = strata_req("GET", "/health", key=None, timeout=5)
            mc, models = strata_req("GET", "/v1/models", timeout=5)
            model = None
            try:
                model = models["data"][0]["id"]
            except Exception:
                pass
            loaded = None
            if isinstance(health, dict):
                loaded = health.get("loaded", health.get("model_loaded"))
            return self.send_bytes(200, {"strata_ok": hc == 200, "loaded": loaded,
                                         "model": model, "health": health})
        return self.send_bytes(404, {"error": "not found"})

    UI_BASE = None  # detected: desktop app host (8791) or engine server
    UI_CHECKED_AT = 0.0

    def ui_base(self):
        # Prefer the desktop app UI (8791) and re-check periodically: if it
        # was down at first access we may have cached the engine instead,
        # and the phone would keep seeing the wrong screen forever.
        now = time.time()
        if type(self).UI_BASE == STRATA_UI and now - type(self).UI_CHECKED_AT < 60:
            return type(self).UI_BASE
        if type(self).UI_BASE and now - type(self).UI_CHECKED_AT < 15:
            return type(self).UI_BASE
        type(self).UI_CHECKED_AT = now
        for base in (STRATA_UI, STRATA):
            try:
                req = urllib.request.Request(base + "/",
                                             headers={"Host": "localhost"})
                up = urllib.request.urlopen(req, timeout=5)
                ctype = up.headers.get("Content-Type", ""); up.close()
                if "text/html" in ctype:
                    type(self).UI_BASE = base
                    return base
            except Exception:
                continue
        type(self).UI_BASE = None
        return None

    def proxy(self, parsed, body=None):
        """Authenticated reverse proxy to Strata's own web UI, as-is."""
        if not self.authed():
            return self.send_bytes(401, {"error": "pairing required"})
        path = parsed.path[2:] or "/"
        if parsed.query:
            path += "?" + parsed.query
        base = self.ui_base() or STRATA
        key = find_strata_key() if base == STRATA else None
        # Strata's app host only answers Host=localhost and rejects foreign
        # Origin headers; present as a local script (no Origin forwarded).
        headers = {"Accept-Encoding": "identity", "Host": "localhost"}
        for h in ("Content-Type", "Accept"):
            if self.headers.get(h):
                headers[h] = self.headers[h]
        if key:
            headers["Authorization"] = "Bearer " + key
        req = urllib.request.Request(base + path, method=self.command,
                                     data=body, headers=headers)
        try:
            up = urllib.request.urlopen(req, timeout=900)
            code, hdrs, stream = up.status, up.headers, up
        except urllib.error.HTTPError as e:
            code, hdrs, stream = e.code, e.headers, e
        except Exception as e:
            return self.send_bytes(502, {"error": f"Strataに届かない: {type(e).__name__}"})
        ctype = hdrs.get("Content-Type", "application/octet-stream")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if hdrs.get("Location"):
            loc = hdrs["Location"]
            if loc.startswith("/"):
                loc = "/s" + loc
            self.send_header("Location", loc)
        self.end_headers()
        try:
            if any(t in ctype for t in ("text/html", "javascript", "text/css")):
                data = stream.read().decode("utf-8", "replace")
                data = data.replace('"/', '"/s/').replace("'/", "'/s/").replace("(/", "(/s/")
                data = data.replace("/s/s/", "/s/")
                if "text/html" in ctype and "<head" in data:
                    data = data.replace("<head", '<head><base href="/s/">', 1)
                self.wfile.write(data.encode())
            else:
                while True:
                    chunk = stream.read(16384)
                    if not chunk:
                        break
                    self.wfile.write(chunk); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/s/"):
            n = int(self.headers.get("Content-Length") or 0)
            return self.proxy(parsed, self.rfile.read(n) if n else None)
        if self.path == "/api/pair":
            body = self.read_json()
            if secrets.compare_digest(str(body.get("code", "")), CFG["pair_code"]):
                rotate_pair_code()
                return self.send_bytes(200, {"ok": True}, extra={
                    "Set-Cookie": f"sl_token={CFG['token']}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"})
            time.sleep(1)  # slow down guessing
            return self.send_bytes(403, {"error": "bad code"})
        if not self.authed():
            return self.send_bytes(401, {"error": "pairing required"})
        if self.path in ("/api/load", "/api/unload"):
            self.read_json()
            path = "/load" if self.path == "/api/load" else "/unload?wait=60"
            code, resp = strata_req("POST", path, {}, timeout=600)
            return self.send_bytes(code or 502, resp)
        if self.path == "/api/chat":
            body = self.read_json()
            mc, models = strata_req("GET", "/v1/models", timeout=5)
            model = body.get("model")
            if not model:
                try:
                    model = models["data"][0]["id"]
                except Exception:
                    return self.send_bytes(502, {"error": "no model from Strata", "detail": models})
            payload = {"model": model, "messages": body.get("messages", []),
                       "temperature": body.get("temperature", 0.7),
                       "max_tokens": body.get("max_tokens", 2048),
                       "stream": True, "stream_options": {"include_usage": True}}
            key = find_strata_key()
            headers = {"Content-Type": "application/json"}
            if key:
                headers["Authorization"] = "Bearer " + key
            req = urllib.request.Request(STRATA + "/v1/chat/completions",
                                         data=json.dumps(payload).encode(), headers=headers)
            try:
                upstream = urllib.request.urlopen(req, timeout=900)
            except urllib.error.HTTPError as e:
                return self.send_bytes(e.code, {"error": e.read().decode("utf-8", "replace")[:1000]})
            except Exception as e:
                return self.send_bytes(502, {"error": f"{type(e).__name__}: {e}"})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                while True:
                    chunk = upstream.read(4096)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        return self.send_bytes(404, {"error": "not found"})

def local_ips():
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass
    return ips

# ---------------------------------------------------------------- auto-update
def _ver_tuple(v):
    try:
        return tuple(int(x) for x in v.strip().lstrip("v").split("."))
    except Exception:
        return (0,)

def check_for_update():
    """Frozen exe only: if GitHub has a newer release, swap and restart.

    Runs in a background thread so startup is never blocked; any failure
    (offline, rate limit, bad asset) just leaves the current version running.
    Disable with STRATA_LINK_NO_UPDATE=1 or --no-update.
    """
    if not getattr(sys, "frozen", False):
        return
    if os.environ.get("STRATA_LINK_NO_UPDATE") or "--no-update" in sys.argv:
        return
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
            headers={"Accept": "application/vnd.github+json",
                     "User-Agent": f"StrataLink/{VERSION}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            rel = json.load(r)
        tag = rel.get("tag_name", "")
        if _ver_tuple(tag) <= _ver_tuple(VERSION):
            return
        asset = next((a for a in rel.get("assets", [])
                      if a.get("name") == "StrataLink.exe"), None)
        if not asset:
            return
        log(f"update {VERSION} -> {tag}: downloading")
        exe = os.path.abspath(sys.executable)
        new = exe + ".new"
        req = urllib.request.Request(asset["browser_download_url"],
                                     headers={"User-Agent": f"StrataLink/{VERSION}"})
        with urllib.request.urlopen(req, timeout=120) as r, open(new, "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
        # Sanity: a real PyInstaller exe is several MB and starts with MZ.
        if os.path.getsize(new) < 1_000_000 or open(new, "rb").read(2) != b"MZ":
            os.remove(new); log("update aborted: bad download"); return
        old = exe + ".old"
        try:
            os.remove(old)
        except OSError:
            pass
        os.replace(exe, old)      # running exe can be renamed on Windows
        os.replace(new, exe)
        log(f"update {tag} installed, restarting")
        subprocess.Popen([exe] + sys.argv[1:], close_fds=True)
        os._exit(0)
    except Exception as e:
        log(f"update check skipped: {type(e).__name__}: {e}")

# ---------------------------------------------------------------- tray icon
def run_tray(server):
    """Quiet task-tray presence (pystray if bundled); no window, no console."""
    try:
        import pystray
        from PIL import Image, ImageDraw
    except Exception:
        return  # dev / no tray available: server alone is fine
    img = Image.new("RGBA", (64, 64), (11, 16, 32, 255))
    d = ImageDraw.Draw(img)
    d.ellipse([18, 14, 46, 42], fill=(251, 191, 36, 255))
    d.rectangle([4, 36, 60, 60], fill=(11, 16, 32, 255))

    def open_qr(icon, item):
        webbrowser.open(f"http://127.0.0.1:{PORT}/qr")

    def quit_app(icon, item):
        icon.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()

    icon = pystray.Icon("StrataLink", img, f"Strata Link v{VERSION}",
                        menu=pystray.Menu(
                            pystray.MenuItem("QRコードを表示", open_qr, default=True),
                            pystray.MenuItem("終了", quit_app)))
    threading.Thread(target=icon.run, daemon=True).start()

if __name__ == "__main__":
    # Clean up the previous exe left by a self-update.
    if getattr(sys, "frozen", False):
        try:
            os.remove(os.path.abspath(sys.executable) + ".old")
        except OSError:
            pass
    log(f"Strata Link v{VERSION} starting on port {PORT} "
        f"(pair code {CFG['pair_code']}, QR: http://127.0.0.1:{PORT}/qr)")
    server = None
    for _ in range(20):  # wait out the old process during update restart
        try:
            server = ThreadingHTTPServer(("0.0.0.0", PORT), H)
            break
        except OSError:
            time.sleep(0.5)
    if server is None:
        log("port already in use; another Strata Link is probably running")
        sys.exit(0)
    threading.Thread(target=check_for_update, daemon=True).start()
    run_tray(server)
    # No console window, no browser auto-open: tray icon only.
    server.serve_forever()
