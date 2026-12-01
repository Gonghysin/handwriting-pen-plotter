"""图文混排：手写文字 + 行内公式 $...$ + 独立公式 $$...$$。

- 段落：默认每个换行开始新的一行；连续空行合并（keep_blank=True 时空行保留为空行）。
- 行内公式与文字基线对齐；过高时按行距缩小。
- 独立公式单独成行、居中；高度超过一行时占用多行（笔记模式里跨多条横线）。
- 公式里的 \\text{中文} 拆出来用手写字体写。
排版参数 a（SimpleNamespace）：
  size, cjk_width, letter_gap, width, margin_left, margin_top, indent, jitter, seed, align,
  rows（笔记模式：每条横线 y） 或 line_height + height（自由模式），baseline_gap, math_scale, keep_blank
返回 pages: [[stroke, ...], ...]，坐标 mm。
"""
import math, random, re
from types import SimpleNamespace as NS

import plotter
import mathhand
from plotter import is_cjk, CJK_PUNCT_NARROW, CJK_PUNCT_OPEN, NO_LINE_START, NO_LINE_END, EM, BASELINE


DEFORM_DEFAULT = {"size": [95, 100], "spacing": [99, 100], "tilt": [-1, 1],
                  "vstretch": [95, 100], "hstretch": [95, 100]}   # 字体变形默认（用户给定）


def md_clean(t):
    """AI 生成的 Markdown -> 可书写文本：\\( \\) / \\[ \\] 转成 $ / $$；去掉标题、粗斜体、代码、链接、分隔线等标记（公式内部不动）。"""
    t = t.replace("\r\n", "\n")
    t = re.sub(r"\\\[(.+?)\\\]", lambda m: "$$" + m.group(1) + "$$", t, flags=re.S)
    t = re.sub(r"\\\((.+?)\\\)", lambda m: "$" + m.group(1) + "$", t, flags=re.S)
    parts = re.split(r"(\$\$.+?\$\$|(?<!\\)\$[^$\n]+?(?<!\\)\$)", t, flags=re.S)
    for i in range(0, len(parts), 2):
        parts[i] = _md_plain(parts[i])
    return "".join(parts)


def _md_plain(s):
    out = []
    for ln in s.split("\n"):
        if re.fullmatch(r"\s*([-*_]\s*){3,}", ln) or re.match(r"\s*```", ln):
            continue                                       # 分隔线 / 代码块围栏
        if re.fullmatch(r"\s*\|?(\s*:?-{3,}:?\s*\|)+\s*:?-*:?\s*\|?\s*", ln):
            continue                                       # 表格分隔行
        ln = re.sub(r"^\s{0,3}#{1,6}\s+", "", ln)          # 标题
        ln = re.sub(r"^\s*>\s?", "", ln)                  # 引用
        ln = re.sub(r"^(\s*)[-*+]\s+", r"\1· ", ln)        # 无序列表
        out.append(ln)
    s = "\n".join(out)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)            # 图片
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)        # 链接
    s = re.sub(r"(\*\*|__)(.+?)\1", r"\2", s)              # 粗体
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", s)   # 斜体
    return s.replace("`", "")


def display_lines(m):
    """$$ 块 -> 若干行：去掉 aligned/gather/cases 等环境，按 \\\\ 分行，去掉 &。"""
    m = re.sub(r"\\(begin|end)\{(aligned|align\*?|gathered|gather\*?|split|eqnarray\*?|cases|array)\}(\{[^}]*\})?", "", m)
    rows = [r.replace("&", " ").replace("\n", " ").strip() for r in re.split(r"\\\\", m)]
    return [r for r in rows if r]


class Item:
    __slots__ = ("kind", "ch", "w", "strokes", "h", "asc")

    def __init__(self, kind, ch="", w=0.0, strokes=None, h=0.0, asc=0.0):
        self.kind, self.ch, self.w, self.strokes, self.h, self.asc = kind, ch, w, strokes, h, asc


def _split_text_in_math(m):
    """顶层 \\text{含中文} 拆成文字段；其余 \\text 改成 \\mathrm。"""
    parts, pos = [], 0
    for mt in re.finditer(r"\\text\s*\{([^{}]*)\}", m):
        inner = mt.group(1)
        if all(ord(c) < 128 for c in inner):
            continue
        parts.append(("math", m[pos:mt.start()])); parts.append(("text", inner)); pos = mt.end()
    parts.append(("math", m[pos:]))
    out = []
    for k, v in parts:
        if k == "math":
            v = re.sub(r"\\text\s*\{", r"\\mathrm{", v)
            if v.strip():
                out.append((k, v))
        elif v:
            out.append((k, v))
    return out


def layout_rich(text, font, a):
    s = a.size / EM
    rng = random.Random(a.seed)
    cjk_adv = a.size * a.cjk_width
    space_adv = a.size * 0.30
    gap = a.size * a.letter_gap
    math_size = a.size * getattr(a, "math_scale", 0.72)
    rows = getattr(a, "rows", None)
    bgap = getattr(a, "baseline_gap", 1.2) if rows else 0.0
    lh = (rows[1] - rows[0]) if rows and len(rows) > 1 else getattr(a, "line_height", a.size * 1.25)
    seed_ctr = [0]

    cs = float(getattr(a, "char_space", 0.0))      # 字间距：每个字后额外加的距离 mm（可为负）

    def adv(ch):
        return adv0(ch) + (cs if not ch.isspace() else 0.0)

    def adv0(ch):
        if ch == " ":
            return space_adv
        if ch == "\t":
            return space_adv * 4
        if ch not in font.bbox:
            return cjk_adv if is_cjk(ch) else space_adv
        x0, x1, _, _ = font.bbox[ch]
        if ch in CJK_PUNCT_NARROW or ch in CJK_PUNCT_OPEN:
            return cjk_adv * 0.55
        if is_cjk(ch):
            return cjk_adv
        return (x1 - x0) * s + gap

    def math_item(src, limit_h=None):
        seed_ctr[0] += 1
        try:
            st, w, h, asc = mathhand.latex_strokes(src, math_size, font,
                                                   seed=(a.seed or 0) * 131 + seed_ctr[0], jitter=a.jitter)
        except Exception as e:
            print(f"[公式解析失败] {src!r}: {str(e).splitlines()[0]}")
            return [Item("ch", c, adv(c)) for c in src]
        if limit_h and h > limit_h:
            f = limit_h / h
            st = [[(x * f, y * f) for x, y in t] for t in st]
            w, h, asc = w * f, h * f, asc * f
        pad = a.size * 0.08
        st = [[(x + pad, y) for x, y in t] for t in st]
        return [Item("math", w=w + 2 * pad, strokes=st, h=h, asc=asc)]

    def units_of_text(t):
        out = []
        for tok in re.findall(r"[A-Za-z0-9_\-'\.]+|\s|.", t):
            out.append([Item("ch", c, adv(c)) for c in tok])
        return out

    def units_of_para(p):
        units = []
        pos = 0
        for m in re.finditer(r"(?<!\\)\$(.+?)(?<!\\)\$", p):
            units += units_of_text(p[pos:m.start()].replace("\\$", "$"))
            for k, v in _split_text_in_math(m.group(1)):
                if k == "math":
                    units.append(math_item(v, limit_h=lh * 1.45))
                else:
                    units += units_of_text(v)
            pos = m.end()
        units += units_of_text(p[pos:].replace("\\$", "$"))
        return units

    def uw(u):
        return sum(i.w for i in u)

    # ---- 1. 分块：独立公式 / 普通段落
    lines = []          # {"kind": "text"/"display", "items": [(Item, x)], "need": 行数}
    text = md_clean(text)
    blocks = re.split(r"\$\$(.+?)\$\$", text, flags=re.S)
    keep_blank = getattr(a, "keep_blank", False)
    for bi, blk in enumerate(blocks):
        if bi % 2 == 1:                                   # 独立公式（多行环境拆成多行）
          for row_src in display_lines(blk):
            items = []
            for k, v in _split_text_in_math(row_src):
                items += math_item(v) if k == "math" else [i for u in units_of_text(v) for i in u]
            w = sum(i.w for i in items)
            if w > a.width:                               # 太宽：整体缩小
                f = a.width / w
                for i in items:
                    if i.kind == "math":
                        i.strokes = [[(x * f, y * f) for x, y in t] for t in i.strokes]
                        i.w, i.h, i.asc = i.w * f, i.h * f, i.asc * f
            x, placed = 0.0, []
            for i in items:
                placed.append((i, x)); x += i.w
            hmax = max([i.h for i in items if i.kind == "math"] + [a.size * 0.8])
            need = 1 if hmax <= 1.3 * lh else math.ceil((hmax + 0.15 * lh) / lh)
            lines.append({"kind": "display", "items": placed, "need": need, "h": hmax})
          continue
        paras = blk.split("\n")
        if not keep_blank:
            paras = [p for p in paras if p.strip()]
        for para in paras:
            line, x = [], (a.indent * cjk_adv if para.strip() else 0.0)
            for u in units_of_para(para):
                w = uw(u)
                is_space = len(u) == 1 and u[0].kind == "ch" and u[0].ch.isspace()
                if x + w > a.width and line and not is_space:
                    first = u[0].ch if u[0].kind == "ch" else ""
                    if not (first in NO_LINE_START and x + w <= a.width + cjk_adv):
                        carry = []
                        while line and line[-1][0].kind == "ch" and line[-1][0].ch in NO_LINE_END:
                            carry.insert(0, line.pop()[0])
                        lines.append({"kind": "text", "items": line, "need": 1}); line, x = [], 0.0
                        for c in carry:
                            line.append((c, x)); x += c.w
                        if len(u) > 1 and w > a.width:        # 超长单词硬切
                            for it in u:
                                if x + it.w > a.width and line:
                                    lines.append({"kind": "text", "items": line, "need": 1}); line, x = [], 0.0
                                line.append((it, x)); x += it.w
                            continue
                if is_space and not line:
                    continue
                for it in u:
                    line.append((it, x)); x += it.w
            lines.append({"kind": "text", "items": line, "need": 1})

    # ---- 2. 分页 + 行几何
    def line_y(i):
        if rows:
            return a.margin_top + rows[i]
        return a.margin_top + i * lh + 0.8 * a.size

    max_rows = len(rows) if rows else int((getattr(a, "height", 1e6) - a.size) // lh) + 1
    pages, cur, r = [], [], 0
    for ln in lines:
        need = min(ln["need"], max_rows)
        if r + need > max_rows and cur:
            pages.append(cur); cur, r = [], 0
        cur.append((ln, r)); r += need
    pages.append(cur)

    # ---- 3. 落笔
    D = {**DEFORM_DEFAULT, **(getattr(a, "deform", None) or {})}
    U = lambda k: rng.uniform(*sorted(map(float, D[k])))

    def place(items, baseline, off, out):
        shift = 0.0                                   # 随机间距的累积偏移
        for it, x in items:
            X0 = a.margin_left + off + x + shift
            if not (it.kind == "ch" and it.ch.isspace()):
                shift += (U("spacing") / 100 - 1) * it.w
            if it.kind == "math":
                dy = rng.gauss(0, 0.02 * a.jitter) * a.size
                for t in it.strokes:
                    out.append([(round(X0 + px, 3), round(baseline - it.asc + py + dy, 3)) for px, py in t])
                continue
            ch = it.ch
            if ch.isspace():
                continue
            if ch not in font.glyphs:
                print(f"[警告] 字体里没有字符 {ch!r}，已留空")
                continue
            x0, x1, y0, y1 = font.bbox[ch]
            if ch in CJK_PUNCT_NARROW:
                ox = -x0 * s + a.size * 0.03
            elif ch in CJK_PUNCT_OPEN:
                ox = (cjk_adv * 0.55) - x1 * s - a.size * 0.03
            elif is_cjk(ch):
                ox = cjk_adv / 2 - (x0 + x1) / 2 * s
            else:
                ox = -x0 * s
            # 字体变形：随机大小 / 倾斜 / 垂直拉伸 / 水平拉伸（各自在范围内均匀取值），
            # 以字形中心、基线为参照
            sc = U("size") / 100
            kx, ky = sc * U("hstretch") / 100, sc * U("vstretch") / 100
            rot = math.radians(U("tilt"))
            cx = (x0 + x1) / 2
            cr, sr = math.cos(rot), math.sin(rot)
            for st in font.strokes(ch):
                pts = []
                for gx, gy in st:
                    ux, uy = (gx - cx) * kx, (gy - BASELINE) * ky
                    ux, uy = ux * cr - uy * sr, ux * sr + uy * cr
                    pts.append((round(X0 + ox + (cx + ux) * s, 3), round(baseline + uy * s, 3)))
                if len(pts) == 1:
                    pts.append(pts[0])
                out.append(pts)

    def line_width(items):
        vis = [(i, x) for i, x in items if not (i.kind == "ch" and i.ch.isspace())]
        return (vis[-1][1] + vis[-1][0].w) if vis else 0.0

    out_pages = []
    for pg in pages:
        out = []
        for ln, r in pg:
            items = ln["items"]
            lw = line_width(items)
            if ln["kind"] == "display" and ln["need"] == 1:      # 一行放得下：和文字一样坐在横线上，居中
                place(items, line_y(r) - bgap, (a.width - lw) / 2, out)
            elif ln["kind"] == "display":
                k = min(ln["need"], max_rows)
                top = line_y(r) - lh + 0.1 * lh
                bottom = line_y(r + k - 1) - bgap
                ytop = (top + bottom) / 2 - ln["h"] / 2
                asc = max([i.asc for i, _ in items if i.kind == "math"] + [0.8 * a.size * 0.6])
                place(items, ytop + asc, (a.width - lw) / 2, out)
            else:
                align = getattr(a, "align", "left")
                off = 0.0 if align == "left" else (a.width - lw) * (0.5 if align == "center" else 1.0)
                place(items, line_y(r) - bgap, off, out)
        out_pages.append(out)
    return out_pages
