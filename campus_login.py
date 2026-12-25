# -*- coding: utf-8 -*-
"""捷连校园 CampusLink —— 校园网一键认证助手（核心逻辑，纯标准库）。

登录流程：
  1. 探测是否已联网（精确校验探测站内容，防门户劫持误判）
  2. 发现真实认证页（跟随 302 / JS 跳转，自动纠正门户地址）
  3. 自动识别门户类型：Dr.COM 专用协议 → Edge 自动填表 → 通用 eportal / HTML 表单
  4. 复查联网状态，回显服务器原始结果
  5. 都失败时提供「打开门户」兜底，并支持导出诊断文件

用法：
  campus_login.py             启动桌面窗口
  campus_login.py --minimized 启动并最小化到托盘（开机自启用）
  campus_login.py --cli       命令行登录（打印过程）
  campus_login.py --status    只查当前是否在线
  campus_login.py --version   版本号
  campus_login.py --selftest  离线自检（不碰网络）
"""

import base64
import ctypes
import json
import os
import re
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

try:
    from cdp_browser import browser_login
except ImportError:
    browser_login = None

APP_NAME = "捷连校园"
APP_NAME_EN = "CampusLink"
APP_VERSION = "1.0.0"
APP_TAGLINE = "CampusLink · 校园网一键认证助手"

_APPDATA_BASE = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
APP_DIR = _APPDATA_BASE / "CampusLink"
LEGACY_APP_DIR = _APPDATA_BASE / "CampusNetLogin"
CONFIG_PATH = APP_DIR / "config.json"
LEGACY_CONFIG_PATH = LEGACY_APP_DIR / "config.json"
LOG_PATH = APP_DIR / "login.log"
LOG_MAX_BYTES = 2_000_000
MUTEX_NAME = "CampusLink_SingleInstance"
AUTOSTART_NAME = "CampusLink"
LEGACY_AUTOSTART_NAME = "校园网一键登录"

DEFAULT_CONFIG = {
    "portal": "",
    "user": "",
    "password": "",
    "isp": "移动",
    "service_override": "",
    "auto_reconnect": True,
    "auto_start": False,
    "start_minimized": False,
    "close_hint_shown": False,
}

ISP_KEYWORDS = {
    "移动": ("移动", "cmcc", "mobile", "china mobile"),
    "联通": ("联通", "unicom", "china unicom"),
    "电信": ("电信", "telecom", "china telecom"),
    "校园网": ("校园", "campus", "默认", "default"),
}

ISP_FALLBACK = {
    "移动": ("中国移动", "移动", "cmcc", "CMCC", "中国移动CMCC", "2"),
    "联通": ("中国联通", "联通", "unicom", "UNICOM", "3"),
    "电信": ("中国电信", "电信", "telecom", "TELECOM", "1"),
    "校园网": ("校园网", "default", "0"),
}

CHECK_URLS = (
    "http://detectportal.firefox.com/success.txt",
    "http://www.baidu.com",
    "http://connectivitycheck.gstatic.com/generate_204",
)

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/json,*/*;q=0.8",
}

# ---------------------------------------------------------------------------
# 凭据加密：Windows DPAPI，按当前用户加密，别人拷走 config.json 也解不开
# ---------------------------------------------------------------------------
if sys.platform == "win32":
    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32),
                    ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32_dp = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_wchar_p,
                                          ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_uint32,
                                          ctypes.POINTER(DATA_BLOB)]
    _crypt32.CryptProtectData.restype = ctypes.c_int
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                                            ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                                            ctypes.c_void_p, ctypes.c_uint32,
                                            ctypes.POINTER(DATA_BLOB)]
    _crypt32.CryptUnprotectData.restype = ctypes.c_int

    def _dpapi_protect(text: str) -> str:
        raw = text.encode("utf-8")
        src = DATA_BLOB(len(raw), (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw))
        dst = DATA_BLOB()
        if not _crypt32.CryptProtectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
            raise OSError("CryptProtectData failed")
        try:
            out = ctypes.string_at(dst.pbData, dst.cbData)
        finally:
            _kernel32_dp.LocalFree(dst.pbData)
        return "dpapi:" + base64.b64encode(out).decode("ascii")

    def _dpapi_unprotect(blob: str) -> str:
        raw = base64.b64decode(blob[len("dpapi:"):])
        src = DATA_BLOB(len(raw), (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw))
        dst = DATA_BLOB()
        if not _crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
            raise OSError("CryptUnprotectData failed")
        try:
            return ctypes.string_at(dst.pbData, dst.cbData).decode("utf-8")
        finally:
            _kernel32_dp.LocalFree(dst.pbData)
else:
    def _dpapi_protect(text: str) -> str:
        return "plain:" + base64.b64encode(text.encode("utf-8")).decode("ascii")

    def _dpapi_unprotect(blob: str) -> str:
        return base64.b64decode(blob.split(":", 1)[-1]).decode("utf-8")


def resource_path(rel: str) -> Path:
    """资源文件定位：源码运行为项目目录，PyInstaller 打包后为解包目录。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return Path(__file__).resolve().parent / rel


def credentials_ready(cfg: dict) -> bool:
    """账号和密码都填了才允许发起认证。"""
    return bool(str(cfg.get("user", "")).strip()) and bool(str(cfg.get("password", "")))


def _decode_password(pw) -> str:
    if isinstance(pw, str) and (pw.startswith("dpapi:") or pw.startswith("plain:")):
        try:
            return _dpapi_unprotect(pw)
        except Exception:
            return ""
    return pw if isinstance(pw, str) else ""


def load_config() -> dict:
    """读取配置；首次启动自动迁移旧版（CampusNetLogin）的配置。"""
    cfg = dict(DEFAULT_CONFIG)
    data = None
    target = CONFIG_PATH
    if CONFIG_PATH.exists():
        target = CONFIG_PATH
    elif LEGACY_CONFIG_PATH.exists():
        target = LEGACY_CONFIG_PATH
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            data = None
    if not isinstance(data, dict):
        return cfg
    for key in cfg:
        if key in data:
            cfg[key] = data[key]
    cfg["password"] = _decode_password(cfg.get("password", ""))
    if target == LEGACY_CONFIG_PATH:
        try:
            save_config(cfg)  # 迁到新目录，旧文件保留不删
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    out = dict(cfg)
    try:
        out["password"] = _dpapi_protect(str(cfg.get("password", "")))
    except Exception:
        out["password"] = "plain:" + base64.b64encode(str(cfg.get("password", "")).encode("utf-8")).decode("ascii")
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)


def write_log(msg: str) -> None:
    """追加写日志，超过 2MB 自动轮转到 login.log.old。"""
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        try:
            if LOG_PATH.exists() and LOG_PATH.stat().st_size > LOG_MAX_BYTES:
                os.replace(LOG_PATH, LOG_PATH.with_suffix(".log.old"))
        except Exception:
            pass
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# HTTP 工具
# ---------------------------------------------------------------------------
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_request(url: str, data: dict | bytes | None = None, timeout: float = 6.0,
                 follow: bool = True, referer: str | None = None):
    """返回 (final_url, status, headers, body_text)。"""
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    body = None
    if isinstance(data, dict):
        body = urllib.parse.urlencode(data, encoding="utf-8").encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
    elif isinstance(data, bytes):
        body = data
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        resp = opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        resp = e  # 302 / 4xx 也带响应头和内容，交给上层判断
    final_url = resp.geturl()
    raw = resp.read(2_000_000)
    hdrs = dict(resp.headers.items())
    status = resp.status
    resp.close()
    charset = "utf-8"
    ct = hdrs.get("Content-Type", "")
    m = re.search(r"charset\s*=\s*([\w-]+)", ct, re.I)
    if m:
        charset = m.group(1)
    try:
        text = raw.decode(charset, errors="replace")
    except LookupError:
        text = raw.decode("utf-8", errors="replace")
    return final_url, status, hdrs, text


def is_online(portal_host: str = "") -> bool:
    """严格判断是否真能上网：必须命中探测站点的精确内容，杜绝门户 200 劫持误判。"""
    checks = (
        ("detectportal.firefox.com", lambda u, s, t: s == 200 and t.strip() == "success"),
        ("connectivitycheck.gstatic.com", lambda u, s, t: s == 204),
        ("www.baidu.com", lambda u, s, t: s == 200 and "<title>百度一下" in t),
    )
    for host_expect, ok_fn in checks:
        url = "http://" + host_expect + ("/success.txt" if "firefox" in host_expect else
                                         "/generate_204" if "gstatic" in host_expect else "")
        try:
            final_url, status, _, text = http_request(url, timeout=3.5, follow=True)
        except Exception:
            continue
        host = urllib.parse.urlparse(final_url).hostname or ""
        if portal_host and host == portal_host:
            continue
        if host != host_expect:
            continue  # 被重定向到认证页
        if ok_fn(final_url, status, text):
            return True
    return False


# ---------------------------------------------------------------------------
# 门户页面解析
# ---------------------------------------------------------------------------
class FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.selects = []
        self._form = None
        self._select = None
        self._option = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        name = (a.get("name") or a.get("id") or "").lower()
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": a.get("method", "post").lower(),
                          "inputs": [], "selects": []}
            self.forms.append(self._form)
        elif tag == "input" and self._form is not None:
            self._form["inputs"].append({"name": a.get("name", ""), "type": (a.get("type") or "text").lower(),
                                         "value": a.get("value", "")})
        elif tag == "select":
            self._select = {"name": name, "options": []}
            self.selects.append(self._select)
            if self._form is not None:
                self._form["selects"].append(self._select)
        elif tag == "option" and self._select is not None:
            self._option = {"value": a.get("value", ""), "text": ""}
            self._select["options"].append(self._option)

    def handle_data(self, data):
        if self._option is not None:
            self._option["text"] += data

    def handle_endtag(self, tag):
        if tag == "option":
            self._option = None
        elif tag == "select":
            self._select = None
        elif tag == "form":
            self._form = None


def extract_query_string(url: str, html: str) -> str:
    """锐捷/Dr.COM 的 queryString 来自 302 跳转 URL 的 query 部分。"""
    parsed = urllib.parse.urlparse(url)
    if parsed.query and any(k in parsed.query.lower() for k in ("wlanuserip", "nasip", "wlanacname", "ssid")):
        return parsed.query
    m = re.search(r'name=["\']queryString["\'][^>]*value=["\']([^"\']*)["\']', html, re.I)
    if m:
        return m.group(1)
    m = re.search(r'queryString\s*[:=]\s*["\']([^"\']+)["\']', html, re.I)
    if m:
        return m.group(1)
    return parsed.query


def extract_services(html: str) -> list[str]:
    """从下拉框或 JS 数组里抽运营商服务名，去重保序。"""
    found = []
    parser = FormParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    for sel in parser.selects:
        if any(k in sel["name"] for k in ("service", "isp", "operator", "carrier")):
            for op in sel["options"]:
                v = (op["value"] or op["text"]).strip()
                if v and v not in found:
                    found.append(v)
    # JS: {"name":"中国移动","value":"中国移动"} / "中国移动" / option value=
    for m in re.finditer(r'["\'](?:name|value|serviceName|text)["\']\s*:\s*["\']([^"\']{2,40})["\']', html):
        v = m.group(1).strip()
        if any(k in v for k in ("移动", "联通", "电信", "cmcc", "unicom", "telecom")) and v not in found:
            found.append(v)
    for m in re.finditer(r'<option[^>]*value=["\']([^"\']+)["\'][^>]*>([^<]*)</option>', html, re.I):
        for v in (m.group(1).strip(), m.group(2).strip()):
            if any(k in v.lower() for k in ("移动", "联通", "电信", "cmcc", "unicom", "telecom")) and v and v not in found:
                found.append(v)
    return found[:20]


def match_service(services: list[str], isp: str, override: str = "") -> list[str]:
    """返回按优先级排序的候选 service 值。"""
    out = []
    if override:
        out.append(override)
    keys = ISP_KEYWORDS.get(isp, (isp,))
    for key in keys:
        for s in services:
            if key in s.lower() and s not in out:
                out.append(s)
    for s in ISP_FALLBACK.get(isp, (isp,)):
        if s not in out:
            out.append(s)
    return out[:6]


def detect_portal(html: str, final_url: str) -> str:
    low = (html + " " + final_url).lower()
    if "eportal" in low or "interface.do?method=login" in low or "querystring" in low:
        return "eportal"
    if "<form" in low and ("password" in low or "passwd" in low):
        return "form"
    return "unknown"


def parse_eportal_result(text: str) -> dict:
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict):
            return {"ok": str(obj.get("result", "")).lower() in ("success", "succeed", "ok", "1", "true"),
                    "message": str(obj.get("message") or obj.get("msg") or ""),
                    "raw": text[:600]}
    except Exception:
        pass
    low = text.lower()
    ok = ("success" in low and "fail" not in low) or "登录成功" in text
    return {"ok": ok, "message": text.strip()[:300], "raw": text[:600]}


def guess_field(inputs: list[dict], candidates: tuple[str, ...]) -> str:
    for key in candidates:
        for inp in inputs:
            if (inp["name"] or "").lower() == key and inp["type"] not in ("submit", "button", "hidden"):
                return inp["name"]
    for key in candidates:
        for inp in inputs:
            if key in (inp["name"] or "").lower() and inp["type"] not in ("submit", "button"):
                return inp["name"]
    return ""


# ---------------------------------------------------------------------------
# 登录主流程
# ---------------------------------------------------------------------------
class LoginResult:
    def __init__(self, ok: bool, message: str, detail: str = "", portal_openable: bool = True):
        self.ok = ok
        self.message = message
        self.detail = detail
        self.portal_openable = portal_openable

    def __str__(self):
        return f"{'OK' if self.ok else 'FAIL'} | {self.message}" + (f"\n{self.detail}" if self.detail else "")


JS_REDIRECT_RE = re.compile(
    r'(?:location\.href|location\.replace|window\.location(?:\.href)?)\s*=\s*["\']([^"\']+)["\']', re.I)


def probe_portal(portal: str, log=print) -> dict:
    """跟随 302 与 JS 跳转，拿到最终登录页和 queryString。"""
    chain = []
    seen = set()
    url = portal
    for _ in range(5):
        if url in seen:
            break
        seen.add(url)
        try:
            final_url, status, hdrs, html = http_request(url, timeout=7.0, follow=False)
        except Exception as e:
            return {"url": url, "status": 0, "html": "", "chain": chain + [f"ERR {type(e).__name__}: {e}"]}
        chain.append(f"{status} {final_url}")
        if status in (301, 302, 303, 307, 308) and hdrs.get("Location"):
            url = urllib.parse.urljoin(final_url, hdrs["Location"])
            chain.append(f"  -> {url}")
            continue
        if status < 400:
            m = JS_REDIRECT_RE.search(html)
            if m:
                nxt = urllib.parse.urljoin(final_url, m.group(1).replace("&amp;", "&"))
                if nxt not in seen:
                    chain.append(f"  JS -> {nxt}")
                    url = nxt
                    continue
        return {"url": final_url, "status": status, "html": html, "chain": chain}
    return {"url": url, "status": 0, "html": "", "chain": chain}


def dump_portal(cfg: dict, log=print) -> Path:
    """导出门户探测结果，供无法自动登录时人工/后续适配。"""
    portal = cfg.get("portal", DEFAULT_CONFIG["portal"]).strip()
    if not portal.startswith("http"):
        portal = "http://" + portal
    portal = portal.rstrip("/") + "/"
    info = probe_portal(portal, log=log)
    html = info["html"]
    kind = detect_portal(html, info["url"])
    qs = extract_query_string(info["url"], html)
    services = extract_services(html)
    if kind == "eportal" and not services:
        try:
            _, _, _, stext = http_request(portal + "eportal/InterFace.do?method=getServices", timeout=5.0)
            services = extract_services(stext)
        except Exception:
            stext = ""
    else:
        stext = ""
    lines = [
        f"portal: {portal}",
        f"final_url: {info['url']}",
        f"status: {info['status']}",
        "chain:",
        *("  " + c for c in info["chain"]),
        f"detected: {kind}",
        f"queryString: {qs}",
        f"services: {services}",
        f"isp_candidates: {match_service(services, cfg.get('isp', '移动'), cfg.get('service_override', ''))}",
        "--- login page HTML (first 20000 chars) ---",
        html[:20000],
    ]
    if stext:
        lines += ["--- getServices response ---", stext[:5000]]
    APP_DIR.mkdir(parents=True, exist_ok=True)
    out = APP_DIR / "portal_dump.txt"
    out.write_text("\n".join(lines), encoding="utf-8")
    log(f"诊断文件已写出: {out}")
    log(f"类型={kind} | 服务={services or '未解析到'} | queryString={'有' if qs else '无'}")
    return out


ISP_DRCOM_SUFFIX = {"移动": "@cmcc", "联通": "@unicom", "电信": "@telecom", "校园网": ""}
DRCOM_ERRORS = {
    1: "上网时长/流量已到上限", 2: "账号已停机或欠费", 3: "账号费用超支",
    4: "不允许 Radius 登录", 17: "账号不存在", 18: "密码错误", 19: "密码错误",
    27: "用户名或密码错误", 28: "用户验证失败", 29: "登录人数超过限制",
    30: "登录超过人数限制", 31: "上课时间不允许上网", 36: "运营商账号密码错误",
    37: "运营商账号在线", 45: "运营商账号在线", 46: "运营商账号状态异常（欠费等）",
    47: "运营商账号刚下线", 512: "该账号已在线，无需重复登录",
}


def _header(hdrs: dict, name: str) -> str:
    for k, v in hdrs.items():
        if k.lower() == name.lower():
            return v
    return ""


def local_ip_of(target: str = "172.16.2.100") -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((target, 80))
        return s.getsockname()[0]
    except Exception:
        return ""
    finally:
        s.close()


def discover_portal(log=print) -> str:
    """未登录时访问外网，捕获校园网强制跳转的真实认证地址。"""
    for url in ("http://www.baidu.com", "http://detectportal.firefox.com/success.txt"):
        try:
            final_url, status, hdrs, _ = http_request(url, timeout=4.0, follow=False)
            loc = _header(hdrs, "Location")
            cand = urllib.parse.urljoin(final_url, loc) if loc else ""
            if cand and any(k in cand.lower() for k in ("wlanuserip=", "a70.htm", "a30.htm", "eportal")):
                log(f"自动发现认证页: {cand}")
                return cand
        except Exception:
            continue
    return ""


def drcom_login(cfg: dict, log=print) -> LoginResult:
    """华东交大 Dr.COM（城市热点）专用认证，对齐门户 a41.js 的 eeObj.login_portal()。"""
    portal = (cfg.get("portal") or DEFAULT_CONFIG["portal"]).strip()
    if not portal.startswith("http"):
        portal = "http://" + portal
    p = urllib.parse.urlparse(portal)
    host = p.hostname or "172.16.2.100"
    q = urllib.parse.parse_qs(p.query)
    wlanuserip = q.get("wlanuserip", [local_ip_of(host)])[0]
    wlanacip = q.get("wlanacip", ["172.16.1.2"])[0]
    wlanacname = q.get("wlanacname", ["ecjtu_nic_ME60"])[0]
    user = cfg.get("user", "").strip()
    suffix = ISP_DRCOM_SUFFIX.get(cfg.get("isp", "移动"), "")
    ddddd = ",0," + user + suffix
    params = {
        "c": "ACSetting", "a": "Login", "protocol": "http:", "hostname": host,
        "port": str(p.port or 80), "iTermType": "1", "wlanuserip": wlanuserip,
        "wlanacip": wlanacip, "wlanacname": wlanacname, "mac": "",
        "ip": wlanuserip, "redirect": "", "session": "",
        "enAdvert": "0", "queryACIP": "0", "loginMethod": "1",
    }
    api = f"http://{host}:801/eportal/?" + urllib.parse.urlencode(params)
    payload = {
        "DDDDD": ddddd, "upass": cfg.get("password", ""),
        "R1": "0", "R2": "0", "R3": "0", "R6": "0", "para": "00", "0MKKey": "123456",
        "buttonClicked": "", "redirect_url": "", "err_flag": "",
        "username": "", "password": "", "user": "", "cmd": "", "Login": "",
    }
    log(f"Dr.COM 提交认证 ({ddddd}) ...")
    try:
        final_url, status, hdrs, body = http_request(api, data=payload, timeout=8.0,
                                                      follow=False, referer=portal)
    except Exception as e:
        return LoginResult(False, "连不上认证服务器", f"{type(e).__name__}: {e}")
    loc = _header(hdrs, "Location")
    ret = re.search(r"RetCode=([^&]+)", loc or "")
    if ret:
        code = ret.group(1).strip()
        msg = DRCOM_ERRORS.get(int(code), f"门户返回码 {code}") if code.isdigit() else f"门户返回 {code}"
        log(f"门户返回: {msg} (RetCode={code})")
        if code == "512" or is_online(host):
            return LoginResult(True, "已在线，无需重复登录", msg)
        return LoginResult(False, msg, f"RetCode={code} | {loc}")
    if is_online(host):
        return LoginResult(True, "登录成功（Dr.COM）")
    text = re.sub(r"<[^>]+>", " ", body)
    text = re.sub(r"\s+", " ", text).strip()[:220]
    return LoginResult(False, text or "认证未成功", f"HTTP {status} | {final_url}")


def is_drcom_portal(cfg: dict, log=print) -> bool:
    portal = (cfg.get("portal") or "").lower()
    if "a70.htm" in portal or "a30.htm" in portal or "172.16.2.100" in portal:
        return True
    info = probe_portal(portal, log=log)
    low = info["html"].lower()
    return ("drcomserver" in low or "dr.com" in low or "isp_select" in low
            or "eportal/extern/" in low)


def browser_fallback(cfg: dict, log=print, reason: str = "") -> LoginResult:
    """原生接口失败后，用 Edge 跑门户自己的 JS 填表登录。"""
    if browser_login is None:
        return LoginResult(False, reason or "登录失败", "缺少浏览器登录组件（cdp_browser），无法启动浏览器登录。")
    if not credentials_ready(cfg):
        return LoginResult(False, "请先填写账号和密码", "在窗口中填写账号、密码并点击「保存设置」。")
    log(f"原生方式未成功（{reason}），改用 Edge 浏览器自动填表...")
    res = browser_login(cfg, log=log, online_check=is_online)
    if res.get("ok"):
        return LoginResult(True, "登录成功（浏览器）", res.get("detail", ""))
    return LoginResult(False, res.get("message") or reason or "登录失败",
                       (res.get("detail", "") + "\n浏览器窗口已保留在桌面，可手动补充验证码后完成登录。"
                        + "\n若仍失败，点击「诊断」导出诊断文件用于排查。").strip())


def do_login(cfg: dict, log=print) -> LoginResult:
    """一键登录：发现真实门户 → Dr.COM 专用协议 → Edge 自动填表 → 通用原生接口。"""
    if not credentials_ready(cfg):
        log("未配置账号或密码，已取消登录。")
        return LoginResult(False, "请先填写账号和密码", "在窗口中填写账号、密码，点击「保存设置」后再登录。")
    portal = (cfg.get("portal") or "").strip()
    host = urllib.parse.urlparse(portal if portal.startswith("http") else "http://" + portal).hostname or ""
    if is_online(host):
        log("当前已经联网，无需重复登录。")
        return LoginResult(True, "已在线，无需登录")

    # 未登录时访问外网会被重定向到真实认证页，自动纠正门户地址
    discovered = discover_portal(log=log)
    if discovered:
        cfg["portal"] = discovered
        save_config(cfg)
        host = urllib.parse.urlparse(discovered).hostname or host
        log(f"已更新门户地址: {discovered}")

    if not (cfg.get("portal") or "").strip():
        log("未发现认证门户地址。")
        return LoginResult(False, "未发现校园网认证门户",
                           "请确认已连接校园网 Wi-Fi 或有线网络；如仍未识别，可在「门户」一栏填写认证页地址。")

    # 华东交大 Dr.COM：准确提交 ,0,学号@cmcc 到 :801/eportal/
    try:
        if is_drcom_portal(cfg, log=log):
            r = drcom_login(cfg, log=log)
            if r.ok:
                return r
            log(f"Dr.COM 认证未通过: {r.message}，转浏览器自动填表...")
        else:
            dr_msg = ""
    except Exception as e:
        log(f"Dr.COM 探测异常: {type(e).__name__}: {e}")

    if browser_login is not None:
        r = browser_login(cfg, log=log, online_check=is_online)
        if r.get("ok"):
            return LoginResult(True, "登录成功（浏览器）", r.get("detail", ""))
        log("浏览器方式未通过，尝试通用原生接口...")
        nr = native_login(cfg, log=log, skip_online_check=True)
        if nr.ok:
            return nr
        detail = (str(r.get("detail", "")) + "\n--- 原生探测 ---\n" + (nr.detail or nr.message)).strip()
        return LoginResult(False, r.get("message") or nr.message,
                           detail + "\n浏览器窗口已保留在桌面，可手动补充验证码后完成登录。"
                                    "\n若仍失败，点击「诊断」导出诊断文件用于排查。")
    return native_login(cfg, log=log)


def native_login(cfg: dict, log=print, skip_online_check: bool = False) -> LoginResult:
    portal = cfg.get("portal", DEFAULT_CONFIG["portal"]).strip()
    user = cfg.get("user", "").strip()
    password = cfg.get("password", "")
    isp = cfg.get("isp", "移动")
    override = cfg.get("service_override", "").strip()
    if not portal.startswith("http"):
        portal = "http://" + portal
    portal = portal.rstrip("/") + "/"
    host = urllib.parse.urlparse(portal).hostname or ""

    if not skip_online_check:
        log("检查当前网络状态...")
        if is_online(host):
            log("当前已经联网，无需重复登录。")
            return LoginResult(True, "已在线，无需登录")

    log(f"探测门户 {portal} ...")
    info = probe_portal(portal, log=log)
    final_url, status, html = info["url"], info["status"], info["html"]
    for step in info["chain"]:
        log(step)
    if status == 0:
        return LoginResult(False, "连不上门户", info["chain"][-1] + "\n请确认已连接校园网且门户地址正确。")
    if status >= 400:
        return LoginResult(False, f"门户返回 HTTP {status}", "确认已连上校园网 Wi-Fi/网线后再试。")

    kind = detect_portal(html, final_url)
    qs = extract_query_string(final_url, html)
    services = extract_services(html)
    log(f"门户类型: {kind} | 运营商候选: {services or '未解析到'} | queryString: {'有' if qs else '无'}")

    # 尝试从 eportal 服务接口补服务列表
    if kind == "eportal" and not services:
        try:
            svc_url = portal + "eportal/InterFace.do?method=getServices"
            if qs:
                svc_url += "&" + qs
            _, _, _, stext = http_request(svc_url, timeout=5.0, referer=final_url)
            services = extract_services(stext) or [s for s in re.findall(r'[\u4e00-\u9fa5A-Za-z0-9]{2,20}', stext)
                                                   if any(k in s for k in ("移动", "联通", "电信"))]
        except Exception:
            pass

    candidates = match_service(services, isp, override)
    log(f"按「{isp}」匹配服务: {candidates}")

    if kind == "eportal":
        import hashlib
        api = portal + "eportal/InterFace.do?method=login"
        last = ""
        # 先明文试，全失败后再试 MD5 加密（部分 Dr.COM 门户要求 passwordEncrypt=true）
        attempts = [(svc, password, "false") for svc in candidates]
        attempts += [(svc, hashlib.md5(password.encode("utf-8")).hexdigest(), "true")
                     for svc in candidates]
        for svc, pwd_val, encrypt in attempts:
            payload = {
                "userId": user,
                "password": pwd_val,
                "service": svc,
                "queryString": qs,
                "operatorPwd": "",
                "operatorUserId": "",
                "validcode": "",
                "passwordEncrypt": encrypt,
            }
            log(f"提交登录 (service={svc}, encrypt={encrypt}) ...")
            try:
                _, _, _, resp = http_request(api, data=payload, timeout=8.0, referer=final_url)
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
                log(f"请求失败: {last}")
                continue
            parsed = parse_eportal_result(resp)
            log(f"门户返回: {parsed['message'] or parsed['raw'][:200]}")
            if parsed["ok"] or "已在线" in parsed["message"] or "已经在线" in parsed["message"]:
                if is_online(host):
                    log("联网复查通过。")
                    return LoginResult(True, f"登录成功（{svc}）", parsed["message"])
                time.sleep(1.5)
                if is_online(host):
                    return LoginResult(True, f"登录成功（{svc}）", parsed["message"])
                last = "门户返回成功，但外网仍不通"
                continue
            last = parsed["message"] or parsed["raw"][:200]
            if "验证码" in last or "validcode" in last.lower():
                break
        return LoginResult(False, last or "登录失败", "可点「浏览器登录」或「打开门户」手动登录。")

    if kind == "form":
        parser = FormParser()
        try:
            parser.feed(html)
        except Exception:
            pass
        form = None
        for f in parser.forms:
            if any("pass" in (i["name"] or "").lower() for i in f["inputs"]):
                form = f
                break
        if form is None:
            return LoginResult(False, "未找到登录表单", "请在打开的门户页面里手动登录。")
        action = urllib.parse.urljoin(final_url, form["action"] or final_url)
        ufield = guess_field(form["inputs"], ("username", "user", "userid", "account", "loginname", "zh"))
        pfield = guess_field(form["inputs"], ("password", "passwd", "pwd", "userpassword"))
        sfield = ""
        for inp in form["inputs"]:
            n = (inp["name"] or "").lower()
            if any(k in n for k in ("service", "isp", "operator", "carrier")):
                sfield = inp["name"]
                break
        if not ufield or not pfield:
            return LoginResult(False, "表单字段名无法识别", "请在打开的门户页面里手动登录。")
        payload = {i["name"]: i["value"] for i in form["inputs"] if i["name"] and i["type"] == "hidden"}
        payload[ufield] = user
        payload[pfield] = password
        last = ""
        for svc in candidates:
            p = dict(payload)
            if sfield:
                p[sfield] = svc
            log(f"提交表单到 {action} (service={svc}) ...")
            try:
                furl, _, _, resp = http_request(action, data=p, timeout=8.0, follow=True, referer=final_url)
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
                continue
            if is_online(host):
                return LoginResult(True, f"登录成功（{svc}）", resp[:200])
            last = re.sub(r"<[^>]+>", " ", resp)
            last = re.sub(r"\s+", " ", last).strip()[:220] or "表单提交后仍未联网"
            if "验证码" in last:
                break
        return LoginResult(False, last, "可点「浏览器登录」或「打开门户」手动登录。")

    return LoginResult(False, "未识别的认证门户", "可点「浏览器登录」或「打开门户」手动登录。")


# ---------------------------------------------------------------------------
# Windows GUI 在 ui.py 中实现（入口 main() 延迟导入）
# ---------------------------------------------------------------------------


def autostart_command() -> str:
    """开机自启命令：打包版直接启动 exe；源码版启动 pythonw + 本脚本。"""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}" --minimized'
    return f'"{sys.executable}" "{Path(__file__).resolve()}" --minimized'


def set_autostart(enable: bool) -> bool:
    """写/删 HKCU Run 自启项，成功返回 True。"""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        try:
            if enable:
                winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
        return True
    except Exception:
        return False


def cleanup_legacy_autostart() -> None:
    """删除旧版（校园网一键登录 → bat）遗留的自启项。"""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        try:
            winreg.DeleteValue(key, LEGACY_AUTOSTART_NAME)
        except FileNotFoundError:
            pass
        finally:
            winreg.CloseKey(key)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 离线自检
# ---------------------------------------------------------------------------
def selftest():
    html = """
    <html><body>
    <select name="service">
      <option value="中国移动">中国移动</option>
      <option value="中国联通">中国联通</option>
      <option value="中国电信">中国电信</option>
    </select>
    <form action="/eportal/InterFace.do?method=login" method="post">
      <input name="userId"><input name="password" type="password">
      <input name="queryString" value="wlanuserip=10.1.2.3&amp;wlanacname=AC1">
    </form></body></html>"""
    assert detect_portal(html, "") == "eportal", "detect eportal"
    assert extract_query_string("http://192.168.1.100:8080/eportal/redirect.jsp?wlanuserip=10.1.2.3&ssid=CAMPUS",
                                html) == "wlanuserip=10.1.2.3&ssid=CAMPUS"
    svcs = extract_services(html)
    assert "中国移动" in svcs, svcs
    assert match_service(svcs, "移动")[0] == "中国移动"
    m = JS_REDIRECT_RE.search("location.href='/eportal/redirect.jsp?wlanuserip=10.1.2.3'")
    assert m and "redirect.jsp" in m.group(1), "JS redirect"
    assert ISP_DRCOM_SUFFIX["移动"] == "@cmcc"
    assert DRCOM_ERRORS[512] == "该账号已在线，无需重复登录"
    assert _header({"Location": "http://x/2.htm?RetCode=512"}, "location").startswith("http://x/")
    assert base64.b64decode("NTEy" + "==").decode() == "512"
    assert parse_eportal_result('{"result":"success","message":"认证成功"}')["ok"] is True
    assert parse_eportal_result('{"result":"fail","message":"密码错误"}')["ok"] is False
    html2 = """<form action="/login" method="post">
      <input name="username"><input name="passwd" type="password">
      <select name="isp"><option value="cmcc">移动</option></select></form>"""
    assert detect_portal(html2, "") == "form"
    p = FormParser()
    p.feed(html2)
    assert guess_field(p.forms[0]["inputs"], ("username", "user")) == "username"
    assert guess_field(p.forms[0]["inputs"], ("password", "passwd", "pwd")) == "passwd"
    # DPAPI 往返（Windows）
    if sys.platform == "win32":
        tok = _dpapi_protect("demo-pass-123")
        assert tok.startswith("dpapi:")
        assert _dpapi_unprotect(tok) == "demo-pass-123"

    # 品牌与默认值：不得硬编码任何真实账号/密码
    assert APP_NAME == "捷连校园" and APP_VERSION == "1.0.0", (APP_NAME, APP_VERSION)
    assert DEFAULT_CONFIG["user"] == "" and DEFAULT_CONFIG["password"] == "", "默认配置不得内置凭据"
    assert resource_path("assets/campuslink.ico").name == "campuslink.ico"
    assert credentials_ready({"user": "u", "password": "p"}) is True
    assert credentials_ready({"user": "u", "password": ""}) is False
    assert credentials_ready({"user": "  ", "password": "p"}) is False
    assert "--minimized" in autostart_command()

    # 配置迁移：旧目录 CampusNetLogin -> 新目录 CampusLink（含密码解密）
    import tempfile
    global APP_DIR, CONFIG_PATH, LEGACY_CONFIG_PATH
    _saved = (APP_DIR, CONFIG_PATH, LEGACY_CONFIG_PATH)
    try:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            APP_DIR = base / "CampusLink"
            CONFIG_PATH = APP_DIR / "config.json"
            LEGACY_CONFIG_PATH = base / "CampusNetLogin" / "config.json"
            LEGACY_CONFIG_PATH.parent.mkdir(parents=True)
            legacy = {"user": "legacy_user", "isp": "联通", "auto_reconnect": False,
                      "password": _dpapi_protect("legacy_pw") if sys.platform == "win32"
                      else "plain:" + base64.b64encode(b"legacy_pw").decode()}
            LEGACY_CONFIG_PATH.write_text(json.dumps(legacy), encoding="utf-8")
            migrated = load_config()
            assert migrated["user"] == "legacy_user" and migrated["isp"] == "联通", migrated
            assert migrated["password"] == "legacy_pw", "密码迁移解密失败"
            assert migrated["auto_reconnect"] is False
            assert CONFIG_PATH.exists(), "迁移后应写入新配置"
            assert LEGACY_CONFIG_PATH.exists(), "旧配置应保留，不删除"
            # 新配置存在时优先读新配置；空密码不再回填任何默认值
            CONFIG_PATH.write_text(json.dumps({"user": "new_user", "password": ""}), encoding="utf-8")
            again = load_config()
            assert again["user"] == "new_user" and again["password"] == "", again
    finally:
        APP_DIR, CONFIG_PATH, LEGACY_CONFIG_PATH = _saved
    print(f"SELFTEST PASS (offline) - {APP_NAME_EN} v{APP_VERSION}")


def main():
    args = sys.argv[1:]
    if "--version" in args:
        print(f"{APP_NAME} {APP_NAME_EN} v{APP_VERSION}")
        return
    if "--selftest" in args:
        selftest()
        return
    cfg = load_config()
    if "--status" in args:
        host = urllib.parse.urlparse(cfg.get("portal", "")).hostname or ""
        print("ONLINE" if is_online(host) else "OFFLINE")
        return
    if "--cli" in args:
        print(do_login(cfg, log=print))
        return
    if "--browser" in args:
        print(browser_fallback(cfg, log=print, reason="手动指定浏览器登录"))
        return
    if "--dump-portal" in args:
        print("dump:", dump_portal(cfg, log=print))
        return
    if sys.platform != "win32":
        print("仅支持 Windows 桌面运行；可用 --cli 模式。")
        return
    if "--minimized" in args:
        cfg["start_minimized"] = True  # 仅本次进程生效，不写回配置
    import ui
    app = ui.App(cfg)
    if "--gui-smoke" in args:
        def _quit():
            time.sleep(2.5)
            if app.hwnd:
                ui.user32.PostMessageW(app.hwnd, ui.WM_DESTROY, 0, 0)
        threading.Thread(target=_quit, daemon=True).start()
    if "--exit-smoke" in args:
        def _quit_via_tray():
            time.sleep(2.5)
            assert app.tray_added, "托盘图标未添加"
            app._quit_app()  # 与托盘右键「退出」完全同一条路径
        threading.Thread(target=_quit_via_tray, daemon=True).start()
    app.run()
    if "--gui-smoke" in args:
        assert app.hwnd is None and not app.tray_added, "窗口/托盘未清理"
        print("GUI SMOKE PASS")
    if "--exit-smoke" in args:
        assert app.hwnd is None and not app.tray_added, "退出后窗口/托盘未清理"
        print("EXIT SMOKE PASS")


if __name__ == "__main__":
    main()
