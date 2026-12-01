"""LaTeX 公式手写化。

1. 用 matplotlib mathtext（离线）排版，得到每个字形的字符、位置、大小，以及分数线/根号横线等矩形。
2. 字符替换成单线笔画：
   - 用户手写字体里有的字符（字母、数字、+ - = ( ) 等）→ 直接用用户手写笔画，按印刷字形的墨迹框对齐；
   - 没有的（希腊字母、∑ ∫ √ ∞ ∂ …）→ 把印刷字形栅格化后提取骨架（中心线），得到单线笔画；
3. 分数线、根号上横线 → 带轻微弯曲抖动的手绘线；整体再加每字的小幅随机抖动。
输出：局部坐标（mm，原点在公式框左上角，y 向下）的笔画列表和框尺寸。
"""
import math, random, re
from functools import lru_cache

import numpy as np
import cv2
from matplotlib.mathtext import MathTextParser
from matplotlib.font_manager import FontProperties
from matplotlib.path import Path as MPath
from matplotlib.ft2font import LoadFlags
from skimage.morphology import skeletonize

_parser = MathTextParser("path")
FS = 10.0                       # 排版字号（pt 单位），最后按 size_mm/FS 缩放
STRETCH = set("()[]{}|/\\")    # 可以非等比拉伸的括号类
FORCE_SKELETON = set()          # 需要时强制走骨架的字符
CHAR_MAP = {"\u2212": "-", "\u2217": "*", "\u2032": "'", "\u2236": ":"}   # 数学字符 -> 用户字体里的等价字符


def _glyph_outline(font, glyph_index, fontsize):
    font.clear()
    font.set_size(100, 72)
    font.load_glyph(glyph_index, flags=LoadFlags.NO_HINTING)
    verts, codes = font.get_path()
    if len(verts) == 0:
        return None
    return MPath(np.asarray(verts) * fontsize / 100.0, codes)


# ---------------------------------------------------------------- 骨架 -> 折线
def _trace_skeleton(sk):
    """把 1 像素宽骨架追踪成折线列表（像素坐标 (x,y)）。"""
    ys, xs = np.nonzero(sk)
    pts = set(zip(xs.tolist(), ys.tolist()))
    nb = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]

    def neigh(p):
        return [(p[0] + dx, p[1] + dy) for dx, dy in nb if (p[0] + dx, p[1] + dy) in pts]

    deg = {p: len(neigh(p)) for p in pts}
    used = set()                     # 已走过的边
    lines = []

    def walk(a, b):
        line = [a, b]
        used.add((a, b)); used.add((b, a))
        prev, cur = a, b
        while deg[cur] == 2:
            nxt = [q for q in neigh(cur) if q != prev and (cur, q) not in used]
            if not nxt:
                break
            q = nxt[0]
            used.add((cur, q)); used.add((q, cur))
            line.append(q); prev, cur = cur, q
        return line

    starts = sorted([p for p in pts if deg[p] != 2], key=lambda p: (p[0], p[1]))
    for s in starts:
        for q in neigh(s):
            if (s, q) not in used:
                lines.append(walk(s, q))
    for p in sorted(pts):            # 纯环
        for q in neigh(p):
            if (p, q) not in used:
                lines.append(walk(p, q))
    # 合并短碎段：去掉长度极短的毛刺
    out = []
    for l in lines:
        if len(l) >= 3 or (len(l) == 2 and len(lines) == 1):
            out.append(l)
    return out


def _rdp(pts, eps):
    if len(pts) < 3:
        return pts
    a, b = np.array(pts[0], float), np.array(pts[-1], float)
    ab = b - a; n = np.hypot(*ab)
    P = np.array(pts, float)
    if n == 0:
        d = np.hypot(*(P - a).T)
    else:
        Q = P - a
        d = np.abs(ab[0] * Q[:, 1] - ab[1] * Q[:, 0]) / n
    i = int(np.argmax(d))
    if d[i] > eps:
        return _rdp(pts[:i + 1], eps)[:-1] + _rdp(pts[i:], eps)
    return [pts[0], pts[-1]]


def _chaikin(pts, it=2):
    for _ in range(it):
        if len(pts) < 3:
            return pts
        out = [pts[0]]
        for p, q in zip(pts[:-1], pts[1:]):
            out += [(0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]),
                    (0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1])]
        out.append(pts[-1])
        pts = out
    return pts


@lru_cache(maxsize=512)
def _skeleton_strokes(fname, glyph_index, fontsize):
    """返回印刷字形中心线（单位 pt，glyph 原点坐标，y 向上）。"""
    from matplotlib.ft2font import FT2Font
    font = FT2Font(fname)
    path = _glyph_outline(font, glyph_index, fontsize)
    if path is None:
        return []
    R = 90.0 / fontsize              # 像素/pt：一个 em 约 90 像素
    v = path.vertices
    x0, y0 = v.min(0) - 2 / R
    x1, y1 = v.max(0) + 2 / R
    W, H = int((x1 - x0) * R) + 3, int((y1 - y0) * R) + 3
    img = np.zeros((H, W), np.uint8)
    polys = [np.round(np.c_[(p[:, 0] - x0) * R, (y1 - p[:, 1]) * R]).astype(np.int32)
             for p in path.to_polygons(closed_only=False) if len(p) > 2]
    cv2.fillPoly(img, polys, 1)
    img = cv2.morphologyEx(img, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    sk = skeletonize(img > 0)
    res = []
    for l in _trace_skeleton(sk):
        l = _rdp(l, 0.8)
        l = _chaikin(l, 2)
        res.append([(x / R + x0, y1 - y / R) for x, y in l])
    # 去掉太短的毛刺（< 5% em）
    res = [l for l in res if sum(math.dist(a, b) for a, b in zip(l[:-1], l[1:])) > 0.05 * fontsize]
    return res


# ---------------------------------------------------------------- 手绘线
def hand_line(p0, p1, rng, amp=0.15):
    """两点之间带轻微弯曲的手绘线（mm）。"""
    L = math.dist(p0, p1)
    n = max(2, int(L / 1.5) + 2)
    nx, ny = (-(p1[1] - p0[1]) / L, (p1[0] - p0[0]) / L) if L else (0, 0)
    bend = rng.gauss(0, amp) * min(1.0, L / 20)
    ph = rng.uniform(0, math.pi)
    out = []
    for i in range(n):
        t = i / (n - 1)
        off = bend * math.sin(math.pi * t) + rng.gauss(0, amp * 0.15) * math.sin(math.pi * t + ph)
        out.append((p0[0] + (p1[0] - p0[0]) * t + nx * off, p0[1] + (p1[1] - p0[1]) * t + ny * off))
    return out


# ---------------------------------------------------------------- LaTeX 兼容
_SIMPLE = [(r"\\[dt]frac", r"\\frac"), (r"\\displaystyle|\\textstyle|\\limits|\\nolimits|\\nonumber|\\notag", ""),
           (r"\\(tag|label)\{[^{}]*\}", ""), (r"\\operatorname\*?\{", r"\\mathrm{"), (r"\\bm\{", r"\\mathbf{"),
           (r"\\boldsymbol\{", r"\\mathbf{"), (r"\\lvert|\\rvert", "|"), (r"\\lVert|\\rVert", r"\\|"),
           (r"\\coloneqq", ":="), (r"\\geqslant", r"\\geq"), (r"\\leqslant", r"\\leq"), (r"\\dots", r"\\ldots"),
           (r"\\mathrm\{d\}", "d"), (r"\\eqref\{[^{}]*\}", ""), (r"\\middle", ""), (r"\\Bigl|\\Bigr|\\bigl|\\bigr|\\Big|\\big", "")]


def _brace_args(s):
    """\\frac L2、\\frac12、\\sqrt x、\\frac{f\\lambda}\\pi 这类省略花括号的参数补上 {}（mathtext 不认）。"""
    nargs = {"frac": 2, "dfrac": 2, "tfrac": 2, "binom": 2, "sqrt": 1}
    out, i, n = [], 0, len(s)

    def token(j):
        while j < n and s[j] == " ":
            j += 1
        if j >= n:
            return None, j
        if s[j] == "{":
            d, k = 0, j
            while k < n:
                d += (s[k] == "{") - (s[k] == "}")
                k += 1
                if d == 0:
                    break
            return "{" + _brace_args(s[j + 1:k - 1]) + "}", k
        if s[j] == "\\":
            k = j + 1
            while k < n and s[k].isalpha():
                k += 1
            if k == j + 1:
                k += 1
            return "{" + s[j:k] + "}", k
        return "{" + s[j] + "}", j + 1

    while i < n:
        m = re.match(r"\\([a-zA-Z]+)", s[i:])
        if m and m.group(1) in nargs:
            out.append("\\" + m.group(1)); i += len(m.group(0))
            if m.group(1) == "sqrt" and i < n and s[i] == "[":
                k = s.index("]", i) + 1; out.append(s[i:k]); i = k
            for _ in range(nargs[m.group(1)]):
                t, i = token(i)
                if t is None:
                    break
                out.append(t)
        elif m:
            out.append(m.group(0)); i += len(m.group(0))
        else:
            out.append(s[i]); i += 1
    return "".join(out)


def normalize_latex(s):
    """常见但 mathtext 不支持的写法 -> 等价写法。"""
    s = s.replace("\n", " ")
    s = _brace_args(s)
    for _ in range(3):                                   # \boxed{...}（可嵌套一层）-> 内容
        s = re.sub(r"\\boxed\{((?:[^{}]|\{[^{}]*\})*)\}", r"\1", s)
    for pat, rep in _SIMPLE:
        s = re.sub(pat, rep, s)
    s = re.sub(r"\\mathrm\{([^{}]*)\}", lambda m: r"\mathrm{" + m.group(1).replace(" ", r"\ ") + "}", s)
    return s


# ---------------------------------------------------------------- 主函数
def latex_strokes(latex, size_mm, font, seed=0, jitter=0.6):
    """font: plotter.StrokeFont。返回 (strokes, w_mm, h_mm, ascent_mm)；ascent = 框顶到基线的距离。"""
    s = normalize_latex(latex.strip())
    if not (s.startswith("$") and s.endswith("$")):
        s = f"${s}$"
    vp = _parser.parse(s, 72, FontProperties(size=FS))
    k = size_mm / FS                          # mm / pt
    top = vp.height - vp.depth                # 基线以上高度
    rng = random.Random(seed)

    def to_local(x, y):                       # pt(y 上) -> mm(y 下)
        return (x * k, (top - y) * k)

    strokes = []
    for font_ft, fontsize, ccode, gidx, ox, oy in vp.glyphs:
        ch = chr(ccode)
        ch = CHAR_MAP.get(ch, ch)
        path = _glyph_outline(font_ft, gidx, fontsize)
        if path is None:
            continue
        ext = path.get_extents()                          # 忽略 CLOSEPOLY/占位顶点
        bx0, by0, bx1, by1 = ext.x0, ext.y0, ext.x1, ext.y1
        bx0 += ox; bx1 += ox; by0 += oy; by1 += oy       # 墨迹框（pt，y 上）
        tw, th = bx1 - bx0, by1 - by0
        # 每个字形的小幅抖动
        j = jitter
        dx, dy = rng.gauss(0, 0.025 * j) * fontsize, rng.gauss(0, 0.025 * j) * fontsize
        rot = math.radians(rng.gauss(0, 2.5 * j))
        sc = 1 + rng.gauss(0, 0.035 * j)
        cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2

        glyph_strokes = []
        if font.has(ch) and ch not in FORCE_SKELETON and ch in font.bbox:
            gx0, gx1, gy0, gy1 = font.bbox[ch]           # em 单位，y 下
            gw, gh = max(gx1 - gx0, 1e-6), max(gy1 - gy0, 1e-6)
            em = fontsize
            if ch in STRETCH:
                sx, sy = max(tw, 0.12 * em) / gw, th / gh
                sx = min(sx, sy * 1.6)
            elif th < 0.12 * em:                          # 扁的：- 等
                sx = sy = tw / gw * (0.7 if ch == "-" else 1.0)
            elif tw < 0.12 * em:                          # 窄的：1 l | 等
                sx = sy = th / gh
            else:
                sx = sy = min(th / gh, 1.35 * tw / gw)
            gcx, gcy = (gx0 + gx1) / 2, (gy0 + gy1) / 2
            for st in font.strokes(ch):
                glyph_strokes.append([(cx + (gx - gcx) * sx, cy - (gy - gcy) * sy) for gx, gy in st])
        else:
            for st in _skeleton_strokes(font_ft.fname, gidx, fontsize):
                glyph_strokes.append([(x + ox, y + oy) for x, y in st])

        cr, sr = math.cos(rot), math.sin(rot)
        for st in glyph_strokes:
            pts = []
            for x, y in st:
                ux, uy = (x - cx) * sc, (y - cy) * sc
                ux, uy = ux * cr - uy * sr, ux * sr + uy * cr
                pts.append(to_local(cx + ux + dx, cy + uy + dy))
            if len(pts) == 1:
                pts.append(pts[0])
            strokes.append(pts)

    for ox, oy, w, h in vp.rects:                         # 分数线、根号横线
        y = oy + h / 2
        p0, p1 = to_local(ox - 0.1, y), to_local(ox + w + 0.1, y)
        strokes.append(hand_line(p0, p1, rng, amp=0.12 * jitter * size_mm / 8))

    return strokes, vp.width * k, vp.height * k, top * k
