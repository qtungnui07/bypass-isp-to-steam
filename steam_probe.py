"""
Probe different DPI-bypass strategies against FPT's SNI-based block of Steam.
Each test does a real TLS handshake to the Steam edge IP and reports whether
the connection survives and whether Steam content actually loads.
"""
import ssl
import socket
import time

STORE_IP = "23.15.142.182"   # store.steampowered.com edge (from 1.1.1.1)
COMM_IP = "23.15.140.216"     # steamcommunity.com edge
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


def hr(title):
    print("\n" + "=" * 10 + " " + title + " " + "=" * 10, flush=True)


def tls_probe(ip, sni, frag_at=None, delay=0.35, host_header=None, label=""):
    """TLS handshake with optional ClientHello fragmentation, then a real GET /."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.set_alpn_protocols(["http/1.1"])
    inb, outb = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = ctx.wrap_bio(inb, outb, server_hostname=sni)  # sni=None => no SNI extension
    try:
        obj.do_handshake()
    except ssl.SSLWantReadError:
        pass
    ch = outb.read()

    try:
        s = socket.create_connection((ip, 443), timeout=10)
        s.settimeout(10)

        if frag_at is None:
            s.sendall(ch)
        else:
            if frag_at == "sni" and sni:
                idx = ch.find(sni.encode())
                n = idx + max(1, len(sni) // 2) if idx >= 0 else 1
            else:
                n = max(1, min(int(frag_at), len(ch) - 1))
            s.sendall(ch[:n])
            time.sleep(delay)
            s.sendall(ch[n:])

        while True:
            d = s.recv(65536)
            if not d:
                print("  -> FAIL: connection closed by peer")
                return False
            inb.write(d)
            try:
                obj.do_handshake()
                break
            except ssl.SSLWantReadError:
                continue
    except (ConnectionResetError, ConnectionError, socket.timeout, ssl.SSLError, OSError) as e:
        print(f"  -> FAIL: {type(e).__name__}: {e}")
        return False

    print("  -> TLS handshake OK", end="", flush=True)
    host = host_header or sni
    req = (f"GET / HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {UA}\r\n"
           f"Accept: */*\r\nConnection: close\r\n\r\n").encode()
    try:
        obj.write(req)
        data = b""
        while len(data) < 200000:
            d = obj.read(65536)
            if not d:
                break
            data += d
    except Exception as e:
        print(f" | GET failed: {type(e).__name__}: {e}")
        return False

    if not data:
        print(" | FAIL: empty response")
        return False
    first_line = data.split(b"\r\n", 1)[0].decode(errors="replace")
    low = data.lower()
    looks_steam = b"steam" in low or b"valve" in low
    print(f" | {first_line} | looks_like_steam={looks_steam} | bytes={len(data)}")
    return looks_steam


def main():
    results = {}

    hr("0. baseline: normal SNI, no fragmentation (expect FAIL)")
    results["baseline"] = tls_probe(STORE_IP, "store.steampowered.com")

    hr("1. UPPERCASE SNI")
    results["upper"] = tls_probe(STORE_IP, "STORE.STEAMPOWERED.COM")

    hr("2. trailing-dot SNI")
    results["dot"] = tls_probe(STORE_IP, "store.steampowered.com.")

    hr("3. frag: split ClientHello at byte 1, 350ms gap")
    results["frag1_350"] = tls_probe(STORE_IP, "store.steampowered.com", frag_at=1, delay=0.35)

    hr("4. frag: split ClientHello at byte 1, 40ms gap")
    results["frag1_40"] = tls_probe(STORE_IP, "store.steampowered.com", frag_at=1, delay=0.04)

    hr("5. frag: split in middle of SNI string, 40ms gap")
    results["fragsni"] = tls_probe(STORE_IP, "store.steampowered.com", frag_at="sni", delay=0.04)

    hr("6. fronting: no SNI + Host: store.steampowered.com")
    results["front_nosni"] = tls_probe(STORE_IP, None, host_header="store.steampowered.com")

    hr("7. fronting: SNI=www.akamai.com + Host: store.steampowered.com")
    results["front_akamai"] = tls_probe(STORE_IP, "www.akamai.com", host_header="store.steampowered.com")

    hr("8. community: frag byte 1, 40ms")
    results["comm_frag"] = tls_probe(COMM_IP, "steamcommunity.com", frag_at=1, delay=0.04)

    hr("9. community: fronting no SNI + Host")
    results["comm_front"] = tls_probe(COMM_IP, None, host_header="steamcommunity.com")

    hr("SUMMARY")
    for k, v in results.items():
        print(f"  {k:14s}: {'OK - BYPASSED' if v else 'fail'}")


if __name__ == "__main__":
    main()
