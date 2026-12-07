#!/usr/bin/env python3
"""镜音雕刻：原生窗口版入口（pywebview / WKWebView）。不开浏览器、不占固定端口（自动选空闲端口）。
运行：.venv/bin/python app.py
"""
import socket, threading, sys, glob
if getattr(sys, "frozen", False):   # 打包后 cv2 官方加载器会递归，直接加载原生扩展
    import importlib.util
    _so = glob.glob(f"{sys._MEIPASS}/cv2/cv2*.so")[0]
    _sp = importlib.util.spec_from_file_location("cv2", _so)
    _m = importlib.util.module_from_spec(_sp); sys.modules["cv2"] = _m; _sp.loader.exec_module(_m)
import webview
import console
from paths import DATA

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def main():
    port = free_port()
    console.PORT = port
    console.startup()
    srv = console.ThreadingHTTPServer((console.HOST, port), console.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    console.log("启动", f"原生窗口 http://127.0.0.1:{port}")
    webview.settings["ALLOW_DOWNLOADS"] = True
    win = webview.create_window("镜音雕刻", f"http://127.0.0.1:{port}/", width=1440, height=920, min_size=(1000, 700))

    def on_closing():
        if console.JOB.get("running"):       # 正在书写时不允许关窗口，避免打断
            win.evaluate_js("alert('正在书写，请先暂停/终止后再关闭')")
            return False
        return True
    win.events.closing += on_closing
    webview.start(private_mode=False, storage_path=str(DATA / ".webview"))

if __name__ == "__main__":
    main()
