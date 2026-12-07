"""路径：RES = 只读资源（页面/静态文件，打包进 app）；DATA = 用户数据（字体、模板、日志、输出、版面、配置）。
源码运行时两者都是项目目录；打包成 app 后 DATA = ~/Library/Application Support/镜音雕刻（可用 PLOTTER_DATA 覆盖）。"""
import os, sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
RES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if os.environ.get("PLOTTER_DATA"):
    DATA = Path(os.environ["PLOTTER_DATA"])
elif FROZEN:
    DATA = Path.home() / "Library" / "Application Support" / "镜音雕刻"
else:
    DATA = RES
DATA.mkdir(parents=True, exist_ok=True)
