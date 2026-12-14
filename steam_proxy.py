#!/usr/bin/env python3
"""
SteamVN proxy local — vào Steam khi ISP chặn bằng SNI/DPI.

Cách ISP chặn: đọc tên miền trong gói TLS ClientHello (trường SNI), thấy
"steampowered.com"/"steamcommunity.com" là bắn TCP RST.

Cách vượt: proxy CONNECT local. Với các domain của Steam, ClientHello của trình
duyệt sẽ được proxy gửi lại thành 2 đoạn: byte đầu tiên, nghỉ FRAG_DELAY giây,
rồi phần còn lại. DPI không đọc được SNI theo cách này -> không bị reset.
Chứng chỉ SSL của Steam vẫn là chứng chỉ thật (passthrough, không MITM) nên đăng nhập,
mua hàng đều bình thường.

Chỉ stdlib Python, không cần admin, không driver, không đổi DNS hệ thống.
"""
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 8327

# Khoảng nghỉ (giây) giữa byte đầu tiên và phần còn lại của ClientHello.
# Nếu ISP nâng cấp DPI và bị chặn lại, tăng giá trị này (vd 0.35).
FRAG_DELAY = float(os.environ.get("STEAMVN_FRAG_DELAY", "0.04"))

# Các domain được áp dụng chia gói (tự động gồm cả subdomain).
FRAG_SUFFIXES = (
    "steampowered.com",
    "steamcommunity.com",
    "steamstatic.com",
    "steamcontent.com",
    "akamaized.net",
)

# PAC: chỉ domain Steam đi qua proxy local; mọi traffic khác DIRECT.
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
""" % (", ".join('"%s"' % s for s in FRAG_SUFFIXES), LISTEN_PORT)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(APP_DIR, "proxy.log")
PID_PATH = os.path.join(APP_DIR, "proxy.pid")

_log_lock = threading.Lock()


def log(msg):
    line = time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg
    with _log_lock:
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
                f.write(line + "\n")
        except OSError:
            pass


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
    """Đọc trọn TLS record đầu tiên (ClientHello) mà trình duyệt gửi lên."""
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

        if needs_frag(host):
            # Chiến thuật bypass DPI: gửi byte đầu tiên của ClientHello
            # đi một mình, nghỉ một nhịp rồi gửi phần còn lại.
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


def handle_plain(client, method, url, head_block, rest):
    # Request dạng http://host/path (hiếm khi trình duyệt dùng khi có proxy).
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
        if not host:
            return
        handle_connect(conn, host, port, rest)
    else:
        handle_plain(conn, method, target, head, rest)


def port_in_use(port):
    """Dò cổng bằng connect (SO_REUSEADDR trên Windows cho phép bind trùm
    cổng đang LISTEN nên không thể dựa vào bind lỗi)."""
    try:
        s = socket.create_connection((LISTEN_HOST, port), timeout=0.5)
        s.close()
        return True
    except OSError:
        return False


def main():
    if port_in_use(LISTEN_PORT):
        log("Cong %d da co proxy chay san (dung chung)" % LISTEN_PORT)
        sys.exit(0)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((LISTEN_HOST, LISTEN_PORT))
    except OSError as e:
        # Proxy đã chạy từ lần trước -> thoát yên lặng để app vẫn hoạt động.
        log("Khong mo duoc cong %d: %r (proxy dang chay roi?)" % (LISTEN_PORT, e))
        sys.exit(0)
    srv.listen(128)
    try:
        with open(PID_PATH, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    log("SteamVN proxy san sang tai http://%s:%d (frag delay %.0f ms)"
        % (LISTEN_HOST, LISTEN_PORT, FRAG_DELAY * 1000))
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            break
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
