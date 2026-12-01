"""示例：用 Python 程序化排版一个表格模式文件（标题 / 正文含行内公式 / 居中公式 / 手画方框 / 手画表格）。
用法：.venv/bin/python examples/build_cavity.py examples/共焦腔推导.penplot.json"""
import sys, json
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent.parent))
import plotter, elements, mathhand, penplot
F = plotter.StrokeFont(plotter.DEFAULT_FONT)
CS = 0.5; BODY = 5.0; HEAD = 6.5; MATH = 5.8
X0, W = 16.0, 178.0
els = []; y = 14.0; n = 0
def nid():
    global n; n += 1; return f"e{n}"
def text(t, size=BODY, x=X0, w=W, gap=1.6, lh=1.5):
    global y
    e = {"id": nid(), "type": "text", "x": x, "y": y, "w": w, "h": 10, "rot": 0, "text": t, "size": size,
         "lh": lh, "char_space": CS, "jitter": 0.6, "seed": n}
    _, m = elements.render_local(e, F); e["h"] = m["content_h"]; els.append(e); y += e["h"] + gap; return e
def math(l, size=MATH, gap=2.5, box=False):
    global y
    _, w, h, _ = mathhand.latex_strokes(l, size, F)
    e = {"id": nid(), "type": "latex", "x": round(X0 + (W - w) / 2, 2), "y": y, "w": round(w, 2), "h": round(h, 2),
         "rot": 0, "latex": l, "size": size, "jitter": 0.6, "seed": n}
    els.append(e); y += h + gap; return e
def hline(x, y_, w):
    els.append({"id": nid(), "type": "line", "x": x, "y": y_ - 0.5, "w": w, "h": 1, "rot": 0, "jitter": 0.6, "seed": n})
def vline(x, y0, y1):
    L = y1 - y0
    els.append({"id": nid(), "type": "line", "x": x - L / 2, "y": (y0 + y1) / 2 - 0.5, "w": L, "h": 1, "rot": 90, "jitter": 0.6, "seed": n})

text("推导", HEAD)
text("对称共焦腔 $R_1=R_2=L$。由对称性，束腰在腔中心，两镜位于 $z=\\pm L/2$。")
text("镜面处波面半径等于镜面曲率半径：", gap=1.0)
math(r"R\!\left(\tfrac L2\right)=\frac L2+\frac{f^2}{L/2}=L")
text("移项：", gap=1.0)
e = math(r"\frac{f^2}{L/2}=\frac L2\quad\Longrightarrow\quad f=\frac L2")
# \boxed：在 f=L/2 外手画一个框
_, wb, hb, _ = mathhand.latex_strokes(r"f=\frac L2", MATH, F)
els.append({"id": nid(), "type": "rect", "x": round(e["x"] + e["w"] - wb - 1.5, 2), "y": round(e["y"] - 1.2, 2),
            "w": round(wb + 3, 2), "h": round(e["h"] + 2.4, 2), "rot": 0, "jitter": 0.6, "seed": n})
y += 1
text("于是", gap=1.0)
math(r"\omega_0=\sqrt{\frac{f\lambda}\pi}=\sqrt{\frac{L\lambda}{2\pi}},\qquad\omega_{0s}=\omega_0\sqrt{1+1}=\sqrt{\frac{L\lambda}\pi}", gap=3.5)

text("适用范围", HEAD)
text("$f=L/2$ 只适用于对称共焦腔（$R_1=R_2=L$）。\n· 方形镜、圆形镜都适用，各阶横模的 $f$ 相同。\n· 前提是模式能用高斯函数近似（菲涅耳数 $N$ 较大）。", gap=3.5)

text("其他腔怎么办", HEAD)
text("方法不变，仍是让波面半径等于镜面半径：", gap=2.5)
rows = [("腔型", None, "f"), ("对称共焦腔", None, r"L/2"), ("对称球面腔（$R_1=R_2=R$）", None, r"\dfrac12\sqrt{L(2R-L)}"),
        ("平凹腔（凹面半径 $R$）", None, r"\sqrt{L(R-L)}"), ("半共焦腔（平凹且 $R=2L$）", None, "L"),
        ("一般球面腔", "用 $z_1,z_2,L$ 三个方程解", None)]
TX, C1, TW = X0 + 6, 92.0, 150.0
RH = [9, 8.5, 11.5, 10.5, 8.5, 8.5]
yt = y
for (a, b, c), rh in zip(rows, RH):
    hline(TX, y, TW)
    e = {"id": nid(), "type": "text", "x": TX + 2, "y": y + (rh - BODY * 1.5) / 2 + 0.4, "w": C1 - 4, "h": BODY * 1.5,
         "rot": 0, "text": a, "size": BODY, "lh": 1.5, "char_space": CS, "jitter": 0.6, "seed": n}
    els.append(e)
    if c:
        _, w, h, _ = mathhand.latex_strokes(c, MATH, F)
        els.append({"id": nid(), "type": "latex", "x": round(TX + C1 + (TW - C1 - w) / 2, 2), "y": round(y + (rh - h) / 2, 2),
                    "w": round(w, 2), "h": round(h, 2), "rot": 0, "latex": c, "size": MATH, "jitter": 0.6, "seed": n})
    else:
        els.append({**e, "id": nid(), "x": TX + C1 + 2, "w": TW - C1 - 4, "text": b})
    y += rh
hline(TX, y, TW)
vline(TX, yt, y); vline(TX + C1, yt, y); vline(TX + TW, yt, y)
y += 3
text("对称腔那行代 $R=L$，就回到 $L/2$。", gap=3.5)

text("两个容易错的地方", HEAD)
text("1. 对称共焦腔不能直接代一般公式。", gap=1.0)
math(r"f^2=\frac{L(R_1-L)(R_2-L)(R_1+R_2-L)}{(R_1+R_2-2L)^2}")
text("代 $R_1=R_2=L$ 得到 $0/0$，要用对称腔公式。", gap=2.5)
text("2. $f$ 有两个含义。这里的 $f$ 是瑞利长度；共焦腔反射镜的焦距 $R/2$ 恰好也等于 $L/2$。其他腔型中这两个量一般不相等，例如平凹腔的瑞利长度是 $\\sqrt{L(R-L)}$，镜焦距却是 $R/2$。")
print("底部 y =", round(y, 1), "mm（A4 高 297）")
doc = penplot.normalize({"format": "penplot", "mode": "table", "template": None, "origin": None,
                         "style": {"size": BODY, "char_space": CS}, "elements": els})
out = sys.argv[1]
open(out, "w", encoding="utf-8").write(json.dumps(doc, ensure_ascii=False, indent=1))
print(out, len(els), "个元素")
