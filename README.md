# SteamVN — Bypass ISP blocks on Steam (SNI/DPI)

**Access Steam Store & Community when your ISP blocks them — no VPN, no admin rights, no DNS tricks.**

Some Vietnamese ISPs (e.g. FPT) block `store.steampowered.com` and `steamcommunity.com` using
**SNI-based DPI**: the ISP's middlebox reads the server name inside the TLS ClientHello, and if
it matches a blocked domain, it kills the connection with a TCP RST.

SteamVN runs a tiny local proxy that defeats this by **splitting the ClientHello into two TCP
segments** that the DPI cannot reassemble — so the SNI is never seen, and the connection to the
real Steam servers completes normally.

> ✅ Works for **Steam on the web** *and* the **Steam client's built-in store/community**<br>
> ✅ **Real Steam TLS certificates** — pure passthrough, no MITM, login & purchases are safe<br>
> ✅ Windows 10/11 · Python 3.8+ (stdlib only) · no admin · no driver · no VPN

---

## 📥 Download (portable EXE)

No Python? Grab the single portable **`SteamVN.exe`** from
[**Releases**](https://github.com/qtungnui07/bypass-isp-to-steam/releases) — CI builds it
automatically from every version tag. Double-click and the GUI opens; everything the app
writes (logs, pid) stays **next to the exe**, so it's fully portable. It still needs a
Chromium-based browser on the machine (see Requirements).

> If Windows SmartScreen warns about an unrecognized app (unsigned exe): *More info → Run anyway*.

---

## 1. How the ISP blocks Steam

The ISP does **not** block the Steam IPs and does **not** poison DNS — changing your DNS to
Google/Cloudflare makes no difference. The block is applied on the TLS handshake:

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant DPI as ISP DPI (middlebox)
    participant S as store.steampowered.com

    B->>DPI: TCP handshake → OK
    B->>DPI: TLS ClientHello (single TCP segment)
    Note over DPI: DPI parses the SNI field:<br/>"steampowered.com" → BLOCKED
    DPI--xB: TCP RST — connection killed
    B--xB: ❌ ERR_CONNECTION_RESET
```

Key facts observed while diagnosing this block (see `steam_probe.py`):

| Test | Result |
|---|---|
| DNS lookup of `store.steampowered.com` (1.1.1.1 / 8.8.8.8) | ✅ Resolves to the real Akamai edge |
| TLS handshake with SNI `store.steampowered.com` | ❌ TCP RST within ~60 ms |
| TLS handshake to the **same IP** with a different SNI | ✅ Handshake completes |
| `api.steampowered.com`, `login.steampowered.com`, `help.steampowered.com` | ✅ Not blocked |
| Steam client login (CM servers, TCP 27017 — no SNI) | ✅ Not blocked |

## 2. How the bypass works

The proxy inserts itself between the browser and the ISP, then re-segments the very first TLS
record (the ClientHello) when forwarding it upstream:

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser / Steam client
    participant P as SteamVN proxy<br/>(127.0.0.1:8327)
    participant DPI as ISP DPI
    participant S as Steam edge (Akamai)

    B->>P: CONNECT store.steampowered.com:443
    P->>S: TCP handshake → OK
    P->>S: TCP segment 1 — first byte of ClientHello (0x16)
    Note over P,DPI: pause ~40 ms
    P->>S: TCP segment 2 — rest of ClientHello (contains the SNI)
    Note over DPI: DPI tracks TLS state per segment.<br/>A 1-byte first segment breaks its parser,<br/>the SNI is never reassembled → no match ✅
    S-->>P: ServerHello + REAL Steam certificate
    Note over P,B: Everything else is untouched passthrough —<br/>the browser validates the genuine cert
    B->>S: Normal HTTPS traffic 🎮
```

Everything after the handshake is piped through byte-for-byte. The proxy never terminates TLS,
so there is no certificate warning and no MITM — the browser talks directly to Steam, only the
packet segmentation of the first ~500 bytes is nudged.

## 3. Architecture

```
┌─────────────────────────── SteamVN (app.py) ───────────────────────────┐
│                                                                         │
│   Bypass engine                    Control server              Launcher │
│   127.0.0.1:8327                   127.0.0.1:8328                       │
│   ├─ CONNECT proxy                 ├─ /            → GUI (gui/)          │
│   ├─ *.steampowered.com,           ├─ /api/status  /api/logs            │
│   │  *.steamstatic.com …           ├─ /api/engine  /api/sysproxy        │
│   │  → ClientHello split           ├─ /api/steam   /api/exit            │
│   └─ everything else               └─ single-instance named mutex       │
│      → plain passthrough                                                 │
│                                                                         │
│   GUI window: Chromium --app=http://127.0.0.1:8328                      │
│   (Material You dark, 2-column: controls | stats · chart · live logs)    │
└─────────────────────────────────────────────────────────────────────────┘
        ▲                                              ▲
        │ --proxy-server=127.0.0.1:8327                │ WinINET system proxy
        │ (explicit per-window flag)                   │ (HKCU registry → 127.0.0.1:8327)
        │                                              │
  Steam Web window                          Steam client (steamwebhelper)
  (Thorium/Chromium --app)                  (Store/Community tabs inside Steam)
```

Two ways traffic reaches the engine:

| Mode | How Steam reaches the proxy | What it fixes |
|---|---|---|
| **Steam Web** | Window launched with `--proxy-server=127.0.0.1:8327` | store/community in a dedicated app-like window |
| **Steam Client** | WinINET *system proxy* → `steamwebhelper` (Chromium) picks it up | Store/Community tabs inside the Steam client |

Steam client login, downloads and gameplay don't go through the proxy at all (they use Valve's
own protocol on TCP 27017+ without SNI) — they were never blocked.

## 4. Requirements

- Windows 10/11
- Python 3.8+ in `PATH` (stdlib only — no `pip install` needed)
- A Chromium-based browser for the app windows. The scripts default to **Thorium** at
  `%LOCALAPPDATA%\Thorium\Application\thorium.exe` — edit `THORIUM` in `app.py`/`steam_proxy.py`
  to use Chrome/Edge/Brave instead.

## 5. Quick start

```
git clone https://github.com/qtungnui07/bypass-isp-to-steam
cd bypass-isp-to-steam
SteamVN.bat        ← double-click → GUI app opens
```

| File | What it does |
|---|---|
| `SteamVN.bat` | Start the app + open the GUI (main entry point) |
| `SteamClient.bat` | Headless mode: flip system proxy on + make sure Steam is running |
| `Stop.bat` | Turn system proxy off, kill the proxy, clean exit |

In the GUI:

- **Big orb** — start/stop the bypass engine (turning it off also reverts the system proxy)
- **"Proxy hệ thống" switch** — WinINET proxy for the Steam client
- **"Mở Steam Web" / "Mở Steam Client"** — openers with spam protection (existing windows are focused instead of duplicated)
- **Live logs + traffic chart + stats** — everything polled from the control API

Optional: copy `pythonw.exe` from your Python folder next to `app.py` and name it
`SteamVN.exe` — the app then shows up under its own name in Task Manager (the `.bat` files
detect and use it automatically).

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| Blocked again after an ISP DPI upgrade | Set `FRAG_DELAY = 0.35` in `app.py` / `steam_proxy.py` (or env `STEAMVN_FRAG_DELAY=0.35`) |
| Store inside Steam client won't load after enabling the switch | Fully restart the Steam client so `steamwebhelper` re-reads the proxy config |
| Browsers "lose" the internet | The system proxy was left on while the engine stopped — run `Stop.bat` (the GUI also auto-reverts when you toggle the engine off or exit) |
| Pages partially load | Your DNS may differ — the machine must resolve Steam domains correctly (public DNS such as 1.1.1.1 works) |

## 7. FAQ

- **Is this safe?** The proxy is a passthrough — it never breaks TLS, never sees decrypted
  traffic, and Steam's real certificates are validated by your browser as usual.
- **Is it fast?** The only overhead is a 40 ms pause once per TLS connection. Downloads and
  page loads are otherwise direct to Steam's CDN.
- **Why not just change DNS / hosts file?** The block is SNI-based, not DNS-based — we verified
  DNS resolves correctly and the IP is reachable with any other SNI.
- **Will it work outside Vietnam?** The technique (ClientHello fragmentation) is generic
  anti-DPI; the domain list in `app.py`/`steam_proxy.py` covers Steam's estate and can be
  adapted to other services.

## 8. Disclaimer

This project is for **personal use to access a legitimate service (Steam)** from a network
where it is blocked at the ISP level. Use it in accordance with the laws of your jurisdiction
and Valve's terms of service.

---

## 🇻🇳 Tiếng Việt

FPT và một số ISP tại Việt Nam chặn Steam bằng cách đọc tên miền trong gói bắt tay TLS (SNI)
rồi bắn reset — **đổi DNS không có tác dụng**. App này chạy 1 proxy nhỏ ngay trên máy bạn
(cổng 127.0.0.1:8327): gói ClientHello bị tách làm 2 mảnh (1 byte đầu + phần còn lại, nghỉ
40ms) khiến DPI không đọc được tên miền để chặn. Chứng chỉ SSL của Steam là **chứng chỉ thật**
(passthrough, không MITM) nên đăng nhập, mua hàng đều an toàn bình thường.

Chạy: double-click `SteamVN.bat` → app GUI hiện ra → bấm "Mở Steam Web" hoặc bật công tắc
proxy hệ thống rồi bấm "Mở Steam Client". Hết xài: bấm "Thoát" hoặc chạy `Stop.bat`.
Nếu bị chặn lại: đổi `FRAG_DELAY` thành `0.35`. Chi tiết xem `README.txt`.
