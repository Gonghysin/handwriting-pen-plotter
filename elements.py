"""表格模式：版面元素 -> 手写笔画。

元素（纸面坐标 mm，y 向下）公共字段：id, type, x, y, w, h, rot(度，绕框中心), seed, jitter
  text  : text, size(字号 mm), lh(行距倍数), align(left/center/right)
  latex : latex, size
  rect / ellipse / line / arrow : 手绘图形
  svg   : paths(折线列表，原始单位), vb([minx,miny,w,h])
render_local() 返回框内局部坐标笔画；to_paper() 做旋转+平移。
"""
import math, random
from types import SimpleNamespace as NS

import plotter
import rich
import mathhand
from mathhand import hand_line


def _rng(el, salt=0):
    return random.Random((int(el.get("seed", 1)) * 7919 + salt) & 0xFFFFFFFF)


def _text(el, font):
    size = float(el.get("size", 6))
    a = NS(size=size, cjk_width=float(el.get("cjk_width", 0.68)), letter_gap=0.06,
           line_height=size * float(el.get("lh", 1.35)), width=max(float(el["w"]), size),
           height=1e6, margin_left=0.0, margin_top=0.0, indent=0, jitter=float(el.get("jitter", 0.6)),
           seed=int(el.get("seed", 1)), align=el.get("align", "left"),
           math_scale=float(el.get("math_scale", 0.72)), keep_blank=True,
           char_space=float(el.get("char_space", 0)), deform=el.get("deform"))
    pages = rich.layout_rich(el.get("text", ""), font, a)
    st = pages[0] if pages else []
    n_lines = max(1, len(el.get("text", "").split("\n")))
    ymax = max((p[1] for s in st for p in s), default=size)
    return st, {"content_h": round(max(ymax + size * 0.35, a.line_height * 0.9), 2)}


def _latex(el, font):
    size = float(el.get("size", 6))
    try:
        st, w0, h0, _asc = mathhand.latex_strokes(el.get("latex", "x"), size, font,
                                            seed=int(el.get("seed", 1)), jitter=float(el.get("jitter", 0.6)))
    except Exception as e:
        return [], {"error": f"公式解析失败：{str(e).splitlines()[0][:120]}"}
    if el.get("natural"):                       # 编辑器取自然尺寸：不缩放
        return st, {"natural": [round(w0, 2), round(h0, 2)]}
    w, h = float(el["w"]), float(el["h"])
    k = min(w / w0, h / h0) if w0 and h0 else 1.0
    ox, oy = (w - w0 * k) / 2, (h - h0 * k) / 2
    st = [[(ox + x * k, oy + y * k) for x, y in s] for s in st]
    return st, {"natural": [round(w0, 2), round(h0, 2)]}


def _rect(el):
    w, h = float(el["w"]), float(el["h"]); r = _rng(el); j = float(el.get("jitter", 0.6))
    ov = 0.6 * j                                   # 角上轻微出头，像手画
    c = [(0, 0), (w, 0), (w, h), (0, h)]
    out = []
    for i in range(4):
        p, q = c[i], c[(i + 1) % 4]
        L = math.dist(p, q) or 1
        ux, uy = (q[0] - p[0]) / L, (q[1] - p[1]) / L
        e0 = r.uniform(-0.2, 1) * ov; e1 = r.uniform(-0.2, 1) * ov
        out.append(hand_line((p[0] - ux * e0, p[1] - uy * e0), (q[0] + ux * e1, q[1] + uy * e1), r, 0.25 * j))
    return out


def _ellipse(el):
    w, h = float(el["w"]), float(el["h"]); r = _rng(el); j = float(el.get("jitter", 0.6))
    cx, cy, rx, ry = w / 2, h / 2, w / 2, h / 2
    n = max(24, int(math.pi * (rx + ry) / 1.2))
    a0 = r.uniform(0, 2 * math.pi)
    span = 2 * math.pi * (1.04 + 0.04 * j)         # 首尾略微重叠
    ph1, ph2 = r.uniform(0, 6.3), r.uniform(0, 6.3)
    amp = 0.012 * j
    pts = []
    for i in range(n + 1):
        t = a0 + span * i / n
        k = 1 + amp * math.sin(2 * t + ph1) + amp * 0.6 * math.sin(3 * t + ph2) + 0.02 * j * (i / n)
        pts.append((cx + rx * k * math.cos(t), cy + ry * k * math.sin(t)))
    return [pts]


def _line(el, arrow=False):
    w, h = float(el["w"]), float(el["h"]); r = _rng(el); j = float(el.get("jitter", 0.6))
    p0, p1 = (0, h / 2), (w, h / 2)
    out = [hand_line(p0, p1, r, 0.25 * j)]
    if arrow:
        L = min(max(w * 0.08, 2.0), 5.0)
        for sgn in (1, -1):
            ang = math.radians(25 + r.gauss(0, 3 * j)) * sgn
            out.append(hand_line(p1, (p1[0] - L * math.cos(ang), p1[1] - L * math.sin(ang)), r, 0.05 * j))
    return out


def _svg(el):
    w, h = float(el["w"]), float(el["h"]); r = _rng(el); j = float(el.get("jitter", 0.6))
    vx, vy, vw, vh = el.get("vb", [0, 0, 1, 1])
    sx, sy = w / (vw or 1), h / (vh or 1)
    out = []
    for pl in el.get("paths", []):
        dx, dy = r.gauss(0, 0.08 * j), r.gauss(0, 0.08 * j)
        out.append([((x - vx) * sx + dx, (y - vy) * sy + dy) for x, y in pl])
    return out


def render_local(el, font):
    t = el.get("type")
    if t == "text":
        return _text(el, font)
    if t == "latex":
        return _latex(el, font)
    if t == "rect":
        return _rect(el), {}
    if t == "ellipse":
        return _ellipse(el), {}
    if t in ("line", "arrow"):
        return _line(el, t == "arrow"), {}
    if t == "svg":
        return _svg(el), {}
    return [], {"error": f"未知元素 {t}"}


def to_paper(el, strokes):
    x, y, w, h = (float(el[k]) for k in ("x", "y", "w", "h"))
    a = math.radians(float(el.get("rot", 0)))
    c, s = math.cos(a), math.sin(a)
    cx, cy = w / 2, h / 2
    return [[(x + cx + (px - cx) * c - (py - cy) * s, y + cy + (px - cx) * s + (py - cy) * c) for px, py in st]
            for st in strokes]


def order_strokes(strokes):
    """最近邻排序，减少空走；允许反向书写图形笔画。"""
    if not strokes:
        return strokes
    rest = list(strokes); out = [rest.pop(0)]
    while rest:
        ex, ey = out[-1][-1]
        best, bi, rev = None, 0, False
        for i, s in enumerate(rest):
            d0 = (s[0][0] - ex) ** 2 + (s[0][1] - ey) ** 2
            if best is None or d0 < best:
                best, bi, rev = d0, i, False
        out.append(rest.pop(bi))
    return out
