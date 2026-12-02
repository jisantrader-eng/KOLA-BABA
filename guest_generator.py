# -*- coding: utf-8 -*-
"""
JISAN SQUAD BR RANK GLORY — Guest Account Generator
Updated for OB55 / 1.134.14 with cohesive device fingerprints, DNS fix,
reliable batch retry, and thread-safe persistence.
"""

import hmac
import hashlib
import requests
import string
import random
import json
import time
import os
import socket
import select
import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Optional, List, Any, Tuple
from urllib.parse import urlparse

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ==================== NETWORK & DNS FIX FOR GARENA ====================
_ORIG_GETADDRINFO = socket.getaddrinfo
_GARENA_FAST_IPS = ["43.205.19.48", "34.124.234.158"]


def _patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if host == "100067.connect.garena.com":
        ip = random.choice(_GARENA_FAST_IPS)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    if family == 0 or family == socket.AF_UNSPEC:
        family = socket.AF_INET
    return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)


socket.getaddrinfo = _patched_getaddrinfo

# ==================== CONFIG ====================
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_FILE = os.path.join(CURRENT_DIR, "accounts.json")
DEVICES_FILE = os.path.join(CURRENT_DIR, "devices.json")

_FILE_LOCK = threading.Lock()
_COOLDOWN_LOCK = threading.Lock()
_GARENA_COOLDOWN_UNTIL = 0.0


class Config:
    ACCOUNTS_FILE = ACCOUNTS_FILE
    API_HEX_KEY = "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3"
    API_SECRET_KEY = "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3"

    AES_KEY = b"Yg&tc%DEuh6%Zc^8"
    AES_IV = b"6oyZDr22E3ychjM%"

    CLIENT_SECRET = "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3"
    APP_ID = 100067
    RELEASE_VER = "OB55"
    GAME_VERSION = "1.134.14"
    GAME_VERSION_CODE = "2019121229"
    GAME_VERSION_CODE_IND = "2019121269"
    MSDK_APP_VER = "1.134.14"
    MSDK_VER_CODE = "2024010012"
    GA_SV = "1794926872"
    UNITY_VERSION = "2018.4.12f1"

    URL_GUEST_REGISTER = "https://100067.connect.garena.com/api/v2/oauth/guest:register"
    URL_TOKEN_GRANT = "https://100067.connect.garena.com/api/v2/oauth/guest/token:grant"
    URL_MAJOR_LOGIN = "https://loginbp.ppmainecoonghj.com/MajorLogin"
    URL_MAJOR_REGISTER = "https://loginbp.ppmainecoonghj.com/MajorRegister"
    URL_NEWBIE_CHOICE = "https://loginbp.ppmainecoonghj.com/ChooseNewbieChoice"
    URL_GETLOGIN_IND = "https://client.ind.freefiremobile.com/GetLoginData"

    DEFAULT_CLIENT_URLS = {
        "BD": "https://clientbp.ppmainecoonghj.com",
        "IND": "https://client.ind.freefiremobile.com",
    }
    BIO_URLS = {
        "BD": "https://clientbp.ppmainecoonghj.com/UpdateSocialBasicInfo",
        "IND": "https://client.ind.freefiremobile.com/UpdateSocialBasicInfo",
    }

    REGION_LANG = {
        "BD": "bn", "IND": "hi", "PK": "ur", "SG": "en", "ID": "id",
        "ME": "ar", "CIS": "ru", "TH": "th", "EU": "en", "US": "en",
        "SAC": "es", "LK": "en", "VN": "vi", "BR": "pt", "NA": "en",
    }

    BRAND = "JISAN SQUAD"
    PASSWORD_PREFIX = "JISAN"
    NICK_PREFIX = "JISAN"


# ==================== GLOBAL HTTP POOL & RATE LIMITER ====================
_GLOBAL_HTTP_SESSION = requests.Session()
_GLOBAL_HTTP_SESSION.verify = False
_HTTP_ADAPTER = requests.adapters.HTTPAdapter(pool_connections=200, pool_maxsize=200, max_retries=1)
_GLOBAL_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_GLOBAL_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)
_GLOBAL_HTTP_SESSION.headers.update({
    "Accept-Encoding": "gzip, deflate",
    "Connection": "Keep-Alive",
})


def _check_garena_cooldown() -> None:
    with _COOLDOWN_LOCK:
        now = time.time()
        wait_s = (_GARENA_COOLDOWN_UNTIL - now) if now < _GARENA_COOLDOWN_UNTIL else 0.0
    if wait_s > 0:
        time.sleep(wait_s + 0.2)


def _trigger_garena_cooldown(seconds: float = 10.0) -> None:
    global _GARENA_COOLDOWN_UNTIL
    with _COOLDOWN_LOCK:
        now = time.time()
        _GARENA_COOLDOWN_UNTIL = max(_GARENA_COOLDOWN_UNTIL, now + seconds)


# ==================== TCP ONLINE KEEP-ALIVE (OPTIONAL) ====================
_ACTIVE_TCP_SOCKETS: deque = deque()
_TCP_SOCKET_LOCK = threading.Lock()
_TCP_THREAD_STARTED = False
_TCP_STOP_EVENT = threading.Event()


def _tune_tcp_socket(s: socket.socket) -> None:
    s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    try:
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 15)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 2)
    except Exception:
        pass


def _tcp_poller() -> None:
    while not _TCP_STOP_EVENT.is_set():
        with _TCP_SOCKET_LOCK:
            now = time.time()
            alive = deque()
            while _ACTIVE_TCP_SOCKETS:
                s, start_time, duration = _ACTIVE_TCP_SOCKETS.popleft()
                if now - start_time < duration:
                    try:
                        r, _, _ = select.select([s], [], [], 0)
                        if r:
                            d = s.recv(512)
                            if not d:
                                s.close()
                                continue
                        alive.append((s, start_time, duration))
                    except Exception:
                        try:
                            s.close()
                        except Exception:
                            pass
                else:
                    try:
                        s.close()
                    except Exception:
                        pass
            _ACTIVE_TCP_SOCKETS.extend(alive)
        time.sleep(2)


def register_tcp_socket(s: socket.socket, duration: int = 300) -> None:
    global _TCP_THREAD_STARTED
    with _TCP_SOCKET_LOCK:
        try:
            s.setblocking(False)
            _ACTIVE_TCP_SOCKETS.append((s, time.time(), duration))
            if not _TCP_THREAD_STARTED:
                _TCP_THREAD_STARTED = True
                threading.Thread(target=_tcp_poller, daemon=True).start()
        except Exception:
            pass


def build_auth_token(uid: Any, jwt_str: str, ts: int, key: bytes, iv: bytes, mode: str = "online") -> str:
    ah = f"{int(uid):x}"
    if len(ah) > 16:
        raise ValueError("uid hex too long")
    ah = ah.zfill(16)
    enc = AES.new(key, AES.MODE_CBC, iv).encrypt(pad(jwt_str.encode(), 16)).hex()
    th = f"{int(ts):x}"
    if len(th) % 2:
        th = "0" + th
    tsz = f"{len(enc) // 2:02x}"
    pad_ = "00000" if mode == "chat" else "0000000000000"
    return f"9015{ah}{th}{pad_}{tsz}{enc}"


# ==================== DEVICE & REGION POOLS ====================
REGIONAL_IPS = {
    "BD": ["59.152.5.188", "103.145.210.140", "103.191.178.178", "103.191.179.228", "103.205.180.12"],
    "IND": ["27.61.46.111", "103.212.144.10", "49.36.128.45", "106.51.72.18", "117.211.89.20"],
    "ME": ["178.130.120.15", "82.167.12.33", "212.100.220.14"],
    "SG": ["103.252.112.5", "118.189.15.22", "165.225.112.44"],
    "ID": ["103.10.66.12", "180.252.88.19", "114.124.200.55"],
    "PK": ["110.37.224.15", "182.185.120.25"],
}

REGIONAL_AREAS = {
    "BD": [("Dhaka", "C"), ("Dhaka", "A"), ("Chittagong", "B"), ("Sylhet", "E"), ("Khulna", "D")],
    "IND": [("Coimbatore", "TN"), ("Mumbai", "MH"), ("Delhi", "DL"), ("Bangalore", "KA"), ("Kolkata", "WB")],
    "ME": [("Riyadh", "A"), ("Dubai", "B"), ("Jeddah", "C"), ("Cairo", "D")],
    "SG": [("Singapore", "A")],
    "ID": [("Jakarta", "A"), ("Surabaya", "B"), ("Bandung", "C")],
    "PK": [("Karachi", "A"), ("Lahore", "B"), ("Islamabad", "C")],
}

COHESIVE_DEVICE_BD = (
    "Xiaomi 2312DRAABI",
    "Android OS 14 / API-34 (UP1A.231005.007/V816.0.15.0.UNQMIXM)",
    "Mali-G57 MC2",
    "OpenGL ES 3.2 v1.r32p1-01eac0.0a0b917d9265b4c01be9925306306139",
)
COHESIVE_DEVICE_IND = (
    "samsung SM-A155F",
    "Android OS 14 / API-34 (UP1A.231005.007/E156BXXS6AYD4)",
    "Mali-G57 MC2",
    "OpenGL ES 3.2 v1.r38p1",
)

DEVICE_MODELS = [
    "NX809J", "SM-S918B", "SM-A546B", "SM-G998B", "CPH2415",
    "CPH2451", "2210132G", "23049PCD8G", "M2102J20SG", "V2250",
    "Pixel 7 Pro", "Pixel 8", "OnePlus 11", "Infinix X6831",
]
ANDROID_VERSIONS = ["9", "10", "11", "12", "13", "14"]


def get_random_msdk_ua(app_version: Optional[str] = None) -> str:
    dev = random.choice(DEVICE_MODELS)
    ver = random.choice(ANDROID_VERSIONS)
    av = app_version or Config.MSDK_APP_VER
    return f"GarenaMSDK/4.0.42({dev} ;Android {ver};en;US;app {av} {Config.MSDK_VER_CODE};)"


# Updated FIELD_22 (1.134.14 / OB55)
FIELD_22 = bytes.fromhex(
    "47475245010101008202000048d0c6912766f3f72cedb7201cf7a7098d74888b9eb4070aec58e1cd29f26559fb3b8d32cc302d17c00fe629c20b94be"
    "ce7b75867df5d2c63ad694fe754b06ca5f200fcc316532ee2d705c69d64e873a976d73f1bada85dedb1271bfd90f13e6eb1f607b197ea5741550829c"
    "40b5b9ab59f305fd460c462ac2ba9a50561b453053303105b3329e6aef4bf468da4ae276023c26fa39932d0ec40d874a849550e72f67b2f1e0974f83"
    "5df6a8b5f3cd886483abd0da7cbccc6cd4df72aa5b104e63ea2bfeaf7b08d5176d2a9b128b8630468f625392397e2e43f63969e842f6e2c001c6da1c"
    "ab2660eacaf8fdbc20520e1316a538406c480f3eefae89171f542b6aa5a8da797673764b0b05ac26a31511759cbdad6826ab621d208e0cf5282a76eb"
    "8453f8f768fd8d52dd408d64c0063149605de6af9b34bdf22202ea8d132cd797bbfb6ac72455000c493b18085957df0144f73b36b1aec77f8f5ca3c8"
    "38d1c2b7e065db59df08b0e8b87dc6769a12ed8ed729c5a3c58468afc6f0c52604a3448b3dbca6a587ccff08bbdcd22e767169949942742142f52f83"
    "7bfe97f49c801cad0b2d3fd22101188bd5e1dafeeabc4259abe0c7f2b96c5ded89eac5843e7cb95177755b6cf63edd6abaccf03fadcb7084988b2c2"
    "8d7f3574da8775f6a2de3a429513837ad8319fefa6eb9bfaa1a1a8b06f9d58778c953ab1fc38b4569879416e65625d15ce233cbfffb2cbd56aeb16e0"
    "7e05da7a52bff20f1d4e11643a328b28105ab74256507f9fccab3bfd0575b4b6fb0fdbeb448c9a1e4e780a4dfdabb2b487cd83f42764816d9a6f3e3"
    "13349b95ce6fb5ca6dbb60d2f5c3b5157da94c84e2b7ce0e47e5dcbf4d7c146089b104979a5627e4f70a0a8d51a9ce358761119e0eb5ec3d2d7fea4f"
    "87227f9dfeaeb3a4ccd2b4cd38caa754c827d45ff0d00d520db11a49fdb6f0b4010203"
)
KEYSTREAM = bytes([
    0x30, 0x30, 0x30, 0x32, 0x30, 0x31, 0x37, 0x30,
    0x30, 0x30, 0x30, 0x30, 0x32, 0x30, 0x31, 0x37,
    0x30, 0x30, 0x30, 0x30, 0x30, 0x32, 0x30, 0x31,
    0x37, 0x30, 0x30, 0x30, 0x30, 0x30, 0x32, 0x30,
])

_VERSION_CONFIG_CACHE: Dict[str, Tuple[str, str, str, str, str]] = {}
_VERCFG_SIGN_CACHE: Dict[str, str] = {}
DEFAULT_VERCFG_SIGN_BD = "1.9393e7b8e53e8aeb"
DEFAULT_VERCFG_SIGN_IND = "1.6168622e0868ddbd"


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_server_time() -> Tuple[int, str]:
    try:
        r = _GLOBAL_HTTP_SESSION.head("https://www.google.com", timeout=3)
        server_date = r.headers.get("Date")
        if server_date:
            dt = datetime.strptime(server_date, "%a, %d %b %Y %H:%M:%S GMT")
            server_ts = dt.replace(tzinfo=timezone.utc).timestamp()
            return int(server_ts), dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass
    return int(time.time()), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ==================== PROTOBUF HELPERS ====================
def encode_varint(n: int) -> bytes:
    if n < 0:
        return b""
    res = bytearray()
    while True:
        towrite = n & 0x7F
        n >>= 7
        if n:
            res.append(towrite | 0x80)
        else:
            res.append(towrite)
            break
    return bytes(res)


def decode_varint(data: bytes, offset: int) -> Tuple[Optional[int], int]:
    result = 0
    shift = 0
    while offset < len(data):
        b = data[offset]
        offset += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, offset
        shift += 7
        if shift > 64:
            return None, offset
    return None, offset


def first_varint(data: bytes, want: int) -> Optional[int]:
    off = 0
    n = len(data)
    while off < n:
        key, off = decode_varint(data, off)
        if key is None:
            break
        fn, wt = key >> 3, key & 0x07
        if wt == 0:
            v, off = decode_varint(data, off)
            if v is None:
                break
            if fn == want:
                return v
        elif wt == 2:
            ln, off = decode_varint(data, off)
            if ln is None or off + ln > n:
                break
            off += ln
        elif wt == 1:
            off += 8
        elif wt == 5:
            off += 4
        else:
            break
    return None


def decode_protobuf_dict(data: bytes) -> dict:
    result: Dict[str, Any] = {}
    offset = 0
    while offset < len(data):
        tag, offset = decode_varint(data, offset)
        if tag is None:
            break
        wire_type = tag & 0x07
        field_num = str(tag >> 3)
        if wire_type == 0:
            val, offset = decode_varint(data, offset)
            result[field_num] = {"type": "int", "data": val}
        elif wire_type == 2:
            length, offset = decode_varint(data, offset)
            if length is None or offset + length > len(data):
                break
            val_bytes = data[offset:offset + length]
            offset += length
            try:
                result[field_num] = {"type": "str", "data": val_bytes.decode("utf-8")}
            except Exception:
                result[field_num] = {"type": "bytes", "data": val_bytes}
        elif wire_type == 1:
            offset += 8
        elif wire_type == 5:
            offset += 4
        else:
            break
    return result


def create_proto(fields: Dict[Any, Any]) -> bytes:
    buf = bytearray()
    for fn in sorted(int(k) for k in fields.keys()):
        value = fields[fn] if fn in fields else fields.get(str(fn))
        if value is None:
            continue
        if isinstance(value, bool):
            buf.extend(encode_varint((fn << 3) | 0))
            buf.extend(encode_varint(int(value)))
        elif isinstance(value, int):
            buf.extend(encode_varint((fn << 3) | 0))
            buf.extend(encode_varint(value))
        elif isinstance(value, str):
            enc = value.encode("utf-8")
            buf.extend(encode_varint((fn << 3) | 2))
            buf.extend(encode_varint(len(enc)))
            buf.extend(enc)
        elif isinstance(value, (bytes, bytearray)):
            buf.extend(encode_varint((fn << 3) | 2))
            buf.extend(encode_varint(len(value)))
            buf.extend(value)
        elif isinstance(value, dict):
            sub = create_proto(value)
            buf.extend(encode_varint((fn << 3) | 2))
            buf.extend(encode_varint(len(sub)))
            buf.extend(sub)
    return bytes(buf)


def _save_device_entry(
    uid_key: str,
    device_id: str,
    client_ip: str,
    dev_tuple: Optional[Tuple[str, str, str, str]] = None,
) -> None:
    model, sys_sw, gpu_r, gpu_v = dev_tuple or COHESIVE_DEVICE_BD
    brand = model.split()[0] if model else "Xiaomi"
    with _FILE_LOCK:
        try:
            devs = {}
            if os.path.exists(DEVICES_FILE):
                with open(DEVICES_FILE, "r", encoding="utf-8") as f:
                    d = json.load(f)
                    if isinstance(d, dict):
                        devs = d
            devs[str(uid_key)] = {
                "unique_device_id": device_id,
                "client_ip": client_ip,
                "brand": brand,
                "model": model,
                "gpu_renderer": gpu_r,
                "gpu_version": gpu_v,
                "system_software": sys_sw,
            }
            tmp = DEVICES_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(devs, f, indent=2)
            os.replace(tmp, DEVICES_FILE)
        except Exception:
            pass


def generate_random_name(prefix: str = "JISAN") -> str:
    clean_pfx = (prefix or "JISAN").strip().rstrip("_")
    chars = string.ascii_uppercase + string.digits
    suffix = "".join(random.choices(chars, k=6))
    return f"{clean_pfx}_{suffix}"


def generate_password(prefix: Optional[str] = None) -> str:
    pfx = (prefix or Config.PASSWORD_PREFIX or "JISAN").strip()
    chars = string.digits + string.ascii_uppercase
    rand_str = "".join(random.choices(chars, k=26))
    return f"{pfx}-{rand_str}"


def fetch_version_config(
    region: str = "BD", session: Optional[requests.Session] = None
) -> Tuple[str, str, str, str, str]:
    reg = region.upper()
    if reg in _VERSION_CONFIG_CACHE:
        return _VERSION_CONFIG_CACHE[reg]

    app_version = Config.GAME_VERSION
    lang = Config.REGION_LANG.get(reg, "en")
    url = (
        f"https://version.ggwhitehawk.com/live/ver.php?version={app_version}"
        f"&lang={lang}&device=android&channel=android&appstore=googleplay"
        f"&region={reg}&whitelist_version=1.3.0&whitelist_sp_version=1.0.0"
    )
    s = session or _GLOBAL_HTTP_SESSION
    res = (
        Config.RELEASE_VER,
        Config.GAME_VERSION,
        "https://loginbp.ppmainecoonghj.com/",
        "https://ffmconnect.ppmainecoonghj.com",
        app_version,
    )
    try:
        r = s.get(url, timeout=5, verify=False)
        if r.status_code == 200:
            j = r.json()
            server_url = j.get("server_url") or "https://loginbp.ppmainecoonghj.com/"
            remote_version = j.get("remote_version") or Config.GAME_VERSION
            if str(remote_version).startswith("1.132"):
                remote_version = Config.GAME_VERSION
            latest_release = j.get("latest_release_version") or Config.RELEASE_VER
            gops = [u.strip() for u in j.get("gop_url", "").split(";") if u.strip()]
            gop_1 = gops[0] if gops else "https://ffmconnect.ppmainecoonghj.com"
            if j.get("vercfg_sign"):
                _VERCFG_SIGN_CACHE[reg] = str(j["vercfg_sign"])
            res = (latest_release, remote_version, server_url, gop_1, app_version)
    except Exception:
        pass

    _VERSION_CONFIG_CACHE[reg] = res
    return res


_REAL_CLIENT_PROFILE_BD = {
    8: "Android OS 14 / API-34 (UP1A.231005.007/V816.0.15.0.UNQMIXM)",
    9: "Handheld",
    10: "Grameenphone",
    11: "CarrierDataNetwork",
    12: 1666,
    13: 750,
    14: "352",
    15: "ARM64 FP ASIMD AES | 2400 | 8",
    16: 5563,
    17: "Mali-G57 MC2",
    18: "OpenGL ES 3.2 v1.r32p1-01eac0.0a0b917d9265b4c01be9925306306139",
    24: "Handheld",
    25: "Xiaomi 2312DRAABI",
    26: "BD",
    41: "Grameenphone",
    42: "Cellular",
    57: "7428b253defc164018c604a1ebbfebdf",
    60: 109685,
    61: 58294,
    62: 797,
    63: 18000,
    64: 58818,
    65: 109685,
    66: 58818,
    67: 109685,
    73: 2,
    74: "/data/app/~~cqQgpdMykLQEM3odipXatw==/com.dts.freefireth-G6e5yOt1dtuXG5Ambhj18g==/lib/arm64",
    76: 1,
    77: "b8e0cd5e295eee42f5860d3c86e483dd|/data/app/~~cqQgpdMykLQEM3odipXatw==/com.dts.freefireth-G6e5yOt1dtuXG5Ambhj18g==/base.apk",
    78: 3,
    79: 2,
    81: "64",
    83: "2019121229",
    85: 3,
    86: "OpenGLES2",
    87: 4095,
    88: 8,
    89: b"FwQVTgUPX1UaUllDDwcWCRBpWAUOUgsvA1snWlBaO1kFYg==",
    90: "Dhaka",
    91: "C",
    92: 8043,
    93: "android",
    94: "KqsHT4XbSZhqerDNUhjbS3DxG/4+I62zQU2tZFJN91kBUICAlZ5yujshLKvjlk/KiShfKfis8EeB1PMhFHIodWPncZC4fCHYF3TcTwNj95aWY/S3",
    95: 111207,
    96: '{"cur_rate":[60,90,120],"support_etc2":false}',
    97: 1,
    98: 1,
    102: "GQ]        e",
    103: 1,
    104: 45174,
    105: 1,
    106: "https://dl-bs.ggpolarbear.com/live/ABHotUpdates/|https://core-bs.ggpolarbear.com/live/ABHotUpdates/|a4332cb1c1a84e51dd77441e4856ed5a",
    107: DEFAULT_VERCFG_SIGN_BD,
}

_REAL_CLIENT_PROFILE_IND = {
    8: "Android OS 14 / API-34 (UP1A.231005.007/E156BXXS6AYD4)",
    9: "Handheld",
    10: "airtel",
    11: "CarrierDataNetwork",
    12: 2340,
    13: 1080,
    14: "295",
    15: "ARM64 FP ASIMD AES | 2200 | 8",
    16: 5586,
    17: "Mali-G57 MC2",
    18: "OpenGL ES 3.2 v1.r38p1",
    24: "Handheld",
    25: "samsung SM-A155F",
    26: "IND",
    41: "airtel",
    42: "4G",
    57: "7428b253defc164018c604a1ebbfebdf",
    60: 108009,
    61: 3859,
    62: 5023,
    64: 3987,
    65: 108009,
    66: 3987,
    67: 108009,
    70: 4,
    73: 3,
    74: "/data/app/~~OlJmIW-Yzl-44x2WnJP4Nw==/com.garena.game.ffi-_eDk_pQQMiFk1YUeqwJBvQ==/lib/arm64",
    76: 3,
    77: "dd9d4c174e0472d34b7fd34bd5924bc9|/data/app/~~OlJmIW-Yzl-44x2WnJP4Nw==/com.garena.game.ffi-_eDk_pQQMiFk1YUeqwJBvQ==/base.apk",
    78: 3,
    79: 2,
    81: "64",
    83: "2019121269",
    85: 3,
    86: "OpenGLES2",
    87: 8191,
    88: 4,
    90: "Coimbatore",
    91: "TN",
    92: 9570,
    93: "android",
    94: "KqsHT54jON6bxITmlrRyOrXWBqKqZ4BoqPzT/mhtriAfRt2dt7gC8pnAJfj11alcEUA5sD8BshSYQhxXT9RFmU6YzcI1FKK4MwxJcF4+kvelPD1H",
    95: 111207,
    96: '{"cur_rate":null,"support_etc2":false}',
    97: 1,
    104: 11921,
    105: 1,
    106: "https://dl-tata.freefireind.in/live/ABHotUpdates/|https://core-tata.freefireind.in/live/ABHotUpdates/|dff941d41e6e3a9e76f05ed71fdc8d87",
    107: DEFAULT_VERCFG_SIGN_IND,
}


def build_login_and_data_payloads(
    access_token: str,
    open_id: str,
    platform: Any,
    game_version: str = Config.GAME_VERSION,
    lang_code: str = "en",
    region: str = "BD",
    client_ip: Optional[str] = None,
    device_id: Optional[str] = None,
    device_profile: Optional[Dict[str, Any]] = None,
    server_time_str: Optional[str] = None,
) -> Tuple[bytes, bytes]:
    device_id = device_id or f"Google|{uuid.uuid4()}"
    plat_str = str(platform)
    plat_int = int(platform) if str(platform).isdigit() else 4
    now_str_val = server_time_str or get_server_time()[1]

    reg_upper = region.upper()
    if not client_ip or client_ip == "direct":
        ip_pool = REGIONAL_IPS.get(reg_upper, REGIONAL_IPS["BD"])
        client_ip = random.choice(ip_pool)

    base_profile = _REAL_CLIENT_PROFILE_IND if reg_upper == "IND" else _REAL_CLIENT_PROFILE_BD
    major_login = dict(base_profile)

    if reg_upper not in ("BD", "IND"):
        area_city, area_state = random.choice(REGIONAL_AREAS.get(reg_upper, REGIONAL_AREAS["BD"]))
        major_login[90] = area_city
        major_login[91] = area_state
    major_login[26] = reg_upper

    if reg_upper in _VERCFG_SIGN_CACHE:
        major_login[107] = _VERCFG_SIGN_CACHE[reg_upper]

    gv = str(game_version or Config.GAME_VERSION)
    if gv.startswith("1.132"):
        gv = Config.GAME_VERSION

    major_login.update({
        3: now_str_val,
        4: "free fire",
        5: 1 if plat_str in ("1", "4") else plat_int,
        7: gv,
        19: device_id,
        20: client_ip,
        21: "en" if reg_upper in ("BD", "IND") else lang_code,
        22: str(open_id),
        23: plat_str,
        29: str(access_token),
        30: 1,
        99: plat_str,
        100: plat_str,
    })

    get_login_data = dict(major_login)
    get_login_data[99] = "0"
    get_login_data[103] = 1

    cipher1 = AES.new(Config.AES_KEY, AES.MODE_CBC, Config.AES_IV)
    enc_ml = cipher1.encrypt(pad(create_proto(major_login), AES.block_size))

    cipher2 = AES.new(Config.AES_KEY, AES.MODE_CBC, Config.AES_IV)
    enc_ld = cipher2.encrypt(pad(create_proto(get_login_data), AES.block_size))

    return enc_ml, enc_ld


class GarenaClient:
    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or _GLOBAL_HTTP_SESSION
        self.last_account_id: Optional[str] = None
        self.last_nickname: Optional[str] = None

    def register_account(
        self,
        password: str,
        gop_url: str = "",
        app_version: str = Config.GAME_VERSION,
        retries: int = 12,
    ) -> Optional[int]:
        url = Config.URL_GUEST_REGISTER
        body = {
            "app_id": Config.APP_ID,
            "client_type": 2,
            "password": password,
            "source": 2,
        }
        data_str = json.dumps(body, separators=(",", ":"))
        sig = hmac.new(Config.API_SECRET_KEY.encode(), data_str.encode(), hashlib.sha256).hexdigest()

        for _ in range(retries):
            _check_garena_cooldown()
            try:
                headers = {
                    "User-Agent": get_random_msdk_ua(app_version),
                    "Authorization": f"Signature {sig}",
                    "Accept": "application/json",
                    "Content-Type": "application/json; charset=utf-8",
                    "Host": "100067.connect.garena.com",
                    "Connection": "Keep-Alive",
                }
                resp = self.session.post(url, headers=headers, data=data_str, verify=False, timeout=4.0)
                if resp.status_code == 200:
                    rj = resp.json()
                    uid = rj.get("data", {}).get("uid") or rj.get("uid")
                    if uid:
                        return int(uid)
                elif resp.status_code == 429:
                    _trigger_garena_cooldown(10.0)
            except Exception:
                pass
            time.sleep(0.18)
        return None

    def grant_token(
        self,
        uid: int,
        password: str,
        gop_url: str = "",
        app_version: str = Config.GAME_VERSION,
        retries: int = 8,
    ) -> Optional[Dict[str, Any]]:
        url = Config.URL_TOKEN_GRANT
        body = json.dumps(
            {
                "client_id": Config.APP_ID,
                "client_secret": Config.CLIENT_SECRET,
                "client_type": 2,
                "password": password,
                "response_type": "token",
                "uid": int(uid),
            },
            separators=(",", ":"),
        )
        for _ in range(retries):
            try:
                headers = {
                    "User-Agent": get_random_msdk_ua(app_version),
                    "Accept": "application/json",
                    "Content-Type": "application/json; charset=utf-8",
                    "Host": "100067.connect.garena.com",
                    "Connection": "Keep-Alive",
                }
                resp = self.session.post(url, headers=headers, data=body, verify=False, timeout=4.0)
                if resp.status_code == 200:
                    rj = resp.json()
                    data = rj.get("data", {})
                    if "open_id" in data and "access_token" in data:
                        return data
                elif resp.status_code in (400, 429):
                    time.sleep(0.35)
            except Exception:
                pass
            time.sleep(0.12)
        return None

    def major_register(
        self,
        release_v: str,
        access_token: str,
        open_id: str,
        name: str,
        game_version: str,
        login_url: str,
        lang: str = "en",
        sync_ts: Optional[int] = None,
        retries: int = 8,
    ) -> bool:
        url = f"{login_url.rstrip('/')}/MajorRegister"
        host = urlparse(url).netloc or "loginbp.ppmainecoonghj.com"
        field14 = bytes(ord(c) ^ KEYSTREAM[i % 32] for i, c in enumerate(open_id))
        gv = str(game_version or Config.GAME_VERSION)
        if gv.startswith("1.132"):
            gv = Config.GAME_VERSION

        clean_pfx = (name.split("_")[0] if "_" in name else "JISAN")[:4]
        sfx = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        candidates = [name, f"{clean_pfx}{sfx}", f"JISAN{sfx}"]
        cand_idx = 0

        for _ in range(retries):
            cur_name = candidates[min(cand_idx, len(candidates) - 1)]
            fields = {
                1: cur_name,
                2: access_token,
                3: open_id,
                5: 102000007,
                6: 4,
                7: 1,
                8: 4,
                13: 1,
                14: field14,
                15: lang,
                16: 1,
                20: gv,
                21: 1,
                22: FIELD_22,
            }
            proto = create_proto(fields)
            payload = AES.new(Config.AES_KEY, AES.MODE_CBC, Config.AES_IV).encrypt(pad(proto, AES.block_size))

            hdrs = {
                "Accept": "*/*",
                "Authorization": "Bearer",
                "Content-Type": "application/x-www-form-urlencoded",
                "Host": host,
                "Connection": "Keep-Alive",
                "ReleaseVersion": str(release_v),
                "User-Agent": f"UnityPlayer/{Config.UNITY_VERSION} (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
                "X-GA": "v1 1",
                "X-GA-SV": str(sync_ts or int(time.time())),
                "X-Unity-Version": Config.UNITY_VERSION,
            }
            try:
                resp = self.session.post(url, headers=hdrs, data=payload, verify=False, timeout=4.0)
                if resp.status_code == 200:
                    aid = first_varint(resp.content, 3)
                    if aid:
                        self.last_account_id = str(aid)
                    self.last_nickname = cur_name
                    return True
                if b"DIRTY_NAME" in resp.content.upper():
                    cand_idx += 1
                    continue
            except Exception:
                pass
            time.sleep(0.15)
        return False

    def major_login(
        self,
        payload: bytes,
        login_url: str,
        release_version: str,
        retries: int = 8,
        sync_ts: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        url = f"{login_url.rstrip('/')}/MajorLogin"
        host = urlparse(url).netloc or "loginbp.ppmainecoonghj.com"
        hdrs = {
            "Host": host,
            "Accept": "*/*",
            "Accept-Encoding": "deflate, gzip",
            "Authorization": "Bearer ",
            "Content-Type": "application/x-www-form-urlencoded",
            "ReleaseVersion": release_version,
            "User-Agent": f"UnityPlayer/{Config.UNITY_VERSION} (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
            "X-GA": "v1 1",
            "X-GA-SV": str(sync_ts or int(time.time())),
            "X-Unity-Version": Config.UNITY_VERSION,
        }
        for _ in range(retries):
            try:
                resp = self.session.post(url, headers=hdrs, data=payload, verify=False, timeout=4.0)
                if resp.status_code not in (200, 201) or len(resp.content) <= 64:
                    time.sleep(0.15)
                    continue
                if b"Protection Bypass" in resp.content or b"account banned" in resp.content.lower():
                    return None
                best = None
                best_score = -1
                best_off = 0
                for offset in [0, 64, 48, 32, 80, 16, 128, 8, 96, 60, 56, 40, 24, 20, 12, 4]:
                    if offset >= len(resp.content):
                        continue
                    cb = resp.content[offset:]
                    cand = decode_protobuf_dict(cb)
                    if not cand:
                        continue
                    keys = set(cand.keys())
                    has_jwt = ("8" in keys) or (8 in keys)
                    has_url = ("10" in keys) or (10 in keys)
                    score = len(cand) + (100 if has_jwt else 0) + (50 if has_url else 0)
                    if score > best_score:
                        best = cand
                        best_score = score
                        best_off = offset
                    if has_jwt and has_url:
                        break
                if best and (("8" in best) or (8 in best)):
                    best["__RAW_HEX__"] = resp.content.hex()
                    best["__OFFSET__"] = best_off
                    return best
            except Exception:
                pass
            time.sleep(0.15)
        return None

    def choose_region(self, region: str, jwt_token: str, login_url: str, release_version: str) -> bool:
        region_code = region.upper()
        url = f"{login_url.rstrip('/')}/ChooseRegion"
        proto = create_proto({1: region_code})
        payload = AES.new(Config.AES_KEY, AES.MODE_CBC, Config.AES_IV).encrypt(pad(proto, AES.block_size))
        hdrs = {
            "Accept-Encoding": "gzip",
            "Authorization": f"Bearer {jwt_token}",
            "Connection": "Keep-Alive",
            "Content-Type": "application/x-www-form-urlencoded",
            "ReleaseVersion": release_version,
            "User-Agent": f"UnityPlayer/{Config.UNITY_VERSION} (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
            "X-GA": "v1 1",
            "X-GA-SV": str(int(time.time())),
            "X-Unity-Version": Config.UNITY_VERSION,
        }
        try:
            r = self.session.post(url, data=payload, headers=hdrs, verify=False, timeout=6)
            return r.status_code == 200
        except Exception:
            return False

    def choose_newbie_choice(self, access_token: str, jwt_token: str, login_url: str, release_version: str) -> bool:
        auth_token = jwt_token or access_token
        proto = create_proto({1: 1, 2: 1, 3: 1})
        payload = AES.new(Config.AES_KEY, AES.MODE_CBC, Config.AES_IV).encrypt(pad(proto, AES.block_size))
        url = f"{login_url.rstrip('/')}/ChooseNewbieChoice"
        hdrs = {
            "User-Agent": f"UnityPlayer/{Config.UNITY_VERSION} (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
            "Accept": "*/*",
            "Accept-Encoding": "deflate, gzip",
            "Authorization": f"Bearer {auth_token}",
            "X-GA": "v1 1",
            "X-GA-SV": str(int(time.time())),
            "ReleaseVersion": str(release_version),
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Unity-Version": Config.UNITY_VERSION,
        }
        try:
            r = self.session.post(url, headers=hdrs, data=payload, verify=False, timeout=6)
            return r.status_code == 200
        except Exception:
            return False

    def get_login_data(
        self,
        payload: bytes,
        jwt_token: str,
        server_url: str,
        release_version: str,
        sync_ts: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        url = f"{server_url.rstrip('/')}/GetLoginData"
        hdrs = {
            "Accept": "*/*",
            "Accept-Encoding": "deflate, gzip",
            "Authorization": f"Bearer {jwt_token}",
            "Content-Type": "application/x-www-form-urlencoded",
            "ReleaseVersion": str(release_version),
            "User-Agent": f"UnityPlayer/{Config.UNITY_VERSION} (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
            "X-GA": "v1 1",
            "X-GA-SV": str(sync_ts or int(time.time())),
            "X-Unity-Version": Config.UNITY_VERSION,
            "X-EP-Counter": "1",
        }
        try:
            resp = self.session.post(url, headers=hdrs, data=payload, verify=False, timeout=8)
            if resp.status_code != 200 or len(resp.content) < 50:
                return None
            for off in [0, 64, 48, 32, 16, 8, 4]:
                if off >= len(resp.content):
                    continue
                cand = decode_protobuf_dict(resp.content[off:])
                if cand and ("6" in cand or 6 in cand or "7" in cand or 7 in cand or "14" in cand or 14 in cand):
                    return cand
            return None
        except Exception:
            return None

    def update_bio(
        self,
        jwt_token: str,
        bio_text: str,
        server_url: Optional[str] = None,
        region: str = "BD",
        release_version: str = Config.RELEASE_VER,
        max_retries: int = 3,
    ) -> bool:
        reg = region.upper()
        if server_url and reg == "IND":
            bio_url = f"{server_url.rstrip('/')}/UpdateSocialBasicInfo"
        else:
            bio_url = Config.BIO_URLS.get(reg) or (
                f"{server_url.rstrip('/')}/UpdateSocialBasicInfo"
                if server_url
                else Config.BIO_URLS["BD"]
            )

        bio_headers = {
            "Expect": "100-continue",
            "X-Unity-Version": "2018.4.11f1",
            "X-GA": "v1 1",
            "ReleaseVersion": str(release_version),
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 11; SM-A305F Build/RP1A.200720.012)",
            "Connection": "Keep-Alive",
            "Accept-Encoding": "gzip",
            "Authorization": f"Bearer {jwt_token}",
        }
        fields = {2: 17, 5: {}, 6: {}, 8: str(bio_text), 9: 1, 11: {}, 12: {}}
        encrypted = AES.new(Config.AES_KEY, AES.MODE_CBC, Config.AES_IV).encrypt(
            pad(create_proto(fields), AES.block_size)
        )
        for attempt in range(max_retries):
            try:
                r = self.session.post(bio_url, headers=bio_headers, data=encrypted, verify=False, timeout=8)
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(0.3 * (attempt + 1))
        return False


def _save_account_record(data: Dict[str, Any], output_filename: Optional[str] = None) -> None:
    filename = output_filename or Config.ACCOUNTS_FILE
    with _FILE_LOCK:
        existing = []
        if os.path.exists(filename):
            try:
                with open(filename, "r", encoding="utf-8") as f:
                    content = json.load(f)
                    if isinstance(content, list):
                        existing = content
            except Exception:
                existing = []
        for acc in existing:
            if str(acc.get("uid")) == str(data.get("uid")):
                return
        existing.append(data)
        try:
            tmp = filename + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(existing, f, indent=2, ensure_ascii=False)
            os.replace(tmp, filename)
        except Exception:
            pass


class AccountGenerator:
    @classmethod
    def create_one(
        cls,
        region: str = "BD",
        prefix: str = "JISAN",
        session: Optional[requests.Session] = None,
        custom_password: Optional[str] = None,
        output_filename: Optional[str] = None,
        active_mode: bool = True,
        bio_text: Optional[str] = None,
        keep_online: bool = False,
        online_duration: int = 300,
    ) -> Optional[Dict[str, Any]]:
        api = GarenaClient(session)
        reg_upper = region.upper()

        def _gd(rj, k):
            if not rj:
                return None
            v = rj.get(str(k))
            if isinstance(v, dict) and "data" in v:
                return v["data"]
            if k in rj and not isinstance(rj[k], dict):
                return rj[k]
            if isinstance(v, dict):
                return v.get("data")
            return None

        release_v, game_version, login_url, gop_url, app_version = fetch_version_config(reg_upper, api.session)
        lang = "en" if reg_upper in ("BD", "IND") else Config.REGION_LANG.get(reg_upper, "en")

        for _attempt in range(3):
            try:
                sync_ts, sync_time_str = get_server_time()
                password = custom_password or generate_password(prefix)

                uid = api.register_account(password, gop_url, app_version)
                if not uid:
                    continue

                tok = api.grant_token(uid, password, gop_url, app_version)
                if not tok:
                    continue

                open_id = tok["open_id"]
                access_token = tok["access_token"]
                platform = tok.get("platform", 4)
                client_ip = random.choice(REGIONAL_IPS.get(reg_upper, REGIONAL_IPS["BD"]))
                device_id = f"Google|{uuid.uuid4()}"
                dev_tuple = COHESIVE_DEVICE_IND if reg_upper == "IND" else COHESIVE_DEVICE_BD
                _save_device_entry(uid, device_id, client_ip, dev_tuple=dev_tuple)
                _save_device_entry(open_id, device_id, client_ip, dev_tuple=dev_tuple)

                nick = generate_random_name(prefix)
                api.last_account_id = None
                api.last_nickname = nick
                mreg_ok = api.major_register(
                    release_v, access_token, open_id, nick, game_version, login_url, lang, sync_ts=sync_ts
                )
                if not mreg_ok:
                    continue
                nick = getattr(api, "last_nickname", nick) or nick

                res_json = None
                login_payload = b""
                for _login_att in range(3):
                    mp, lp = build_login_and_data_payloads(
                        access_token,
                        open_id,
                        platform,
                        game_version,
                        lang,
                        reg_upper,
                        client_ip,
                        device_id=device_id,
                        server_time_str=sync_time_str,
                    )
                    res_json = api.major_login(mp, login_url, release_v, sync_ts=sync_ts)
                    if res_json and (("8" in res_json) or (8 in res_json)):
                        login_payload = lp
                        break
                    time.sleep(0.05)

                if not res_json:
                    continue

                jwt_token = _gd(res_json, 8)
                server_url_raw = _gd(res_json, 10) or Config.DEFAULT_CLIENT_URLS.get(reg_upper)
                account_id = _gd(res_json, 1) or api.last_account_id

                if not jwt_token:
                    continue

                if not _gd(res_json, 10):
                    api.choose_region(reg_upper, jwt_token, login_url, release_v)
                    time.sleep(0.05)
                    for _login_att2 in range(3):
                        mp2, lp2 = build_login_and_data_payloads(
                            access_token,
                            open_id,
                            platform,
                            game_version,
                            lang,
                            reg_upper,
                            client_ip,
                            device_id=device_id,
                            server_time_str=sync_time_str,
                        )
                        res_json2 = api.major_login(mp2, login_url, release_v, sync_ts=sync_ts)
                        if res_json2 and (("10" in res_json2) or (10 in res_json2)):
                            res_json = res_json2
                            login_payload = lp2
                            break
                        time.sleep(0.05)

                    jwt_token = _gd(res_json, 8) or jwt_token
                    server_url_raw = _gd(res_json, 10) or server_url_raw
                    account_id = _gd(res_json, 1) or account_id

                if not server_url_raw:
                    continue

                if account_id:
                    _save_device_entry(str(account_id), device_id, client_ip, dev_tuple=dev_tuple)

                server_time = _gd(res_json, 21)
                aes_ak = _gd(res_json, 22)
                iv_i = _gd(res_json, 23)
                if "__RAW_HEX__" in res_json and "__OFFSET__" in res_json:
                    try:
                        _raw = bytes.fromhex(res_json["__RAW_HEX__"])[int(res_json["__OFFSET__"]):]
                        _off = 0
                        _rf = {}
                        while _off < len(_raw):
                            _tag, _off = decode_varint(_raw, _off)
                            if _tag is None:
                                break
                            _fn, _wt = _tag >> 3, _tag & 7
                            if _wt == 0:
                                _, _off = decode_varint(_raw, _off)
                            elif _wt == 2:
                                _ln, _off = decode_varint(_raw, _off)
                                if _ln is None or _off + _ln > len(_raw):
                                    break
                                _rf[_fn] = _raw[_off:_off + _ln]
                                _off += _ln
                            elif _wt == 1:
                                _off += 8
                            elif _wt == 5:
                                _off += 4
                            else:
                                break
                        if isinstance(_rf.get(22), (bytes, bytearray)) and len(_rf[22]) == 16:
                            aes_ak = _rf[22]
                        if isinstance(_rf.get(23), (bytes, bytearray)) and len(_rf[23]) == 16:
                            iv_i = _rf[23]
                    except Exception:
                        pass

                ak_bytes = aes_ak if isinstance(aes_ak, (bytes, bytearray)) else b""
                iv_bytes = iv_i if isinstance(iv_i, (bytes, bytearray)) else b""
                ak_hex = (
                    ak_bytes.hex()
                    if ak_bytes
                    else (
                        str(aes_ak).encode("latin1").hex()
                        if isinstance(aes_ak, str) and len(aes_ak) == 16
                        else (str(aes_ak) if aes_ak else "")
                    )
                )
                iv_hex = (
                    iv_bytes.hex()
                    if iv_bytes
                    else (
                        str(iv_i).encode("latin1").hex()
                        if isinstance(iv_i, str) and len(iv_i) == 16
                        else (str(iv_i) if iv_i else "")
                    )
                )
                st_val = int(server_time) if (server_time and str(server_time).isdigit()) else sync_ts

                level = 1
                exp = 0
                func_addrs = "202.81.106.94:39699"
                info_addrs = "202.81.106.13:39801"
                bio_ok = False
                online_status = "OFFLINE"

                if active_mode:
                    try:
                        ld_data = api.get_login_data(
                            login_payload, jwt_token, server_url_raw, release_v, sync_ts=sync_ts
                        )
                        if ld_data:
                            def _gf(f, d=None):
                                v = ld_data.get(str(f), {}).get("data")
                                return v if v is not None else d

                            level = int(_gf(6, 2) or 2)
                            exp = int(_gf(7, 48) or 48)
                            nick = _gf(4, nick) or nick
                            func_addrs = _gf(14, func_addrs) or func_addrs
                            info_addrs = _gf(32, info_addrs) or info_addrs
                            acc_id_ld = _gf(1)
                            if acc_id_ld:
                                account_id = acc_id_ld
                        else:
                            level = 2
                            exp = 48
                    except Exception:
                        level = 2
                        exp = 48

                    try:
                        api.choose_newbie_choice(access_token, jwt_token, login_url, release_v)
                    except Exception:
                        pass

                    if bio_text:
                        bio_ok = api.update_bio(
                            jwt_token, bio_text, server_url=server_url_raw, region=reg_upper, release_version=release_v
                        )

                    if keep_online and func_addrs and ":" in str(func_addrs) and account_id and ak_hex and iv_hex:
                        try:
                            ip, port = str(func_addrs).split(":", 1)
                            s = socket.create_connection((ip, int(port)), timeout=4)
                            _tune_tcp_socket(s)
                            auth_hex = build_auth_token(
                                account_id,
                                jwt_token,
                                st_val,
                                bytes.fromhex(ak_hex),
                                bytes.fromhex(iv_hex),
                                mode="online",
                            )
                            s.sendall(bytes.fromhex(auth_hex))
                            register_tcp_socket(s, duration=online_duration)
                            online_status = f"ONLINE ({online_duration}s)"
                        except Exception:
                            online_status = "CONNECT_FAILED"

                    record = {
                        "uid": str(uid),
                        "password": password,
                        "account_id": str(account_id or ""),
                        "name": nick,
                        "open_id": open_id,
                        "region": reg_upper,
                        "client_version": game_version,
                        "date_created": now_str(),
                        "jwt_token": jwt_token,
                        "server_url": server_url_raw,
                        "functional_addrs": func_addrs,
                        "informational_addrs": info_addrs,
                        "access_token": access_token,
                        "server_time": st_val,
                        "aes_ak": ak_hex,
                        "iv_i": iv_hex,
                        "activation": True,
                        "activated": True,
                        "status": "ACTIVE",
                        "online_status": online_status,
                        "password_source": "custom" if custom_password else "generated",
                        "level": level,
                        "exp": exp,
                        "bio": bio_text if bio_ok else None,
                        "bio_status": bio_ok,
                    }
                else:
                    record = {
                        "uid": str(uid),
                        "password": password,
                        "account_id": str(account_id or ""),
                        "name": nick,
                        "open_id": open_id,
                        "region": reg_upper,
                        "client_version": game_version,
                        "date_created": now_str(),
                        "jwt_token": jwt_token,
                        "server_url": server_url_raw,
                        "functional_addrs": func_addrs,
                        "informational_addrs": info_addrs,
                        "access_token": access_token,
                        "server_time": st_val,
                        "aes_ak": ak_hex,
                        "iv_i": iv_hex,
                        "activation": False,
                        "activated": False,
                        "status": "NON-ACTIVE",
                        "online_status": "OFFLINE",
                        "password_source": "custom" if custom_password else "generated",
                        "level": 1,
                        "exp": 0,
                        "bio": None,
                        "bio_status": False,
                    }

                _save_account_record(record, output_filename)
                return record

            except Exception:
                time.sleep(0.15)

        return None

    @classmethod
    def generate_batch(
        cls,
        count: int = 4,
        region: str = "BD",
        prefix: str = "JISAN",
        active_mode: bool = True,
        callback=None,
        max_workers: int = 4,
        bio_text: Optional[str] = None,
        keep_online: bool = False,
        output_filename: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        workers = max(1, min(int(max_workers or 1), max(1, count)))

        if callback:
            mode_label = "Active" if active_mode else "Non-Active"
            callback(f"Initializing JISAN {mode_label} Guest Generation ({count} accounts, Region: {region})...")

        def _worker_task() -> Optional[Dict[str, Any]]:
            return cls.create_one(
                region=region,
                prefix=prefix,
                active_mode=active_mode,
                bio_text=bio_text,
                keep_online=keep_online,
                output_filename=output_filename,
            )

        for _round in range(3):
            remaining = count - len(results)
            if remaining <= 0:
                break
            with ThreadPoolExecutor(max_workers=min(workers, remaining)) as executor:
                futures = [executor.submit(_worker_task) for _ in range(remaining)]
                for fut in as_completed(futures):
                    try:
                        acc = fut.result()
                    except Exception:
                        acc = None
                    if acc:
                        results.append(acc)
                        if callback:
                            callback(
                                f"[Account {len(results)}/{count}] Created: {acc.get('name')} | "
                                f"UID: {acc.get('uid')} | Game ID: {acc.get('account_id')} | Status: {acc.get('status')}"
                            )
                    else:
                        if callback:
                            callback(f"Account slot failed, retrying ({len(results)}/{count} ready)...")

        if callback:
            callback(f"Generated {len(results)}/{count} JISAN accounts successfully.")
        return results


if __name__ == "__main__":
    print("=" * 60)
    print("  JISAN SQUAD BR RANK GLORY — GUEST ACCOUNT GENERATOR")
    print("=" * 60)

    def _print_cb(msg):
        print(f"[*] {msg}")

    res = AccountGenerator.generate_batch(count=4, region="BD", prefix="JISAN", callback=_print_cb)
    print(f"\nCompleted! Generated {len(res)} accounts.")
    for r in res:
        print(f"UID: {r['uid']} | Game ID: {r['account_id']} | Password: {r['password']} | Name: {r['name']}")