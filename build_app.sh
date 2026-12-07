#!/bin/bash
# 打包独立 app：./build_app.sh  → build_tmp/dist/镜音雕刻.app（数据目录 ~/Library/Application Support/镜音雕刻）
cd "$(dirname "$0")"; P=$PWD
rm -rf build_tmp
.venv/bin/pyinstaller --noconfirm --windowed --name 镜音雕刻 --osx-bundle-identifier io.github.gonghysin.handwriting-pen-plotter \
 --icon "${ICON:-/Applications/镜音雕刻.app/Contents/Resources/AppIcon.icns}" \
 --add-data "$P/device.html:." --add-data "$P/note.html:." --add-data "$P/table.html:." --add-data "$P/tpl.html:." --add-data "$P/static:static" \
 --collect-all skimage --collect-all cv2 --collect-submodules webview --hidden-import serial \
 --distpath build_tmp/dist --workpath build_tmp/work --specpath build_tmp app.py
