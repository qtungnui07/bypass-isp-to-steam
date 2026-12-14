#!/usr/bin/env python3
"""
SteamVN App — GUI điều khiển proxy bypass Steam.

Thành phần:
- Engine proxy bypass DPI (như steam_proxy.py, chạy trong thread riêng, cổng 8327)
- Control server (cổng 8328) phục vụ giao diện gui.html + JSON API:
    GET  /api/status          trạng thái + thống kê
    GET  /api/logs?after=n    log mới (tăng dần)
    POST /api/sysproxy        bật/tắt proxy hệ thống {on: bool}
    POST /api/steam           mở Steam {mode: "web"|"client"}
    POST /api/exit            thoát (tắt proxy hệ thống rồi thoát)
- Cửa sổ GUI mở bằng Thorium --app (trông như app native)

Khởi động: SteamVN.bat -> pythonw app.py -> GUI tự mở.
Nếu app đã chạy sẵn, lần chạy sau chỉ mở thêm cửa sổ GUI rồi thoát.
"""
import collections
import ctypes
import ctypes.wintypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import winreg
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Khi đóng gói exe (PyInstaller --onefile): tài nguyên (gui/) nằm trong _MEIPASS,
# còn file ghi ra (log/pid) đặt cạnh file exe để chạy portable thật sự.
if getattr(sys, "frozen", False):
    RES_DIR = sys._MEIPASS
    WORK_DIR = os.path.dirname(sys.executable)
else:
    RES_DIR = os.path.dirname(os.path.abspath(__file__))
    WORK_DIR = RES_DIR
DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SteamVN")
LOG_PATH = os.path.join(WORK_DIR, "proxy.log")
PID_PATH = os.path.join(WORK_DIR, "app.pid")
GUI_DIR = os.path.join(RES_DIR, "gui")

PROXY_PORT = 8327
CTRL_PORT = 8328
FRAG_DELAY = float(os.environ.get("STEAMVN_FRAG_DELAY", "0.04"))
SINGLE_INSTANCE_MUTEX = "SteamVN_App_SingleInstance"

THORIUM = os.path.expandvars(r"%LOCALAPPDATA%\Thorium\Application\thorium.exe")
STEAM_EXE = r"C:\Program Files (x86)\Steam\steam.exe"

FRAG_SUFFIXES = (
    "steampowered.com",
    "steamcommunity.com",
    "steamstatic.com",
    "steamcontent.com",
    "akamaized.net",
)

# ---------------- trạng thái chung ----------------
_log_lock = threading.Lock()
_log_ring = collections.deque(maxlen=400)
_log_seq = 0
_stats_lock = threading.Lock()
STATS = {"conns": 0, "bytes": 0, "started": time.time()}
ENGINE_BOUND = False


def log(msg):
    global _log_seq
    line = time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg
    with _log_lock:
        _log_seq += 1
        _log_ring.append({
            "i": _log_seq,
            "t": time.strftime("%H:%M:%S"),
            "text": msg,
        })
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
                f.write(line + "\n")
        except OSError:
            pass


def add_bytes(n):
    with _stats_lock:
        STATS["bytes"] += n


# ---------------- engine proxy (bypass DPI) ----------------
def needs_frag(host):
    h = host.lower().rstrip(".")
    return any(h == s or h.endswith("." + s) for s in FRAG_SUFFIXES)


_doh_cache = {}
_doh_lock = threading.Lock()
_DOH_ENDPOINTS = ("https://cloudflare-dns.com/dns-query",
                  "https://dns.google/resolve")


def _is_loopback_ip(ip):
    return ip.startswith("127.") or ip in ("::1", "0.0.0.0", "::")


def _doh_query(host, rtype):
    q = urllib.parse.urlencode({"name": host, "type": rtype})
    want = 1 if rtype == "A" else 28
    for base in _DOH_ENDPOINTS:
        try:
            req = urllib.request.Request(
                base + "?" + q, headers={"accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.loads(r.read().decode())
            ips = [a["data"] for a in data.get("Answer", [])
                   if a.get("type") == want]
            if ips:
                return ips
        except Exception:
            continue
    return []


def _doh_resolve(host, port):
    ips = _doh_query(host, "A")
    if ips:
        return socket.AF_INET, (ips[0], port)
    ips = _doh_query(host, "AAAA")
    if ips:
        return socket.AF_INET6, (ips[0], port)
    raise OSError("DoH khong phan giai duoc %s" % host)


def _system_resolve(host, port):
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    if not infos:
        raise OSError("khong phan giai duoc dia chi")
    v4 = [i for i in infos if i[0] == socket.AF_INET]
    info = v4[0] if v4 else infos[0]
    if _is_loopback_ip(info[4][0]):
        raise OSError("DNS he thong tra loopback (bi poison)")
    return info[0], info[4]


def resolve(host, port):
    """Phan giai ten mien chong DNS dau doc. Domain Steam (can bypass) uu
    tien DoH vi DNS he thong cua ISP vua poison vua chap chon; neu moi
    nguon deu loi thi dung IP da cache truoc do (du het han)."""
    now = time.time()
    with _doh_lock:
        ent = _doh_cache.get(host)
        if ent and ent[0] > now:
            ip = ent[1]
            return (socket.AF_INET6 if ":" in ip else socket.AF_INET), (ip, port)
    order = (_doh_resolve, _system_resolve) if needs_frag(host) else (_system_resolve, _doh_resolve)
    for fn in order:
        try:
            family, addr = fn(host, port)
            with _doh_lock:
                _doh_cache[host] = (now + 300.0, addr[0])
            return family, addr
        except Exception:
            continue
    with _doh_lock:
        ent = _doh_cache.get(host)
    if ent:
        ip = ent[1]
        return (socket.AF_INET6 if ":" in ip else socket.AF_INET), (ip, port)
    raise OSError("khong phan giai duoc %s" % host)

def recv_first_record(sock, prelude=b""):
    buf = prelude

    def complete(b):
        return len(b) >= 5 and len(b) >= 5 + int.from_bytes(b[3:5], "big")

    if complete(buf):
        return buf
    deadline = time.time() + 3.0
    while time.time() < deadline:
        try:
            chunk = sock.recv(65536)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
        if complete(buf):
            break
    return buf


def pipe(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            add_bytes(len(data))
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def handle_connect(client, host, port, initial=b""):
    up = None
    try:
        try:
            family, addr = resolve(host, port)
        except Exception as e:
            log("DNS loi %s: %r" % (host, e))
            client.sendall(b"HTTP/1.1 502 DNS failed\r\nContent-Length: 0\r\n\r\n")
            return
        # Edge Steam chập chờn ở tầng IP (gói bị drop ngẫu nhiên) ->
        # thử lại vài lần với timeout ngắn thay vì bỏ cuộc ngay.
        up = None
        last_err = None
        for _attempt in range(4):
            sock = None
            try:
                sock = socket.socket(family, socket.SOCK_STREAM)
                sock.settimeout(5)
                sock.connect(addr)
                up = sock
                break
            except Exception as e:
                last_err = e
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                time.sleep(0.3)
        if up is None:
            log("Ket noi loi %s (%s): %r" % (host, addr[0], last_err))
            client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            return
        up.settimeout(None)
        client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        with _stats_lock:
            STATS["conns"] += 1

        if needs_frag(host):
            log("BYPASS %s (%s)" % (host, addr[0]))
            first = recv_first_record(client, initial)
            if first:
                up.sendall(first[:1])
                time.sleep(FRAG_DELAY)
                up.sendall(first[1:])
        elif initial:
            up.sendall(initial)

        t1 = threading.Thread(target=pipe, args=(client, up), daemon=True)
        t2 = threading.Thread(target=pipe, args=(up, client), daemon=True)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
    except OSError:
        pass
    finally:
        for s in (client, up):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass


def handle(conn):
    conn.settimeout(30)
    try:
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                return
            buf += chunk
            if len(buf) > 65536:
                return
        head, rest = buf.split(b"\r\n\r\n", 1)
        request_line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        parts = request_line.split()
        if len(parts) < 2:
            return
        method = parts[0].upper()
        target = parts[1]
    except OSError:
        return
    finally:
        try:
            conn.settimeout(None)
        except OSError:
            pass
    if "/proxy.pac" in target:
        # WinINET/Chromium tải PAC để biết domain nào đi qua proxy.
        body = PAC_TEXT.encode()
        conn.sendall(b"HTTP/1.1 200 OK\r\n"
                     b"Content-Type: application/x-ns-proxy-autoconfig\r\n"
                     b"Content-Length: " + str(len(body)).encode()
                     + b"\r\nConnection: close\r\n\r\n" + body)
        return
    if method == "CONNECT":
        host, _, ports = target.rpartition(":")
        try:
            port = int(ports)
        except ValueError:
            return
        if host:
            handle_connect(conn, host, port, rest)
    else:
        handle_plain(conn, method, target, head, rest)


def handle_plain(client, method, url, head_block, rest):
    try:
        dummy, hostpart = url.split("//", 1)
        slash = hostpart.find("/")
        if slash == -1:
            hostport, path = hostpart, "/"
        else:
            hostport, path = hostpart[:slash], hostpart[slash:]
    except Exception:
        client.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        return
    host, port = hostport, 80
    if ":" in hostport:
        host, p = hostport.rsplit(":", 1)
        port = int(p)
    try:
        family, addr = resolve(host, port)
        up = socket.socket(family, socket.SOCK_STREAM)
        up.settimeout(15)
        up.connect(addr)
    except Exception as e:
        log("HTTP loi %s: %r" % (host, e))
        client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        return
    lines = head_block.decode("latin-1").split("\r\n")
    lines[0] = method + " " + path + " HTTP/1.1"
    up.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
    if rest:
        up.sendall(rest)
    t1 = threading.Thread(target=pipe, args=(client, up), daemon=True)
    t2 = threading.Thread(target=pipe, args=(up, client), daemon=True)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    for s in (client, up):
        try:
            s.close()
        except OSError:
            pass


ENGINE_ON = True
ENGINE_SRV = None


def engine_loop():
    global ENGINE_ON, ENGINE_BOUND, ENGINE_SRV
    while True:
        if not ENGINE_ON:
            time.sleep(0.25)
            continue
        if port_in_use(PROXY_PORT):
            log("Engine: cong %d da co proxy chay san (dung chung)" % PROXY_PORT)
            return
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", PROXY_PORT))
            srv.listen(128)
        except OSError as e:
            # 8327 bị chiếm bởi steam_proxy.py headless (chế độ bat) -> dùng chung.
            log("Engine: cong %d da co proxy chay san (dung chung): %r"
                % (PROXY_PORT, e))
            return
        ENGINE_BOUND = True
        ENGINE_SRV = srv
        log("Engine bypass: BAT (127.0.0.1:%d, frag %.0f ms)"
            % (PROXY_PORT, FRAG_DELAY * 1000))
        try:
            while True:
                conn, _ = srv.accept()
                threading.Thread(target=handle, args=(conn,), daemon=True).start()
        except OSError:
            pass
        try:
            srv.close()
        except OSError:
            pass
        ENGINE_BOUND = False
        ENGINE_SRV = None
        if ENGINE_ON:
            log("Engine: socket bi dong bat ngo, thu lai sau 1 giay")
            time.sleep(1)


def set_engine(on):
    """Bật/tắt engine bypass. Tắt engine thì tự tắt proxy hệ thống
    (nếu còn bật) để không làm gãy mạng của các app khác."""
    global ENGINE_ON
    ENGINE_ON = bool(on)
    if on:
        log("Engine bypass: BAT")
    else:
        srv = ENGINE_SRV
        if srv is not None:
            try:
                srv.close()  # accept loop sẽ thấy OSError rồi dừng lại
            except OSError:
                pass
        if get_sysproxy():
            set_sysproxy(False)
            log("Engine OFF -> tu dong tat proxy he thong (tranh gay mang)")
        log("Engine bypass: TAT")


# ---------------- proxy hệ thống (WinINET, native) ----------------
_INET = ctypes.windll.wininet if os.name == "nt" else None
_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
_RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE_NAME = "SteamVN proxy cleanup"
_PAC_URL = "http://127.0.0.1:%d/proxy.pac" % PROXY_PORT

# PAC: chỉ domain Steam đi qua proxy local; mọi traffic khác DIRECT
# (trước đây bật proxy tĩnh làm TOÀN BỘ web chậm + một số site lỗi).
PAC_TEXT = """function FindProxyForURL(url, host) {
    host = host.toLowerCase();
    var domains = [%s];
    for (var i = 0; i < domains.length; i++) {
        var d = domains[i];
        if (host === d || host.slice(-(d.length + 1)) === "." + d)
            return "PROXY 127.0.0.1:%d";
    }
    return "DIRECT";
}
""" % (", ".join('"%s"' % s for s in FRAG_SUFFIXES), PROXY_PORT)


def set_sysproxy(on):
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0, winreg.KEY_SET_VALUE)
    try:
        if on:
            # Dùng PAC: chỉ domain Steam đi qua proxy, mọi traffic khác DIRECT.
            winreg.SetValueEx(key, "AutoConfigURL", 0, winreg.REG_SZ, _PAC_URL)
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            try:
                winreg.DeleteValue(key, "ProxyServer")
            except FileNotFoundError:
                pass
        else:
            try:
                winreg.DeleteValue(key, "AutoConfigURL")
            except FileNotFoundError:
                pass
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
    finally:
        winreg.CloseKey(key)
    if _INET:
        _INET.InternetSetOptionW(None, 95, None, 0)  # SETTINGS_CHANGED
        _INET.InternetSetOptionW(None, 11, None, 0)  # REFRESH


def get_sysproxy():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH)
    except OSError:
        return False
    try:
        try:
            enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if enable:
                return True
        except FileNotFoundError:
            pass
        try:
            cfg, _ = winreg.QueryValueEx(key, "AutoConfigURL")
            return str(cfg).strip().lower() == _PAC_URL
        except FileNotFoundError:
            return False
    finally:
        winreg.CloseKey(key)


def watchdog_mode(pid):
    """Tiến trình canh app chính: khi app chết (kể cả bị kill ngang,
    crash) thì tự trả proxy hệ thống về mặc định."""
    SYNCHRONIZE = 0x00100000
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD,
                                     ctypes.wintypes.BOOL,
                                     ctypes.wintypes.DWORD]
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        # app đã chết trước khi watchdog kịp chạy
        time.sleep(1.0)
        cleanup_stale_proxy()
        return
    try:
        while kernel32.WaitForSingleObject(handle, 2000) != 0:
            pass  # WAIT_TIMEOUT -> tiếp tục chờ
    finally:
        kernel32.CloseHandle(handle)
    time.sleep(0.5)  # cho OS đóng socket engine trước khi kiểm tra
    cleaned = cleanup_stale_proxy()
    log("Watchdog: app da tat, "
        + ("da tra proxy he thong ve mac dinh" if cleaned else "khong can lam gi"))


def spawn_watchdog(parent_pid):
    """Khởi động tiến trình canh (chạy song song, ẩn hoàn toàn)."""
    try:
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--watchdog", str(parent_pid)]
        else:
            cmd = [sys.executable, os.path.join(RES_DIR, "app.py"),
                   "--watchdog", str(parent_pid)]
        subprocess.Popen(cmd, creationflags=0x08000000, close_fds=True)
    except Exception:
        pass


def cleanup_stale_proxy():
    """Tắt proxy hệ thống nếu nó trỏ về engine của SteamVN mà engine không chạy.
    Đây là fix cho lỗi 'restart máy bị no internet': proxy còn bật trong
    registry nhưng app không chạy -> trình duyệt đi vào proxy chết."""
    if port_in_use(PROXY_PORT):
        return False  # engine đang chạy thật
    stale = False
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH)
    except OSError:
        return False
    try:
        try:
            cfg, _ = winreg.QueryValueEx(key, "AutoConfigURL")
            if str(cfg).strip().lower() == _PAC_URL:
                stale = True
        except FileNotFoundError:
            pass
        try:
            enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if enable:
                try:
                    server, _ = winreg.QueryValueEx(key, "ProxyServer")
                    if str(server).strip() == "127.0.0.1:%d" % PROXY_PORT:
                        stale = True
                except FileNotFoundError:
                    pass
        except FileNotFoundError:
            pass
    finally:
        winreg.CloseKey(key)
    if stale:
        set_sysproxy(False)
    return stale


def ensure_logon_cleanup():
    """Đăng ký (idempotent, HKCU) việc tự dọn proxy lúc đăng nhập Windows."""
    if getattr(sys, "frozen", False):
        cmd = '"%s" --cleanup' % sys.executable
    else:
        cmd = '"%s" "%s" --cleanup' % (sys.executable, os.path.join(RES_DIR, "app.py"))
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY_PATH, 0,
                             winreg.KEY_SET_VALUE)
        winreg.SetValueEx(key, _RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
        winreg.CloseKey(key)
    except OSError:
        pass


# ---------------- launcher ----------------
def is_process_running(name):
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + name],
                              capture_output=True, text=True, timeout=10).stdout
        return name.lower() in out.lower()
    except Exception:
        return False


def launch_gui_window():
    if not os.path.exists(THORIUM):
        log("Khong tim thay Thorium: %s" % THORIUM)
        return
    subprocess.Popen([
        THORIUM,
        "--app=http://127.0.0.1:%d/" % CTRL_PORT,
        "--user-data-dir=%s" % os.path.join(DATA_DIR, "guiprofile"),
        "--window-size=1280,720",
        "--no-first-run", "--no-default-browser-check",
    ], close_fds=True)
    log("Da mo cua so SteamVN")


def _gui_pids():
    """PID các process thorium chạy profile của cửa sổ GUI.
    Nhận diện theo profile (user-data-dir) chứ không theo tiêu đề cửa sổ —
    tránh nhầm các cửa sổ khác cũng tên "SteamVN" (vd: thư mục trong Explorer)."""
    return _pids_by_profile_dir(os.path.join(DATA_DIR, "guiprofile"))


def close_all_gui_windows():
    """Đóng mọi cửa sổ GUI còn sót (thuộc profile guiprofile)."""
    pids = _gui_pids()
    if not pids:
        return 0
    user32 = ctypes.windll.user32
    hwnds = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd):
            hwnds.append(hwnd)
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        return 0
    for hwnd in hwnds:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    if hwnds:
        log("Dong %d cua so GUI cu" % len(hwnds))
        time.sleep(1.0)  # cho Thorium kịp thoát, giải phóng profile
    return len(hwnds)


def _bring_to_front(hwnd):
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    # Thức tấn cửa sổ (Windows chặn SetForegroundWindow từ process nền)
    user32.keybd_event(0x12, 0, 0, 0)        # Alt xuống
    user32.SetForegroundWindow(hwnd)
    user32.keybd_event(0x12, 0, 2, 0)        # Alt lên


def api_focus_gui():
    """Cửa sổ GUI còn mở -> focus; đã đóng -> mở lại. Không bao giờ mở 2 cửa sổ."""
    if focus_windows_of_pids(_gui_pids()):
        log("Focus cua so SteamVN (dang mo san)")
        return {"ok": True, "action": "focus"}
    launch_gui_window()
    return {"ok": True, "action": "open"}


def port_in_use(port):
    """Kiểm tra cổng đã có ai đó đang lắng nghe chưa.
    (Trên Windows, SO_REUSEADDR cho phép bind trùm cổng đang LISTEN —
    nên phải dò bằng connect thay vì dựa vào bind lỗi.)"""
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=0.5)
        s.close()
        return True
    except OSError:
        return False


def acquire_single_instance():
    """Named mutex chuẩn của Windows: chỉ 1 instance app được chạy."""
    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW(None, True, SINGLE_INSTANCE_MUTEX)
    return kernel32.GetLastError() != ERROR_ALREADY_EXISTS


def focus_via_running_instance():
    """Yêu cầu instance đang chạy focus/mở lại cửa sổ GUI."""
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:%d/api/focus" % CTRL_PORT,
            data=b"{}", headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=4).read()
        log("App da chay san -> yeu cau focus/mo lai cua so GUI")
    except Exception:
        log("App da chay san (khong goi duoc /api/focus)")


def _pids_by_profile_dir(profile_dir):
    """PID các process thorium chạy với user-data-dir cho trước (qua wmic).
    Cần vì browser của cửa sổ Steam Web có thể do lần chạy trước spawn,
    Popen của lần hiện tại sẽ exit sớm (handoff)."""
    marker = profile_dir.lower()
    try:
        out = subprocess.run(
            ["wmic", "process", "where", "name='thorium.exe'",
             "get", "ProcessId,CommandLine"],
            capture_output=True, text=True, timeout=6).stdout
    except Exception:
        return set()
    pids = set()
    for line in out.splitlines():
        if marker in line.lower():
            parts = line.strip().split()
            if parts and parts[-1].isdigit():
                pids.add(int(parts[-1]))
    return pids


def focus_windows_of_pids(pids):
    """Tìm cửa sổ visible thuộc các PID này và đưa lên trước."""
    if not pids:
        return False
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(hwnd, title, 64)
            if title.value:
                found.append(hwnd)
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        return False
    if not found:
        return False
    _bring_to_front(found[0])
    return True


def open_steam_web():
    if not os.path.exists(THORIUM):
        log("Khong tim thay Thorium: %s" % THORIUM)
        return
    # Chống spam: browser Steam Web còn đang chạy (cửa sổ còn mở) -> focus,
    # tuyệt đối không mở thêm cửa sổ mới.
    pids = _pids_by_profile_dir(os.path.join(DATA_DIR, "profile"))
    if pids and focus_windows_of_pids(pids):
        log("Steam Web: dang mo san -> focus cua so cu")
        return
    subprocess.Popen([
        THORIUM,
        "--app=https://store.steampowered.com/",
        "--user-data-dir=%s" % os.path.join(DATA_DIR, "profile"),
        "--proxy-server=127.0.0.1:%d" % PROXY_PORT,
        "--no-first-run", "--no-default-browser-check",
    ], close_fds=True)
    log("Mo Steam Web (cua so rieng, qua bypass)")


def open_steam_client():
    set_sysproxy(True)
    if is_process_running("steam.exe"):
        log("Steam client: proxy he thong ON (Steam dang chay - "
            "neu tab Store khong load thi restart Steam)")
    elif os.path.exists(STEAM_EXE):
        subprocess.Popen([STEAM_EXE], close_fds=True)
        log("Steam client: da khoi dong Steam + proxy he thong ON")
    else:
        log("Khong tim thay Steam client: %s" % STEAM_EXE)


# ---------------- control server ----------------
def api_status():
    with _stats_lock:
        stats = dict(STATS)
    return {
        "ok": True,
        "sysproxy": get_sysproxy(),
        "engine": ENGINE_BOUND,
        "conns": stats["conns"],
        "bytes": stats["bytes"],
        "uptime": int(time.time() - stats["started"]),
        "frag_ms": int(FRAG_DELAY * 1000),
        "port": PROXY_PORT,
    }


def api_logs(after):
    with _log_lock:
        lines = [e for e in _log_ring if e["i"] > after]
        last = _log_seq
    return {"lines": lines, "last": last}


_GUI_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


class CtrlHandler(BaseHTTPRequestHandler):
    server_version = "SteamVN/2.0"

    def log_message(self, fmt, *args):  # tắt log spam stderr (pythonw)
        pass

    def _send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj):
        self._send(200, obj, "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)
        route = path[0]
        params = {}
        if len(path) == 2:
            for kv in path[1].split("&"):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    params[k] = v
        gui = _GUI_FILES.get(route)
        if gui is not None:
            try:
                with open(os.path.join(GUI_DIR, gui[0]), "rb") as f:
                    self._send(200, f.read(), gui[1])
            except OSError as e:
                self._send(500, str(e).encode(), "text/plain")
        elif route == "/api/status":
            self._json(api_status())
        elif route == "/api/logs":
            try:
                after = int(params.get("after", "-1"))
            except ValueError:
                after = -1
            self._json(api_logs(after))
        else:
            self._send(404, b'{"ok":false}', "application/json")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        if self.path == "/api/sysproxy":
            on = bool(body.get("on"))
            set_sysproxy(on)
            log("Proxy he thong: %s" % ("ON" if on else "OFF"))
            self._json({"ok": True, "sysproxy": on})
        elif self.path == "/api/engine":
            on = bool(body.get("on"))
            set_engine(on)
            self._json({"ok": True, "running": on, "engine": on})
        elif self.path == "/api/focus":
            self._json(api_focus_gui())
        elif self.path == "/api/steam":
            mode = body.get("mode", "web")
            if mode == "client":
                open_steam_client()
            else:
                open_steam_web()
            self._json({"ok": True})
        elif self.path == "/api/exit":
            set_sysproxy(False)
            log("Thoat app - da tat proxy he thong")
            self._json({"ok": True})
            threading.Timer(0.5, self._exit_sequence).start()
        else:
            self._send(404, b'{"ok":false}', "application/json")

    @staticmethod
    def _exit_sequence():
        # Thoát sạch: đóng cửa sổ GUI, xóa pid file, thoát process.
        close_all_gui_windows()
        try:
            os.remove(PID_PATH)
        except OSError:
            pass
        os._exit(0)


class CtrlServer(ThreadingHTTPServer):
    """allow_reuse_address = False: trên Windows, SO_REUSEADDR cho phép
    bind trùm cổng đang LISTEN (hijack) — phải tắt để bind lỗi đúng."""
    allow_reuse_address = False
    daemon_threads = True


def main():
    # Chế độ chạy lúc đăng nhập Windows: dọn proxy còn sót.
    if "--cleanup" in sys.argv:
        cleaned = cleanup_stale_proxy()
        log("Cleanup luc dang nhap: "
            + ("da tat proxy he thong cu" if cleaned else "khong can lam gi"))
        return

    # Chế độ watchdog: canh app chính, app chết là dọn proxy.
    if "--watchdog" in sys.argv:
        try:
            idx = sys.argv.index("--watchdog")
            watchdog_mode(int(sys.argv[idx + 1]))
        except (ValueError, IndexError):
            pass
        return

    # Single-instance: mutex + dò cổng. Instance thứ hai chỉ focus
    # cửa sổ đang có, tuyệt đối không mở thêm cửa sổ mới.
    if not acquire_single_instance():
        focus_via_running_instance()
        return
    if port_in_use(CTRL_PORT):
        focus_via_running_instance()
        return
    try:
        srv = CtrlServer(("127.0.0.1", CTRL_PORT), CtrlHandler)
    except OSError as e:
        log("Khong bind duoc cong %d: %r" % (CTRL_PORT, e))
        focus_via_running_instance()
        return

    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(PID_PATH, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass

    log("SteamVN App khoi dong (control :%d, proxy :%d)"
        % (CTRL_PORT, PROXY_PORT))
    ensure_logon_cleanup()
    spawn_watchdog(os.getpid())
    threading.Thread(target=engine_loop, daemon=True).start()
    srv.daemon_threads = True
    # Đóng cửa sổ GUI cũ (nếu còn) rồi mở đúng 1 cửa sổ mới — không tích tụ.
    close_all_gui_windows()
    launch_gui_window()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
