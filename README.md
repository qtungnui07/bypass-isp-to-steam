# bypass-isp-to-steam

SteamVN is a small Windows tool for opening the Steam store and community pages when the
ISP blocks them. Some Vietnamese ISPs (FPT among others) block `store.steampowered.com` and
`steamcommunity.com` with SNI-based DPI: a middlebox reads the server name inside the TLS
ClientHello and sends a TCP reset when it matches. Changing DNS does not help, the IPs are
reachable and resolve correctly; the block only triggers on the hostname in the handshake.

SteamVN runs a local CONNECT proxy on `127.0.0.1:8327` and re-segments the ClientHello of
Steam connections into two TCP segments (first byte, short pause, the rest). The DPI
middlebox does not reassemble this, so it never matches the SNI and the handshake with the
real Steam servers completes normally. The proxy is a pure passthrough: it does not
terminate TLS, so the browser validates Steam's real certificate as usual. Login, the
in-client store and purchases keep working the same as without a proxy.

The Steam client itself (login, downloads, gameplay) is not blocked in the first place:
it speaks Valve's own protocol on TCP 27017+ without SNI. The only broken part is the
store/community pages inside the client, which load in `steamwebhelper` (a Chromium
webview) over plain HTTPS. Both use cases are covered:

- a dedicated app window for the Steam store (`Thorium/Chromium --app` with
  `--proxy-server=127.0.0.1:8327`)
- the Steam client, by pointing the WinINET system proxy (HKCU registry, no admin needed)
  at the same port so `steamwebhelper` picks it up

## How the block works

```mermaid
sequenceDiagram
    participant B as Browser
    participant DPI as ISP middlebox
    participant S as store.steampowered.com

    B->>DPI: TCP handshake (OK)
    B->>DPI: TLS ClientHello, one TCP segment
    Note over DPI: middlebox reads SNI "steampowered.com"
    DPI--xB: TCP RST, connection killed
    B--xB: ERR_CONNECTION_RESET
```

Observed while diagnosing the block with `steam_probe.py`: DNS resolves to the real Akamai
edge, the same IP completes a TLS handshake when a different SNI is used, and
`api.steampowered.com`, `login.steampowered.com` and `help.steampowered.com` are not
blocked at all. Only `store.steampowered.com` and `steamcommunity.com` are filtered.

## How the bypass works

```mermaid
sequenceDiagram
    participant B as Browser / Steam client
    participant P as SteamVN proxy (127.0.0.1:8327)
    participant DPI as ISP middlebox
    participant S as Steam edge

    B->>P: CONNECT store.steampowered.com:443
    P->>S: TCP handshake (OK)
    P->>S: segment 1: first byte of the ClientHello
    Note over P,DPI: 40 ms pause
    P->>S: segment 2: rest of the ClientHello, contains the SNI
    Note over DPI: middlebox cannot reassemble the SNI, no match
    S-->>P: ServerHello, real Steam certificate
    P-->>B: passthrough
    B->>S: normal HTTPS traffic
```

Everything after the handshake is piped through byte for byte. The only change the proxy
makes is the segmentation of the first TLS record.

## Layout

```
+----------------------------- SteamVN ---------------------------------+
|  engine proxy 127.0.0.1:8327        control server 127.0.0.1:8328     |
|   - CONNECT proxy                     - serves gui/ as the app window  |
|   - Steam domains:                   - /api/status /api/logs         |
|     ClientHello split                - /api/engine /api/sysproxy     |
|   - everything else:                 - /api/steam  /api/exit          |
|     plain passthrough               - single-instance named mutex    |
+------------------+-----------------------------------+---------------+
                   |                                   |
     --proxy-server flag                    WinINET system proxy
                   |                                   |
        Steam Web window                   Steam client (steamwebhelper)
```

## Requirements

- Windows 10/11
- From source: Python 3.8+ in `PATH` (stdlib only, no pip installs)
- Portable exe: nothing else
- A Chromium-based browser for the app windows. Scripts default to Thorium at
  `%LOCALAPPDATA%\Thorium\Application\thorium.exe`; change `THORIUM` in
  `app.py`/`steam_proxy.py` to use Chrome/Edge/Brave instead.

## Usage

Portable exe: download `SteamVN.exe` from
[Releases](https://github.com/qtungnui07/bypass-isp-to-steam/releases) (built by CI from
every tag) and run it. Logs and the pid file are written next to the exe, so it is fully
portable. Windows may show a SmartScreen warning since the exe is unsigned: "More info"
then "Run anyway".

From source:

```
git clone https://github.com/qtungnui07/bypass-isp-to-steam
cd bypass-isp-to-steam
SteamVN.bat
```

| File | Purpose |
|---|---|
| `SteamVN.bat` | main entry point, starts the app and opens the GUI |
| `SteamClient.bat` | headless mode: system proxy on, start Steam if needed |
| `Stop.bat` | revert the system proxy and stop the proxy |

In the GUI the orb toggles the bypass engine (turning it off also reverts the system
proxy), the switch controls the WinINET proxy for the Steam client, and the two buttons
open the Steam web window or the Steam client. Existing windows are focused instead of
duplicated. Logs, a traffic chart and connection stats are polled from the control API.

The app runs as `SteamVN.exe` in Task Manager. Optionally copy `pythonw.exe` from the
Python installation next to `app.py` and name it `SteamVN.exe`; the bat files pick it up.

The system-proxy switch installs a PAC script served by the engine (`/proxy.pac` on port
8327): only Steam domains are routed through the local proxy, everything else goes
direct, so normal browsing speed is unaffected.

On every start the app registers a per-user logon entry ("SteamVN proxy cleanup"). At
Windows sign-in, if the proxy still points at the local engine but the engine is not
running, the proxy is disabled automatically. This covers the "no internet after reboot"
case when the proxy was left on and the app was not started. `Stop.bat` removes both the
proxy setting and that logon entry.

## Configuration

- `FRAG_DELAY` (constant in `app.py`/`steam_proxy.py`, or the `STEAMVN_FRAG_DELAY` env
  var): pause between the two ClientHello segments. Default 40 ms; if the ISP upgrades its
  DPI and the block comes back, try 350 ms.
- `FRAG_SUFFIXES`: the domain list that gets the split treatment. Covers the Steam estate
  and can be adapted to other services.
- DNS must resolve Steam domains correctly (any public resolver such as 1.1.1.1 works).
  If the system DNS returns loopback addresses (127.x / ::1), a sign of the ISP poisoning
  answers, the engine falls back to DNS-over-HTTPS automatically. Note that some ISPs
  also hijack plain UDP/53 queries to public resolvers, which only DoH avoids.
- Some ISPs intermittently drop TCP SYN packets to specific Steam edge IPs. The proxy
  retries connects a few times (5 s timeout each) before failing, and the browser retries
  on reload.

## Troubleshooting

- Store inside the Steam client does not load after enabling the switch: fully restart
  the Steam client so `steamwebhelper` re-reads the proxy config.
- Slow browsing or some sites failing while the switch is on: old builds used a static
  proxy for all traffic. Run `Stop.bat`, then enable the switch again to migrate to the
  PAC setup (Steam-only routing).
- Other browsers lose internet: the system proxy was left on while the engine was stopped.
  Run `Stop.bat`. The GUI reverts the system proxy when the engine is toggled off or the
  app exits, and the logon cleanup covers the reboot case.
- Blocked again: raise `FRAG_DELAY` to 350 ms as above.

## Notes

For personal use, to access a legitimate service from a network that blocks it at the ISP
level. The proxy never decrypts anything and does not touch non-Steam traffic.

## Data handling

There is no server of the author's and no telemetry of any kind. Everything runs on the
local machine:

- the only outbound connections are the relayed Steam traffic itself and localhost calls
  between the app and its GUI; the code contains no other hosts
- the log file lists domains and IPs and stays on the local disk; nothing is ever sent
  anywhere, and deleting `proxy.log` removes all of it
- the GUI is served by the local control server and loads no external resources
- the release exe is built by GitHub Actions from this public source; anyone can rebuild
  it locally with the same PyInstaller command instead of trusting the binary
