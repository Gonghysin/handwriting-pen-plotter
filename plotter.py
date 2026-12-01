#!/usr/bin/env python3
"""手写字写字机工具链：纯文本 -> 手写字体排版 -> G-code -> 预览 / 串口直写。

G-code 格式与原写字机软件导出的一致：
  G21 / G90 / F10000，毫米、绝对坐标；Z5 = 落笔，Z0 = 抬笔；Y 轴向下增长；结尾回 X0Y0。

子命令：
  preview  <gcode...>            把 G-code 路径画成 PNG
  gen      <text|-f file> -o out 生成 G-code（同时出预览图）
  send     <gcode> [--port]      通过串口流式发送给写字机（GRBL 协议，逐行等 ok）
  write    <text|-f file>        gen + send 一步完成
  frame    <gcode>               抬笔沿书写区域外框走一圈，用来对纸
  ports                          列出串口
"""
import argparse, glob, json, math, os, random, re, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 单线笔画字体：环境变量 PLOTTER_FONT 优先，否则用 fonts/font.json（格式见 docs/README）
DEFAULT_FONT = Path(os.environ.get("PLOTTER_FONT") or (HERE / "fonts" / "font.json"))
EM = 600.0           # 字体 JSON 的 em 框（0..600，y 向下）
BASELINE = 490.0     # 字体基线大约位置（em 单位）

# ---------------------------------------------------------------- 字体
class StrokeFont:
    def __init__(self, path):
        self.glyphs = json.load(open(path, encoding="utf-8"))
        # 英文句点在字体里是一个小圆圈，写出来像中文句号“。”：换成与冒号点同尺寸的短点
        if "." in self.glyphs:
            pts = [v for st in self.glyphs["."] for v in zip(st[0::2], st[1::2])]
            cx = sum(p[0] for p in pts) / len(pts); cy = sum(p[1] for p in pts) / len(pts)
            self.glyphs["."] = [[cx - 7, cy - 5, cx + 1, cy + 1, cx + 7, cy + 5]]
        self.bbox = {}
        for ch, strokes in self.glyphs.items():
            xs = [v for s in strokes for v in s[0::2]]
            ys = [v for s in strokes for v in s[1::2]]
            if xs:
                self.bbox[ch] = (min(xs), max(xs), min(ys), max(ys))

    def has(self, ch):
        return ch in self.glyphs

    def strokes(self, ch):
        return [list(zip(s[0::2], s[1::2])) for s in self.glyphs.get(ch, [])]


def is_cjk(ch):
    o = ord(ch)
    return (0x2E80 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF
            or 0x3000 <= o <= 0x303F or 0x2010 <= o <= 0x206F)

CJK_PUNCT_NARROW = set("，。、；：！？”’）》」』】")    # 只占半格
CJK_PUNCT_OPEN = set("“‘（《「『【")
NO_LINE_START = set("，。、；：！？）》」』】”’,.;:!?)]}%")
NO_LINE_END = set("（《「『【“‘([{")

# ---------------------------------------------------------------- 排版
def layout(text, font, a):
    """返回 [(strokes_mm, ...)]，每个笔画是 [(x,y),...]（毫米，纸面坐标）。"""
    s = a.size / EM                     # em 单位 -> mm
    rng = random.Random(a.seed)
    cjk_adv = a.size * a.cjk_width
    space_adv = a.size * 0.30
    gap = a.size * a.letter_gap

    def advance_of(ch):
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
        return (x1 - x0) * s + gap      # 西文：按字形宽度比例排

    # 1) 切成 token：CJK 单字一个 token，西文单词一个 token（不断词）
    lines_out = []                      # 每行 [(ch, x_mm), ...]
    max_w = a.width
    for para in text.split("\n"):
        tokens = re.findall(r"[A-Za-z0-9_\-'\.]+|\s|.", para)
        line, x = [], a.indent * cjk_adv if para.strip() else 0
        for tok in tokens:
            w = sum(advance_of(c) for c in tok)
            if x + w > max_w and line and not tok.isspace():
                # 避头尾：标点不放行首 —— 允许挤出边界一点
                if tok[0] in NO_LINE_START and x + w <= max_w + cjk_adv:
                    pass
                else:
                    # 行尾的开括号挪到下一行
                    carry = []
                    while line and line[-1][0] in NO_LINE_END:
                        carry.insert(0, line.pop()[0])
                    lines_out.append(line)
                    line, x = [], 0
                    for c in carry:
                        line.append((c, x)); x += advance_of(c)
                    if len(tok) > 1 and w > max_w:      # 超长单词硬切
                        for c in tok:
                            if x + advance_of(c) > max_w and line:
                                lines_out.append(line); line, x = [], 0
                            line.append((c, x)); x += advance_of(c)
                        continue
            if tok.isspace() and not line:
                continue                                # 行首空格丢掉
            for c in tok:
                line.append((c, x)); x += advance_of(c)
        lines_out.append(line)

    # 2) 放到纸面
    rows = getattr(a, "rows", None)          # 模板：每条书写横线的 y（mm）
    max_lines = len(rows) if rows else int((a.height - a.size) // a.line_height) + 1
    pages, page = [], []
    for line in lines_out:
        if len(page) >= max_lines:
            pages.append(page); page = []
        page.append(line)
    pages.append(page)

    out_pages = []
    for page in pages:
        strokes_mm = []
        for row, line in enumerate(page):
            if rows:   # 字的基线落在横线上方 baseline_gap 处
                base_y = a.margin_top + rows[row] - getattr(a, "baseline_gap", 1.2) - a.size * 0.8
            else:
                base_y = a.margin_top + row * a.line_height
            drift = 0.0
            off = 0.0
            align = getattr(a, "align", "left")
            if align in ("center", "right"):
                vis = [(c, x) for c, x in line if not c.isspace()]
                if vis:
                    lw = vis[-1][1] + advance_of(vis[-1][0])
                    off = (a.width - lw) * (0.5 if align == "center" else 1.0)
            for ch, x in line:
                if ch.isspace() or ch not in font.glyphs:
                    if not ch.isspace():
                        print(f"[警告] 字体里没有字符 {ch!r}，已留空", file=sys.stderr)
                    continue
                x0, x1, y0, y1 = font.bbox[ch]
                # 字形在 em 中的水平定位
                if ch in CJK_PUNCT_NARROW:
                    ox = -x0 * s + a.size * 0.03
                elif ch in CJK_PUNCT_OPEN:
                    ox = (cjk_adv * 0.55) - x1 * s - a.size * 0.03
                elif is_cjk(ch):
                    ox = cjk_adv / 2 - (x0 + x1) / 2 * s      # 居中
                else:
                    ox = -x0 * s
                # 自然抖动：位置 / 大小 / 角度 / 基线漂移
                j = a.jitter
                drift += rng.gauss(0, 0.04 * j) * a.size
                drift *= 0.85
                dx = rng.gauss(0, 0.03 * j) * a.size
                dy = rng.gauss(0, 0.03 * j) * a.size + drift
                sc = 1 + rng.gauss(0, 0.04 * j)
                rot = math.radians(rng.gauss(0, 2.0 * j))
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                cr, sr = math.cos(rot), math.sin(rot)
                for st in font.strokes(ch):
                    pts = []
                    for (gx, gy) in st:
                        ux, uy = (gx - cx) * sc, (gy - cy) * sc
                        ux, uy = ux * cr - uy * sr + cx, ux * sr + uy * cr + cy
                        px = a.margin_left + off + x + ox + ux * s + dx
                        py = base_y + (uy - BASELINE) * s + a.size * 0.8 + dy
                        pts.append((round(px, 3), round(py, 3)))
                    if len(pts) == 1:
                        pts.append(pts[0])
                    strokes_mm.append(pts)
        out_pages.append(strokes_mm)
    return out_pages

# ---------------------------------------------------------------- G-code
def to_gcode(strokes, a):
    f = a.feed
    zf = getattr(a, "z_feed", None) or f
    ys = -1 if getattr(a, "flip_y", False) else 1     # 机器 Y 轴方向与纸面相反时取反
    L = ["", "G21", "G90", f"F{f}", f"G1G90 Z{a.pen_up:.2f}F{zf}", f"G1G90 Z{a.pen_up:.2f}F{zf}"]
    for st in strokes:
        x, y = st[0]
        L.append(f"G0 X{x:.3f}Y{y*ys:.3f}F{a.travel}")
        L.append(f"G1G90 Z{a.pen_down:.2f}F{zf}")
        for x, y in st:
            L.append(f"G1 X{x:.3f}Y{y*ys:.3f}F{f}")
        L.append(f"G1G90 Z{a.pen_up:.2f}F{zf}")
    L.append("G90G0 X0Y0")
    L.append("")
    return "\n".join(L)


def parse_gcode(path, down_threshold=2.5):
    x = y = 0.0; down = False; strokes = []; cur = None
    for line in open(path, encoding="utf-8", errors="ignore"):
        u = line.split(";")[0].upper()
        z = re.search(r"Z(-?[\d.]+)", u)
        if z:
            nd = float(z.group(1)) > down_threshold
            if nd and not down:
                cur = [(x, y)]; strokes.append(cur)
            down = nd
        mx = re.search(r"X(-?[\d.]+)", u); my = re.search(r"Y(-?[\d.]+)", u)
        if mx or my:
            x = float(mx.group(1)) if mx else x
            y = float(my.group(1)) if my else y
            if down:
                cur.append((x, y))
    return strokes


def render(strokes, png, title="", paper=None):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "Heiti SC", "STHeiti", "DejaVu Sans"]
    xs =[p[0] for s in strokes for p in s] or [0]; ys = [p[1] for s in strokes for p in s] or [0]
    W = paper[0] if paper else max(xs) + 5
    H = paper[1] if paper else max(ys) + 5
    fig = plt.figure(figsize=(7, 7 * H / W))
    ax = fig.add_subplot(111)
    if paper:
        ax.add_patch(plt.Rectangle((0, 0), W, H, fill=False, ec="#bbb", lw=0.8, ls="--"))
    for s in strokes:
        ax.plot([p[0] for p in s], [p[1] for p in s], "-", color="#1a237e", lw=0.7, solid_capstyle="round")
    ax.set_xlim(-3, W + 3); ax.set_ylim(H + 3, -3); ax.set_aspect("equal")
    ax.set_title(title, fontsize=9); ax.tick_params(labelsize=7)
    fig.savefig(png, dpi=150, bbox_inches="tight"); plt.close(fig)
    print(f"预览: {png}  (笔画 {len(strokes)}，X {min(xs):.1f}~{max(xs):.1f} mm，Y {min(ys):.1f}~{max(ys):.1f} mm)")

# ---------------------------------------------------------------- 串口
def list_ports():
    pats = ["/dev/cu.usbserial*", "/dev/cu.wchusbserial*", "/dev/cu.usbmodem*", "/dev/cu.SLAB*", "/dev/ttyUSB*", "/dev/ttyACM*"]
    return sorted({p for pat in pats for p in glob.glob(pat)})


def open_grbl(port, baud):
    import serial
    if not port:
        ps = list_ports()
        if not ps:
            sys.exit("没找到写字机串口（/dev/cu.usbserial* / wchusbserial* / usbmodem*）。请插上 USB 线；"
                     "若用 CH340 芯片且一直不出现，需要装 WCH 驱动。")
        port = ps[0]
        print(f"自动选择串口: {port}")
    ser = serial.Serial(port, baud, timeout=0.2)
    ser.write(b"\r\n\r\n"); time.sleep(2.0)
    banner = ser.read(ser.in_waiting or 1).decode(errors="ignore").strip()
    if banner:
        print("控制器:", banner.replace("\r\n", " | "))
    ser.reset_input_buffer()
    return ser


def send_lines(ser, lines, verbose=False):
    """GRBL 字符计数流式发送（填满 128 字节接收缓冲，连续运动）。Ctrl-C 时 feed hold + 软复位 + 抬笔。"""
    lines = [l.split(";")[0].strip() for l in lines]
    lines = [l for l in lines if l]
    n = len(lines); t0 = time.time()
    inflight = []; sent = 0; i = 0
    try:
        while i < n:
            while sent < n and sum(len(x) + 1 for x in inflight) + len(lines[sent]) + 1 <= 120:
                ser.write((lines[sent] + "\n").encode()); inflight.append(lines[sent]); sent += 1
            r = ser.readline().decode(errors="ignore").strip()
            if not r:
                continue
            if r.startswith("ALARM"):
                raise RuntimeError(r)
            if not r.startswith(("ok", "error")):
                if verbose:
                    print("  <", r)
                continue
            l = inflight.pop(0); i += 1
            if r.startswith("error"):
                print(f"\n第 {i} 行 `{l}` -> {r}")
            if i % 50 == 0 or i == n:
                el = time.time() - t0
                eta = el / i * (n - i)
                print(f"\r进度 {i}/{n} ({i*100//n}%)  已用 {el/60:.1f} 分  剩余约 {eta/60:.1f} 分   ", end="", flush=True)
        print("\n完成。")
    except KeyboardInterrupt:
        print("\n中断：暂停并复位，抬笔...")
        ser.write(b"!"); time.sleep(0.3); ser.write(b"\x18"); time.sleep(2)
        ser.reset_input_buffer()
        for c in ("$X", "G90", "G1G90 Z0.0F10000"):
            ser.write((c + "\n").encode()); time.sleep(0.3)
        raise SystemExit(1)

# ---------------------------------------------------------------- CLI
def add_layout_args(p):
    p.add_argument("text", nargs="?", help="要写的文字（或用 -f 指定文本文件）")
    p.add_argument("-f", "--file", help="文本文件（UTF-8）")
    p.add_argument("-o", "--out", default=str(HERE / "out" / "output.gcode"))
    p.add_argument("--font", default=str(DEFAULT_FONT), help="笔画字体 JSON")
    p.add_argument("--size", type=float, default=8.0, help="字号：em 框大小 mm（汉字实际约为其 65%%）")
    p.add_argument("--cjk-width", type=float, default=0.68, help="汉字字距（相对字号）")
    p.add_argument("--letter-gap", type=float, default=0.06, help="西文字母间距（相对字号）")
    p.add_argument("--line-height", type=float, default=10.0, help="行距 mm")
    p.add_argument("--width", type=float, default=160.0, help="书写区宽 mm")
    p.add_argument("--height", type=float, default=195.0, help="书写区高 mm（超出自动分页）")
    p.add_argument("--margin-left", type=float, default=0.0)
    p.add_argument("--margin-top", type=float, default=2.0)
    p.add_argument("--indent", type=float, default=0, help="段首缩进（汉字个数）")
    p.add_argument("--jitter", type=float, default=0.6, help="手写抖动强度，0 为完全规整")
    p.add_argument("--seed", type=int, default=None)
    add_machine_args(p)


def add_machine_args(p):
    p.add_argument("--feed", type=int, default=10000, help="书写速度 F")
    p.add_argument("--travel", type=int, default=10000, help="空走速度 F")
    p.add_argument("--pen-down", type=float, default=5.0)
    p.add_argument("--pen-up", type=float, default=0.0)
    p.add_argument("--z-feed", type=int, default=None, help="抬落笔速度 F（默认同书写速度）")
    p.add_argument("--flip-y", action="store_true", help="机器 Y+ 朝纸的上方时加这个")
    p.add_argument("--port", default=None)
    p.add_argument("--baud", type=int, default=115200)


def get_text(a):
    if a.file:
        return Path(a.file).read_text(encoding="utf-8")
    if a.text:
        return a.text.replace("\\n", "\n")
    if not sys.stdin.isatty():
        return sys.stdin.read()
    sys.exit("请提供文字或 -f 文本文件")


def cmd_gen(a):
    text = get_text(a)
    font = StrokeFont(a.font)
    pages = layout(text, font, a)
    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    files = []
    for i, strokes in enumerate(pages, 1):
        p = out if len(pages) == 1 else out.with_name(f"{out.stem}_p{i}{out.suffix}")
        p.write_text(to_gcode(strokes, a), encoding="utf-8")
        print(f"G-code: {p}")
        render(strokes, p.with_suffix(".png"), p.name, paper=(a.width + a.margin_left, a.height + a.margin_top))
        files.append(p)
    return files


def cmd_send(a, files=None):
    files = files or [Path(a.gcode)]
    ser = open_grbl(a.port, a.baud)
    try:
        for i, f in enumerate(files):
            if i:
                input(f"\n请换纸后按回车开始写第 {i+1} 页 ({f.name})...")
            print(f"开始书写 {f}")
            send_lines(ser, open(f, encoding="utf-8").read().splitlines(), a.verbose)
    finally:
        ser.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preview"); p.add_argument("gcode", nargs="+")
    p = sub.add_parser("gen"); add_layout_args(p)
    p = sub.add_parser("write"); add_layout_args(p)
    p.add_argument("-y", "--yes", action="store_true", help="不确认直接开写"); p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("send"); p.add_argument("gcode"); add_machine_args(p); p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("frame"); p.add_argument("gcode"); add_machine_args(p)
    sub.add_parser("ports")
    a = ap.parse_args()

    if a.cmd == "preview":
        for g in a.gcode:
            render(parse_gcode(g), Path(g).with_suffix(".png"), Path(g).name)
    elif a.cmd == "gen":
        cmd_gen(a)
    elif a.cmd == "write":
        files = cmd_gen(a)
        if not a.yes:
            input("\n检查预览图无误、纸已放好、笔在原点后，按回车开始书写（Ctrl-C 取消）...")
        a.verbose = getattr(a, "verbose", False)
        cmd_send(a, files)
    elif a.cmd == "send":
        cmd_send(a)
    elif a.cmd == "frame":
        st = parse_gcode(a.gcode)
        xs = [p[0] for s in st for p in s]; ys = [p[1] for s in st for p in s]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        print(f"外框 X {x0:.1f}~{x1:.1f}  Y {y0:.1f}~{y1:.1f}（抬笔走框）")
        ser = open_grbl(a.port, a.baud)
        send_lines(ser, ["G21", "G90", f"G1G90 Z{a.pen_up}F{a.feed}",
                         *(f"G0 X{x:.2f}Y{y:.2f}F{a.travel}" for x, y in [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]),
                         "G90G0 X0Y0"])
        ser.close()
    elif a.cmd == "ports":
        print("\n".join(list_ports()) or "未发现 USB 串口设备")


if __name__ == "__main__":
    main()
