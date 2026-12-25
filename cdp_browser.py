# -*- coding: utf-8 -*-
"""用 Edge DevTools Protocol 驱动真实浏览器登录校园网门户。

比裸猜 HTTP 接口可靠：门户自己的 JS 负责加密、隐藏字段、Cookie、跳转，
我们只做「填账号密码 → 选移动 → 点登录」，并顺手抓下真实登录接口。
"""

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CampusNetLogin"
EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def find_edge() -> str:
    for p in EDGE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return ""


class WS:
    """最小 WebSocket 客户端（仅 CDP 用，纯标准库）。"""

    def __init__(self, url: str, timeout: float = 10.0):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = u.path + (("?" + u.query) if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket handshake closed")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("WebSocket handshake failed: " + head.decode("utf-8", "replace")[:200])
        self._buf = rest
        self._id = 0
        self.events = []

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("WebSocket closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, payload: bytes, opcode: int = 1):
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            head = bytes([0x80 | opcode, 0x80 | n])
        elif n < 65536:
            head = bytes([0x80 | opcode, 0x80 | 126]) + struct.pack("!H", n)
        else:
            head = bytes([0x80 | opcode, 0x80 | 127]) + struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(head + mask + masked)

    def _recv_frame(self):
        b0, b1 = self._read_exact(2)
        opcode = b0 & 0x0F
        masked = b1 & 0x80
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack("!H", self._read_exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", self._read_exact(8))[0]
        mask = self._read_exact(4) if masked else b""
        data = self._read_exact(n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return opcode, data

    def call(self, method: str, params: dict | None = None, timeout: float = 12.0) -> dict:
        self._id += 1
        cid = self._id
        self._send_frame(json.dumps({"id": cid, "method": method, "params": params or {}}).encode("utf-8"))
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.sock.settimeout(max(0.2, min(3.0, deadline - time.time())))
            try:
                opcode, data = self._recv_frame()
            except socket.timeout:
                continue
            if opcode == 9:
                self._send_frame(data, opcode=10)
                continue
            if opcode == 8:
                raise ConnectionError("CDP closed")
            if opcode != 1:
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)
        raise TimeoutError(f"CDP {method} timed out")

    def eval(self, expr: str, await_promise: bool = False, timeout: float = 12.0):
        r = self.call("Runtime.evaluate", {
            "expression": expr, "returnByValue": True,
            "awaitPromise": await_promise, "userGesture": True,
        }, timeout=timeout)
        if "exceptionDetails" in r:
            raise RuntimeError("JS error: " + json.dumps(r["exceptionDetails"], ensure_ascii=False)[:400])
        return r.get("result", {}).get("value")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def _kill_tree(pid: int):
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
    except Exception:
        pass


def _get_browser_ws(port: int) -> str:
    for _ in range(40):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.0) as r:
                return json.loads(r.read().decode("utf-8"))["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.25)
    raise TimeoutError("Edge 调试端口未就绪")


AUTOFILL_JS = r"""(cfg => {
  const norm = s => (s || '').toLowerCase().replace(/[\s_\-]/g, '');
  const visible = el => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.display !== 'none' && st.visibility !== 'hidden';
  };
  const setVal = (el, v) => {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value') && Object.getOwnPropertyDescriptor(proto, 'value').set;
    if (setter) setter.call(el, v); else el.value = v;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    el.dispatchEvent(new Event('blur', {bubbles: true}));
  };
  const inputs = [...document.querySelectorAll('input')].filter(visible);
  const userKeys = ['user', 'account', 'userid', 'loginname', 'username', 'ddddd', 'zh', '学号', '账号', '用户名', '卡号'];
  const passKeys = ['pass', 'pwd', 'upass', '密码'];
  let u = inputs.find(i => !['password','hidden','submit','button','checkbox','radio'].includes((i.type||'').toLowerCase())
      && userKeys.some(k => norm(i.name + i.id + i.placeholder).includes(norm(k))));
  if (!u) u = inputs.find(i => (i.type || 'text').toLowerCase() === 'text');
  let p = inputs.find(i => (i.type || '').toLowerCase() === 'password');

  let ispDone = '';
  for (const sel of document.querySelectorAll('select')) {
    if (!visible(sel)) continue;
    const opt = [...sel.options].find(o => (o.text || '').includes(cfg.isp) || norm(o.value).includes('cmcc'));
    if (opt) {
      sel.value = opt.value;
      sel.dispatchEvent(new Event('change', {bubbles: true}));
      ispDone = opt.text.trim();
      break;
    }
  }
  if (!ispDone) {
    for (const el of document.querySelectorAll('input[type=radio],input[type=checkbox],label,a,li,span,button')) {
      const txt = (el.innerText || el.value || '').trim();
      if (txt.includes(cfg.isp) && txt.length <= 12) { el.click(); ispDone = txt; break; }
    }
  }
  if (u) setVal(u, cfg.user);
  if (p) setVal(p, cfg.password);

  const btnKeys = ['登录', '登陆', '认证', '提交', 'login', 'submit', '确认'];
  let btn = [...document.querySelectorAll('button,input[type=submit],a')].filter(visible)
      .find(b => btnKeys.some(k => norm((b.innerText || b.value || '')).includes(norm(k))));
  if (btn) btn.click();
  // 部分门户（如 Dr.COM）会覆盖全局 JSON，不能用 JSON.stringify
  const esc = s => String(s == null ? '' : s).replace(/\\/g,'\\\\').replace(/"/g,'\\"').replace(/[\r\n]/g,' ');
  return '{"url":"' + esc(location.href) + '","title":"' + esc(document.title)
    + '","userField":"' + esc(u ? (u.name || u.id || u.placeholder) : '') + '"'
    + ',"passField":"' + esc(p ? (p.name || p.id || p.placeholder) : '') + '"'
    + ',"isp":"' + esc(ispDone) + '"'
    + ',"btn":"' + esc(btn ? (btn.innerText || btn.value || '').trim() : '') + '"'
    + ',"inputs":"' + esc(inputs.map(i => (i.type||'') + ':' + (i.name||i.id||'')).join(',')) + '"'
    + ',"text":"' + esc((document.body ? document.body.innerText : '').slice(0, 800)) + '"}';
})"""


PAGE_INFO_JS = ("location.href + ' | ' + document.title + ' | ' + "
                "(document.body ? document.body.innerText : '').slice(0, 800)")


def browser_login(cfg: dict, log=print, online_check=None) -> dict:
    """启动 Edge 自动填表并提交。返回 dict(ok, message, detail)。"""
    edge = find_edge()
    if not edge:
        return {"ok": False, "message": "未找到 Edge 浏览器", "detail": ""}
    portal = cfg.get("portal", "http://192.168.1.100:8080/").strip()
    if not portal.startswith("http"):
        portal = "http://" + portal
    host = urllib.parse.urlparse(portal).hostname or ""

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = APP_DIR / "edge_profiles"
    base.mkdir(parents=True, exist_ok=True)
    # 旧 profile 可能残留锁，导致新 Edge 实例不监听调试端口；每次用独立目录
    try:
        old = sorted(base.glob("p*"), key=lambda p: p.stat().st_mtime)
        for d in old[:-2]:
            shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass
    profile = base / f"p{int(time.time() * 1000)}_{os.getpid()}"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [edge, f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
           "--no-first-run", "--no-default-browser-check", "--disable-sync",
           "--disable-features=Translate,msEdgeSplitScreen", "--new-window", "about:blank"]
    log(f"启动 Edge 自动化登录 (port={port}) ...")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws = None
    bws = None
    try:
        bws = WS(_get_browser_ws(port), timeout=15.0)
        tid = bws.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        ws = WS(f"ws://127.0.0.1:{port}/devtools/page/{tid}", timeout=15.0)
        bws.close()
        bws = None
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Network.enable")
        ws.call("Page.navigate", {"url": portal})

        # 等登录页出现密码框（最多 15 秒）
        ready = False
        for _ in range(60):
            time.sleep(0.25)
            try:
                has_pwd = ws.eval("!!document.querySelector('input[type=password]') && document.readyState !== 'loading'")
            except Exception:
                continue
            if has_pwd:
                ready = True
                break
        if not ready:
            info = ws.eval(PAGE_INFO_JS)
            return {"ok": False, "message": "门户页未出现密码输入框",
                    "detail": str(info), "pid": proc.pid}

        payload = json.dumps({"user": cfg.get("user", ""), "password": cfg.get("password", ""),
                              "isp": cfg.get("isp", "移动")}, ensure_ascii=False)
        report = ws.eval(AUTOFILL_JS + f"({payload})", timeout=15.0)
        log("浏览器填表结果: " + str(report)[:600])
        time.sleep(4.0)

        # 抓真实登录请求，方便后续精确适配
        apis = []
        for ev in ws.events:
            if ev.get("method") == "Network.responseReceived":
                resp = ev.get("params", {}).get("response", {})
                if resp.get("requestMethod") == "POST" or any(k in (resp.get("url") or "").lower()
                                                               for k in ("login", "auth", "interface.do")):
                    apis.append({"url": resp.get("url"), "status": resp.get("status"),
                                 "requestId": ev["params"].get("requestId")})
        api_detail = ""
        for a in apis[-3:]:
            try:
                body = ws.call("Network.getResponseBody", {"requestId": a["requestId"]}, timeout=3.0)
                api_detail += f"\n[{a['status']}] {a['url']}\n{str(body.get('body', ''))[:400]}"
            except Exception:
                api_detail += f"\n[{a['status']}] {a['url']}"
        if api_detail:
            write_api_dump(api_detail)

        text = ws.eval(PAGE_INFO_JS)
        host_now = urllib.parse.urlparse(portal).hostname or ""
        online = online_check(host_now) if online_check else False
        if online:
            log("浏览器提交后联网复查通过。")
            try:
                ws.call("Browser.close", timeout=3.0)
            except Exception:
                pass
            return {"ok": True, "message": "登录成功", "detail": str(text), "pid": proc.pid}
        return {"ok": False, "message": "提交后仍未联网（可能需验证码或门户协议特殊）",
                "detail": str(text) + api_detail, "pid": proc.pid}
    except Exception as e:
        log(f"浏览器自动化异常: {type(e).__name__}: {e}")
        return {"ok": False, "message": f"浏览器自动化失败: {type(e).__name__}: {e}",
                "detail": "", "pid": proc.pid}
    finally:
        if ws:
            ws.close()
        if bws:
            bws.close()


def write_api_dump(text: str):
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        (APP_DIR / "portal_api.txt").write_text(text, encoding="utf-8")
    except Exception:
        pass
