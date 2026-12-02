#!/usr/bin/env python3
"""生成 macOS 应用「镜音雕刻.app」：双击 = 启动本地控制台（若未运行）并在浏览器打开 http://127.0.0.1:8765。

用法：.venv/bin/python macos/make_app.py [安装目录，默认 /Applications] [--name 镜音雕刻]
图标用你自己的手写字体写出应用名（没有字体时用简单图形）。
"""
import argparse, os, plistlib, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LAUNCHER = r'''#!/bin/bash
# 镜音雕刻：启动本地写字机控制台并打开网页（已在运行就直接打开，绝不重启正在书写的服务）
ROOT="__ROOT__"
URL="http://127.0.0.1:8765/"
cd "$ROOT" || { osascript -e 'display alert "镜音雕刻" message "找不到项目目录：__ROOT__"'; exit 1; }
if ! /usr/bin/curl -s --max-time 2 -o /dev/null "${URL}api/state"; then
  mkdir -p logs
  nohup "$ROOT/.venv/bin/python" console.py >> logs/console_stdout.log 2>&1 &
  for i in $(seq 1 60); do
    /usr/bin/curl -s --max-time 1 -o /dev/null "${URL}api/state" && break
    sleep 0.25
  done
  if ! /usr/bin/curl -s --max-time 2 -o /dev/null "${URL}api/state"; then
    osascript -e 'display alert "镜音雕刻" message "控制台启动失败，请查看 __ROOT__/logs/console_stdout.log"'
    exit 1
  fi
fi
open "$URL"
'''


def make_icon(png_path, name):
    from PIL import Image, ImageDraw, ImageFilter
    S = 1024
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # 圆角底板：暖白纸张 + 轻微阴影
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((100, 110, 924, 934), 185, fill=(0, 0, 0, 90))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((100, 92, 924, 916), 185, fill=(250, 246, 236, 255))
    # 信纸横线
    for k in range(4):
        y = 432 + k * 140
        d.line((190, y, 834, y), fill=(196, 208, 226, 255), width=6)
    ink = (28, 35, 80, 255)
    try:
        import plotter
        f = plotter.StrokeFont(plotter.DEFAULT_FONT)
        chars = [c for c in name if c in f.glyphs][:2] or ["镜"]
        cell, x0 = 330, (S - 330 * len(chars)) / 2
        for i, c in enumerate(chars):
            for st in f.glyphs[c]:
                pts = [(x0 + i * cell + st[j] / 600 * cell, 432 - 490 / 600 * cell + 8 + st[j + 1] / 600 * cell)
                       for j in range(0, len(st) - 1, 2)]
                if len(pts) > 1:
                    d.line(pts, fill=ink, width=17, joint="curve")
                for p in (pts[0], pts[-1]):
                    d.ellipse((p[0] - 8.5, p[1] - 8.5, p[0] + 8.5, p[1] + 8.5), fill=ink)
    except Exception as e:
        print("（未找到手写字体，图标用简单图形）", e)
    # 底部一笔“手写”波浪线 + 笔尖
    import math
    wave = [(210 + t * 4.4, 640 + 22 * math.sin(t / 11)) for t in range(110)]
    d.line(wave, fill=ink, width=14, joint="curve")
    px, py = wave[-1]
    # 笔：笔尖落在线的末端，笔杆斜向右上（留在底板内）
    d.polygon([(px, py), (px + 22, py - 52), (px + 52, py - 30)], fill=ink)
    d.polygon([(px + 22, py - 52), (px + 150, py - 210), (px + 188, py - 180), (px + 52, py - 30)], fill=(196, 64, 52, 255))
    d.polygon([(px + 150, py - 210), (px + 168, py - 232), (px + 206, py - 202), (px + 188, py - 180)], fill=(60, 60, 70, 255))
    img.save(png_path)


def build(dest, name):
    app = Path(dest) / f"{name}.app"
    if app.exists():
        shutil.rmtree(app)
    (app / "Contents/MacOS").mkdir(parents=True)
    (app / "Contents/Resources").mkdir(parents=True)
    exe = app / "Contents/MacOS/launcher"
    exe.write_text(LAUNCHER.replace("__ROOT__", str(ROOT)), encoding="utf-8")
    exe.chmod(0o755)
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "icon.png"; make_icon(png, name)
        iset = Path(tmp) / "icon.iconset"; iset.mkdir()
        for s in (16, 32, 128, 256, 512):
            for k, suf in ((1, ""), (2, "@2x")):
                subprocess.run(["sips", "-z", str(s * k), str(s * k), str(png), "--out", str(iset / f"icon_{s}x{s}{suf}.png")],
                               check=True, capture_output=True)
        subprocess.run(["iconutil", "-c", "icns", str(iset), "-o", str(app / "Contents/Resources/AppIcon.icns")], check=True)
        shutil.copy(png, ROOT / "macos" / "icon_preview.png")
    with open(app / "Contents/Info.plist", "wb") as fp:
        plistlib.dump({"CFBundleName": name, "CFBundleDisplayName": name, "CFBundleExecutable": "launcher",
                       "CFBundleIdentifier": "io.github.gonghysin.handwriting-pen-plotter", "CFBundlePackageType": "APPL",
                       "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION, "CFBundleIconFile": "AppIcon",
                       "LSMinimumSystemVersion": "11.0", "NSHighResolutionCapable": True}, fp)
    subprocess.run(["touch", str(app)])
    # 让 Finder / 启动台刷新图标
    subprocess.run(["/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister",
                    "-f", str(app)], capture_output=True)
    print(f"已生成 {app}")
    return app


VERSION = "1.0.0"
if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dest", nargs="?", default="/Applications")
    ap.add_argument("--name", default="镜音雕刻")
    a = ap.parse_args()
    build(a.dest, a.name)
