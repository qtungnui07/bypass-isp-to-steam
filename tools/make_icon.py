#!/usr/bin/env python3
"""Sinh SteamVN.ico (logo tròn xanh Steam-ish) cho bản build exe.

Dùng trong CI:  python tools/make_icon.py  ->  SteamVN.ico
"""
from PIL import Image, ImageDraw

img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([16, 16, 240, 240], radius=56, fill=(26, 159, 255, 255))
d.ellipse([72, 72, 184, 184], outline=(255, 255, 255, 255), width=16)
d.ellipse([106, 106, 150, 150], fill=(255, 255, 255, 255))
d.ellipse([196, 40, 224, 68], fill=(255, 255, 255, 255))
img.save("SteamVN.ico", format="ICO",
         sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("SteamVN.ico created")
