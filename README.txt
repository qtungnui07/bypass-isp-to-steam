════════════════════════════════════════════════════════
 SteamVN v2 — App GUI điều khiển
════════════════════════════════════════════════════════

CÁCH DÙNG
---------
Double-click  SteamVN.bat  → cửa sổ app hiện ra (giao diện Material You
chia 2 cột cho PC), gồm:

• KHỐI CẦU XANH (orb): bật/tắt ENGINE BYPASS (127.0.0.1:8327)
   — Tắt engine sẽ TỰ ĐỘNG tắt proxy hệ thống để không gãy mạng
• CÔNG TẮC "Proxy hệ thống": bật/tắt cho Steam client (WinINET)
• NÚT "Mở Steam Web" / "Mở Steam Client"
• BIỂU ĐỒ LƯU LƯỢNG realtime (KB/s) + 3 thẻ thống kê
• NHẬT KÝ live (badge màu: BYPASS xanh / INFO xanh dương / WARN vàng / ERROR đỏ)
• NÚT "Thoát · tắt proxy hệ thống": thoát sạch sẽ

Chạy lại SteamVN.bat bất cứ lúc nào để mở lại cửa sổ app
(app chạy ngầm vẫn giữ nguyên trạng thái).

CÁC FILE
--------
  SteamVN.bat     → Mở app (double-click cái này)
  app.py          → App: engine proxy + API + mở GUI
  gui/            → Giao diện 2 cột (index.html, styles.css, app.js)
  legacy/         → Giao diện v1 (backup, kiểu điện thoại)
  SteamClient.bat → Chế độ client nhanh, không cần GUI
  Stop.bat        → Tắt mọi thứ, trả hệ thống về như cũ
  steam_proxy.py  → Proxy headless (dùng bởi SteamClient.bat)
  setproxy.ps1    → Bật/tắt proxy hệ thống (dùng bởi Stop.bat)
  proxy.log       → Nhật ký đầy đủ trên đĩa

CÁCH HOẠT ĐỘNG
-------------
FPT chặn store.steampowered.com / steamcommunity.com bằng DPI:
đọc tên miền trong gói bắt tay TLS (SNI) rồi bắn reset. Đổi DNS
không có tác dụng (đã test Google 8.8.8.8 / Cloudflare 1.1.1.1).

App chạy 1 proxy local (127.0.0.1:8327). Với domain của Steam,
gói ClientHello được chia làm 2 mảnh (1 byte đầu + phần còn lại)
— DPI không đọc được SNI nên không chặn. Chứng chỉ SSL của Steam
là chứng chỉ THẬT (passthrough) — đăng nhập/mua hàng an toàn.

Login/tải game/chơi game của Steam client vốn KHÔNG bị chặn —
app chỉ fix phần web (store/community trong client và web).

LƯU Ý
-----
• Không cần VPN, không cần quyền admin, không đổi DNS hệ thống.
• Công tắc "Proxy hệ thống" đang BẬT thì trình duyệt khác cũng đi
  qua proxy local (vẫn vào mạng bình thường). Hết xài nhớ TẮT
  hoặc Thoát. Nếu lỡ restart máy mà mạng trình duyệt lỗi →
  chạy Stop.bat là hết.
• Steam client đã chạy sẵn từ trước: đôi khi cần thoát Steam rồi
  mở lại (nút "Mở Steam Client") để nó đọc lại cấu hình proxy.

NẾU SAU NÀY BỊ CHẶN LẠI
------------------------
ISP nâng cấp DPI thì mở app.py và steam_proxy.py, tìm:
    FRAG_DELAY = 0.04
đổi thành 0.35 rồi chạy lại.

PROCESS TRONG TASK MANAGER
--------------------------
• SteamVN.exe     → app thật sự (backend + engine bypass).
                    Tab "Processes": mục "SteamVN". Tab "Details": SteamVN.exe.
• thorium.exe     → cửa sổ giao diện (Thorium --app) và cửa sổ Steam Web.
• steam.exe       → Steam client của Valve (không phải của app này).

Tắt app: bấm nút "Thoát" trong app, hoặc chạy Stop.bat, hoặc
End task SteamVN.exe trong Task Manager (lưu ý: nếu proxy hệ thống
đang BẬT mà End task đột ngột thì chạy Stop.bat để tắt proxy).

GỠ CÀI ĐẶT
----------
1. Chạy Stop.bat
2. Xóa thư mục này và thư mục %LOCALAPPDATA%\SteamVN
Hết, không để lại gì trong hệ thống.
