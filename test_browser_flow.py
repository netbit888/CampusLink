# -*- coding: utf-8 -*-
"""本地模拟校园网门户，端到端验证 Edge CDP 自动填表登录。不碰外网，零费用。"""
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cdp_browser import browser_login

STATE = {"received": None, "auth_ok": False}
EXPECT_USER = "2023000000000001"
EXPECT_PASS = "demo-pass-123"

PORTAL_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>校园网认证</title></head>
<body>
<h2>校园网上网认证</h2>
<form id="f">
  <input name="userId" type="text" placeholder="账号">
  <input name="password" type="password" placeholder="密码">
  <select name="service">
    <option value="中国移动">中国移动</option>
    <option value="中国联通">中国联通</option>
    <option value="中国电信">中国电信</option>
  </select>
  <button type="button" id="loginBtn">登录</button>
</form>
<div id="msg"></div>
<script>
document.getElementById('loginBtn').onclick = function() {
  const body = new URLSearchParams({
    userId: document.querySelector('[name=userId]').value,
    password: document.querySelector('[name=password]').value,
    service: document.querySelector('[name=service]').value,
    queryString: location.search.slice(1)
  });
  fetch('/eportal/InterFace.do?method=login', {method:'POST', body: body})
    .then(r => r.json()).then(j => { document.getElementById('msg').textContent = j.message; });
};
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/eportal/redirect.jsp"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PORTAL_HTML.encode("utf-8"))
        else:
            self.send_response(302)
            self.send_header("Location", "/eportal/redirect.jsp?wlanuserip=10.1.2.3&wlanacname=TEST")
            self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8"))
        got = {k: v[0] for k, v in body.items()}
        STATE["received"] = got
        STATE["auth_ok"] = (got.get("userId") == EXPECT_USER and got.get("password") == EXPECT_PASS
                            and got.get("service") == "中国移动")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps({"result": "success" if STATE["auth_ok"] else "fail",
                                     "message": "认证成功" if STATE["auth_ok"] else "账号或密码错误"}).encode("utf-8"))


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    cfg = {"portal": f"http://127.0.0.1:{port}/", "user": EXPECT_USER,
           "password": EXPECT_PASS, "isp": "移动"}
    try:
        res = browser_login(cfg, log=print, online_check=lambda host: STATE["auth_ok"])
        print("RESULT:", res["ok"], res["message"])
        print("RECEIVED:", STATE["received"])
        assert res["ok"], "browser_login failed: " + str(res.get("detail"))
        assert STATE["received"] and STATE["received"]["userId"] == EXPECT_USER
        assert STATE["received"]["password"] == EXPECT_PASS
        assert STATE["received"]["service"] == "中国移动"

        # 再验证完整「一键登录」编排（把联网检查替换为本地模拟）
        import campus_login
        STATE["received"] = None
        STATE["auth_ok"] = False
        campus_login.is_online = lambda host="": STATE["auth_ok"]
        r2 = campus_login.do_login(cfg, log=print)
        assert r2.ok and STATE["received"] and STATE["received"]["service"] == "中国移动", r2
        print("E2E PASS (browser_login + do_login)")
    finally:
        import subprocess
        pid = res.get("pid")
        if pid:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        srv.shutdown()


if __name__ == "__main__":
    main()
