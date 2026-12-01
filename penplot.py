#!/usr/bin/env python3
"""penplot：写字机排版文件（.penplot.json）的格式、编译、预览与命令行工具。

网页（笔记模式 / 表格模式）与命令行共用这里的编译逻辑，同一个文件在哪里打开结果都一样。
格式说明见 AGENTS.md 与 docs/penplot.schema.json。

命令行（不需要启动控制台，书写 send 除外）：
  penplot.py validate  doc.penplot.json              检查文件：结构、模板、字体缺字、公式能否解析
  penplot.py preview   doc.penplot.json -o a.png     成品预览图（模板照片 + 墨水笔迹），--page N
  penplot.py gcode     doc.penplot.json -o out.gcode 生成 G-code（多页时 out_p1.gcode …）
  penplot.py info      doc.penplot.json              页数、笔画数、预计书写时间
  penplot.py chars     "要写的文字"                    检查哪些字手写字体里没有
  penplot.py templates                               列出纸张模板及笔记格式参数
  penplot.py lineart   图片.png -o doc.penplot.json   图片 -> 描线稿，生成表格模式文件
  penplot.py send      doc.penplot.json [--page N]   交给正在运行的控制台书写（需人工已对点）

实时热编辑（浏览器里正打开的笔记 / 表格页面，改动 1 秒内显示，用户可撤销；--mode note|table 指定页面）：
  penplot.py live get   [-o 当前.json]               查看：笔记的全文和参数 / 表格的元素清单，以及用户当前选中的内容
  penplot.py live patch ops.json|-  [--note 说明]    增量修改（推荐），ops 见 AGENTS.md
  penplot.py live set   doc.penplot.json [--note]    整个替换画布
  penplot.py live preview -o a.png                   把当前画布渲染成成品预览图
"""
import argparse, copy, json, math, sys, urllib.error, urllib.request
from pathlib import Path
from types import SimpleNamespace as NS

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import plotter, rich, elements, templates_lib  # noqa: E402

FORMAT, VERSION = "penplot", 1
A4 = [210.0, 297.0]
DEFORM_DEFAULT = dict(rich.DEFORM_DEFAULT)
ELEMENT_TYPES = {"text", "latex", "rect", "ellipse", "line", "arrow", "svg"}

DEFAULTS = {
    "format": FORMAT, "version": VERSION,
    "mode": "note",                      # note | table
    "template": None,                    # 模板 id（templates/<id>.json），null = A4 空白
    "origin": None,                      # 定位点（纸面 mm）[x, y]；null = 默认
    "write": {"feed": 8000, "flip_y": False},
    "style": {"size": 7.5, "char_space": 0.0, "math_scale": 0.72, "deform": DEFORM_DEFAULT},
    "note": {"text": "", "baseline_gap": 1.2, "line_pad": 1.0, "indent": 0, "keep_blank": False,
             "free": {"line_height": 10.0, "left": 20.0, "top": 20.0, "width": 170.0, "height": 257.0}},
    "elements": [],
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def normalize(doc):
    """补全默认值；兼容旧版表格文档 {template, elements, origin}。"""
    if isinstance(doc, (str, Path)):
        doc = json.loads(Path(doc).read_text(encoding="utf-8"))
    if doc.get("format") != FORMAT:                      # 旧版表格文档
        doc = {"mode": "table", "template": doc.get("template") or None, "origin": doc.get("origin"),
               "elements": doc.get("elements", [])}
    d = _merge(DEFAULTS, doc)
    d["format"], d["version"] = FORMAT, VERSION
    if not d.get("template"):
        d["template"] = None
    for e in d["elements"]:
        e.setdefault("rot", 0); e.setdefault("jitter", 0.6); e.setdefault("seed", 1)
    return d


def load_template(tid):
    if not tid:
        return {"id": None, "paper": A4, "origin": [0.0, 0.0], "image": None}
    return templates_lib.load(tid)


def default_origin(d, t=None):
    t = t or load_template(d["template"])
    if d["mode"] == "note" and not d["template"]:
        return [20.0, 20.0]
    return list(t["origin"])


# ---------------------------------------------------------------- 校验
def validate(d, font=None):
    """返回 (errors, warnings)。"""
    errs, warns = [], []
    if d["mode"] not in ("note", "table"):
        errs.append(f"mode 必须是 note 或 table，现在是 {d['mode']!r}")
    t = None
    try:
        t = load_template(d["template"])
    except Exception:
        errs.append(f"找不到模板 {d['template']!r}（penplot.py templates 查看可用模板）")
    if d["mode"] == "note" and t and d["template"] and not t.get("rows"):
        errs.append(f"模板 {d['template']} 没有笔记格式（横线参数），只能用于表格模式")
    if d["origin"] is not None and (len(d["origin"]) != 2):
        errs.append("origin 应为 [x, y] 或 null")
    texts = []
    if d["mode"] == "note":
        texts.append(d["note"]["text"])
        if not d["note"]["text"].strip():
            warns.append("note.text 为空")
    else:
        for i, e in enumerate(d["elements"]):
            if e.get("type") not in ELEMENT_TYPES:
                errs.append(f"elements[{i}].type={e.get('type')!r} 不支持（{sorted(ELEMENT_TYPES)}）")
                continue
            for k in ("x", "y", "w", "h"):
                if not isinstance(e.get(k), (int, float)):
                    errs.append(f"elements[{i}] 缺少数值字段 {k}")
            if e["type"] == "text":
                texts.append(e.get("text", ""))
            if e["type"] == "svg" and not e.get("paths"):
                errs.append(f"elements[{i}] svg 缺少 paths")
            if t and all(isinstance(e.get(k), (int, float)) for k in ("x", "y", "w", "h")):
                W, H = t["paper"]
                c = elements.to_paper(e, [[(0, 0), (e["w"], 0), (e["w"], e["h"]), (0, e["h"])]])[0]   # 考虑旋转
                xs, ys = [p[0] for p in c], [p[1] for p in c]
                if min(xs) < -1 or min(ys) < -1 or max(xs) > W + 1 or max(ys) > H + 1:
                    warns.append(f"elements[{i}]（{e['type']}）超出纸面 {W}×{H}mm")
    if font:
        miss = missing_chars("\n".join(texts), font)
        if miss:
            warns.append("手写字体里没有这些字（会留空）：" + "".join(miss))
    return errs, warns


def missing_chars(text, font):
    import re
    plain = re.sub(r"\$\$.+?\$\$|\$[^$\n]+?\$|\\\(.+?\\\)|\\\[.+?\\\]", "", text, flags=re.S)
    return sorted({c for c in plain if not c.isspace() and c not in font.glyphs})


# ---------------------------------------------------------------- 编译
def compile_doc(d, font):
    """文档 -> {"paper", "image", "origin", "pages": [[stroke(纸面 mm), ...], ...]}。"""
    t = load_template(d["template"])
    origin = list(d["origin"]) if d["origin"] else default_origin(d, t)
    st = d["style"]
    if d["mode"] == "note":
        n = d["note"]
        a = NS(size=float(st["size"]), cjk_width=0.68, letter_gap=0.06, jitter=0.6, seed=None, align="left",
               indent=float(n["indent"]), math_scale=float(st["math_scale"]), char_space=float(st["char_space"]),
               deform=st.get("deform"), keep_blank=bool(n["keep_blank"]))
        if d["template"]:
            pad = float(n["line_pad"])
            a.rows, a.baseline_gap = t["rows"], float(n["baseline_gap"])
            a.margin_left, a.margin_top = t["origin"][0] + pad, t["origin"][1]     # 纸面坐标
            a.width = t["line_length"] - 2 * pad
        else:
            f = n["free"]
            a.line_height, a.width, a.height = float(f["line_height"]), float(f["width"]), float(f["height"])
            a.margin_left, a.margin_top = float(f["left"]), float(f["top"])
        pages = rich.layout_rich(n["text"], font, a)
    else:
        els = sorted(d["elements"], key=lambda e: (round(float(e["y"]) / 4), float(e["x"])))
        strokes = []
        for el in els:
            el = dict(el)
            if el["type"] == "text":
                el.setdefault("deform", st.get("deform"))
            s, meta = elements.render_local(el, font)
            strokes += elements.to_paper(el, s)
        pages = [[s for s in strokes if s]]
    return {"paper": list(t["paper"]), "image": t.get("image"), "origin": origin, "template": d["template"],
            "pages": pages}


def gcode_of(page, origin, d, cfg=None):
    cfg = cfg or {}
    ox, oy = origin
    machine = [[(x - ox, y - oy) for x, y in s] for s in page]
    a = NS(feed=int(d["write"]["feed"]), travel=8000, pen_down=float(cfg.get("pen_down", 5.0)),
           pen_up=float(cfg.get("pen_up", 0.0)), z_feed=int(cfg.get("z_feed", 5000)), flip_y=bool(d["write"]["flip_y"]))
    return plotter.to_gcode(machine, a), machine


def estimate_seconds(gcode_text):
    x = y = z = 0.0; f = 3000.0; t = 0.0
    import re
    for l in gcode_text.splitlines():
        u = l.strip().upper()
        if not u:
            continue
        g = {k: float(v) for k, v in re.findall(r"([XYZF])(-?[\d.]+)", u)}
        f = g.get("F", f)
        nx, ny, nz = g.get("X", x), g.get("Y", y), g.get("Z", z)
        dd = math.hypot(nx - x, ny - y, nz - z)
        if dd:
            t += dd / ((8000 if u.startswith("G0") else min(f, 8000)) / 60) + 0.025
        x, y, z = nx, ny, nz
    return t * 1.15


# ---------------------------------------------------------------- 成品预览（PNG）
INKS = {"black": (28, 23, 21), "blueblack": (80, 35, 28), "blue": (176, 63, 29), "red": (43, 23, 179)}   # BGR


def render_preview(result, page=0, out=None, ink="blueblack", pen_mm=0.5, px_per_mm=8, show_origin=False):
    import cv2, numpy as np
    W, H = result["paper"]
    Wp, Hp = int(W * px_per_mm), int(H * px_per_mm)
    if result.get("image"):
        img = cv2.imread(str(templates_lib.TDIR / result["image"]))
        img = cv2.resize(img, (Wp, Hp), interpolation=cv2.INTER_CUBIC)
    else:
        img = np.full((Hp, Wp, 3), (246, 250, 251), np.uint8)
    inkl = np.full_like(img, 255)
    color = INKS.get(ink, INKS["blueblack"])
    th = max(1, int(round(pen_mm * px_per_mm)))
    for s in result["pages"][page]:
        pts = np.int32([[x * px_per_mm, y * px_per_mm] for x, y in s])
        if len(pts) == 1 or (len(pts) == 2 and (pts[0] == pts[1]).all()):
            cv2.circle(inkl, tuple(int(v) for v in pts[0]), max(1, th // 2), color, -1, cv2.LINE_AA)
        else:
            cv2.polylines(inkl, [pts], False, color, th, cv2.LINE_AA)
    img = (img.astype(np.float32) * inkl.astype(np.float32) / 255).astype(np.uint8)    # 正片叠底
    if show_origin:
        ox, oy = (int(v * px_per_mm) for v in result["origin"])
        cv2.drawMarker(img, (ox, oy), (40, 40, 220), cv2.MARKER_CROSS, 6 * px_per_mm, 2)
    if out:
        cv2.imwrite(str(out), img)
    return img


# ---------------------------------------------------------------- 命令行
def _font():
    return plotter.StrokeFont(plotter.DEFAULT_FONT)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("validate", "info"):
        sub.add_parser(c).add_argument("doc")
    p = sub.add_parser("preview"); p.add_argument("doc"); p.add_argument("-o", "--out", required=True)
    p.add_argument("--page", type=int, default=1); p.add_argument("--ink", default="blueblack", choices=list(INKS))
    p.add_argument("--pen", type=float, default=0.5); p.add_argument("--res", type=float, default=8)
    p.add_argument("--show-origin", action="store_true")
    p = sub.add_parser("gcode"); p.add_argument("doc"); p.add_argument("-o", "--out", required=True)
    p = sub.add_parser("chars"); p.add_argument("text")
    sub.add_parser("templates")
    p = sub.add_parser("lineart"); p.add_argument("image"); p.add_argument("-o", "--out", required=True)
    p.add_argument("--detail", type=float, default=0.85); p.add_argument("--dark", type=float, default=0.7)
    p.add_argument("--edges", type=float, default=0.6); p.add_argument("--template", default=None)
    p.add_argument("--width", type=float, default=170, help="图在纸上的宽度 mm")
    p = sub.add_parser("send"); p.add_argument("doc"); p.add_argument("--page", type=int, default=1)
    p.add_argument("--server", default="http://127.0.0.1:8765"); p.add_argument("-y", "--yes", action="store_true")
    p = sub.add_parser("live"); p.add_argument("action", choices=["get", "patch", "set", "preview"])
    p.add_argument("file", nargs="?"); p.add_argument("-o", "--out"); p.add_argument("--note", default="")
    p.add_argument("--mode", choices=["note", "table"], help="指定页面；默认用最近在前台的页面")
    p.add_argument("--server", default="http://127.0.0.1:8765")
    a = ap.parse_args()

    if a.cmd == "live":
        return live_cmd(a)

    if a.cmd == "templates":
        for t in templates_lib.load_all():
            note = t.get("note")
            print(f"{t['id']:16s} {t['name']}  纸 {t['paper'][0]}×{t['paper'][1]}mm  定位点 {t['origin']}"
                  + (f"  笔记格式：{len(t['rows'])} 行，行距 {t['rows'][1] - t['rows'][0]:.2f}mm，每行 {t['line_length']}mm" if note else "  （无横线，仅表格模式）"))
        return
    if a.cmd == "chars":
        f = _font(); m = missing_chars(a.text, f)
        print("全部都有" if not m else "缺字：" + "".join(m)); return
    if a.cmd == "lineart":
        import cv2, lineart
        img = cv2.imread(a.image)
        if img is None:
            sys.exit("无法读取图片")
        polys, (w, h) = lineart.extract(img, detail=a.detail, dark=a.dark, edges=a.edges)
        t = load_template(a.template)
        W, H = t["paper"]; ww = min(a.width, W - 10); hh = ww * h / w
        doc = normalize({"format": FORMAT, "mode": "table", "template": a.template, "elements": [
            {"id": "lineart", "type": "svg", "x": round((W - ww) / 2, 1), "y": round(max(5, (H - hh) / 2), 1), "w": round(ww, 1),
             "h": round(hh, 1), "rot": 0, "jitter": 0.2, "seed": 1, "vb": [0, 0, w, h],
             "paths": [[[round(x, 1), round(y, 1)] for x, y in p] for p in polys]}]})
        Path(a.out).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        print(f"已生成 {a.out}：{len(polys)} 笔"); return

    d = normalize(a.doc)
    font = _font()
    errs, warns = validate(d, font)
    for w in warns:
        print("警告：", w, file=sys.stderr)
    if errs:
        for e in errs:
            print("错误：", e, file=sys.stderr)
        sys.exit(1)
    if a.cmd == "validate":
        print("OK"); return
    res = compile_doc(d, font)
    if a.cmd == "info":
        for i, pg in enumerate(res["pages"], 1):
            g, _ = gcode_of(pg, res["origin"], d)
            print(f"第 {i} 页：{len(pg)} 笔，{len(g.splitlines())} 行 G-code，预计 {estimate_seconds(g) / 60:.1f} 分钟")
        print(f"纸 {res['paper']}mm，模板 {res['template']}，定位点（机器原点，纸面 mm）{res['origin']}")
        return
    if a.cmd == "preview":
        render_preview(res, a.page - 1, a.out, a.ink, a.pen, a.res, a.show_origin)
        print(f"预览：{a.out}"); return
    if a.cmd == "gcode":
        out = Path(a.out)
        for i, pg in enumerate(res["pages"], 1):
            p = out if len(res["pages"]) == 1 else out.with_name(f"{out.stem}_p{i}{out.suffix}")
            p.write_text(gcode_of(pg, res["origin"], d)[0], encoding="utf-8"); print(p)
        return
    if a.cmd == "send":
        if not a.yes:
            input(f"确认：纸已放好，笔尖已对准定位点 {res['origin']}（纸面 mm）并已“锁定设原点”？回车开始书写，Ctrl-C 取消 ")
        body = json.dumps({"doc": d, "page": a.page - 1}).encode()
        r = json.loads(urllib.request.urlopen(urllib.request.Request(a.server + "/api/doc_write", data=body,
                                                                     headers={"Content-Type": "application/json"})).read())
        print(r if not r.get("ok") else f"已开始书写 {r['file']}（{r['lines']} 行）；进度见 {a.server}/api/state")


def _http(server, path, body=None):
    req = urllib.request.Request(server + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=120).read())
    except urllib.error.HTTPError as e:            # 服务端业务错误：{"ok": false, "error": ...}
        try:
            return json.loads(e.read())
        except Exception:
            sys.exit(f"控制台返回错误 {e.code}")
    except urllib.error.URLError as e:
        sys.exit(f"连不上控制台 {server}（{e}）。请先启动 console.py 并在浏览器打开表格模式。")


def _el_brief(e):
    t = e.get("type")
    c = {"text": lambda: e.get("text", "").replace("\n", "⏎")[:40], "latex": lambda: e.get("latex", "")[:40],
         "svg": lambda: f"{len(e.get('paths', []))} 笔"}.get(t, lambda: "")()
    size = f" 字号{e['size']}" if "size" in e else ""
    rot = f" 旋转{e['rot']}°" if e.get("rot") else ""
    return f"{e.get('id')}  {t:7s} x={e['x']:.1f} y={e['y']:.1f} w={e['w']:.1f} h={e['h']:.1f}{size}{rot}  {c}"


def live_cmd(a):
    q = f"?mode={a.mode}" if a.mode else ""
    if a.action in ("get", "preview"):
        r = _http(a.server, "/api/live" + q)
        if not r.get("ok") or not r.get("doc"):
            sys.exit(r.get("error") or "页面没有打开（浏览器打开 http://127.0.0.1:8765/note 或 /table 后再试）")
        d, m = r["doc"], r["mode"]
        if a.action == "preview":
            if not a.out:
                sys.exit("需要 -o 输出图片路径")
            dd = normalize(d); res = compile_doc(dd, _font())
            out = Path(a.out)
            for i in range(len(res["pages"])):
                p = out if i == 0 else out.with_name(f"{out.stem}_p{i + 1}{out.suffix}")
                render_preview(res, i, p, show_origin=True); print(f"预览：{p}")
            print(f"（{m} 模式，rev {r['rev']}，共 {len(res['pages'])} 页）"); return
        if a.out:
            Path(a.out).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        t = load_template(d.get("template"))
        opened = "、".join(k for k, v in (r.get("open") or {}).items() if v)
        print(f"{'笔记' if m == 'note' else '表格'}模式（{m}）rev {r['rev']}（最后由 {'AI' if r['by'] == 'ai' else '用户'} 修改）  "
              f"模板 {d.get('template') or 'A4 白纸'} 纸 {t['paper'][0]}×{t['paper'][1]}mm  定位点 {d.get('origin') or '默认'}"
              + (f"  [前台页面：{opened}]" if opened else ""))
        if m == "note":
            st, n = d.get("style", {}), d.get("note", {})
            sel = r.get("sel") or {}
            print(f"字号 {st.get('size')}  字间距 {st.get('char_space')}  公式比例 {st.get('math_scale')}  "
                  f"字底离横线 {n.get('baseline_gap')}  行首留白 {n.get('line_pad')}  段首缩进 {n.get('indent')}  保留空行 {n.get('keep_blank')}")
            if isinstance(sel, dict) and sel.get("end", 0) > sel.get("start", 0):
                print(f"用户当前选中文字 [{sel['start']}, {sel['end']}]：{sel.get('text', '')[:200]!r}")
            else:
                print("用户当前没有选中文字" + (f"（光标在 {sel.get('start')}）" if isinstance(sel, dict) and sel else ""))
            text = n.get("text", "")
            print(f"----- 文字（{len(text)} 字符）-----")
            print(text)
            print("-----")
        else:
            sel = r.get("sel") or []
            print(f"用户当前选中：{', '.join(sel) or '无'}")
            print(f"元素 {len(d.get('elements', []))} 个：")
            for e in d.get("elements", []):
                print(("▶ " if e.get("id") in sel else "  ") + _el_brief(e))
        if a.out:
            print(f"完整 JSON：{a.out}")
        return
    if not a.file:
        sys.exit("需要文件参数（- 表示从标准输入读取）")
    src = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
    body = json.loads(src)
    if a.action == "set":
        body = {"doc": body}
    elif isinstance(body, list):
        body = {"ops": body}
    if a.note:
        body["note"] = a.note
    if a.mode:
        body["mode"] = a.mode
    r = _http(a.server, "/api/live/edit", body)
    if not r.get("ok"):
        sys.exit("失败：" + r.get("error", str(r)))
    for w in r.get("warnings", []):
        print("警告：", w, file=sys.stderr)
    t = r["touched"]
    what = (f"文字 [{t[0]}, {t[1]}]" if t else "参数") if r["mode"] == "note" else ("元素 " + (", ".join(t) or "无"))
    print(f"已更新{'笔记' if r['mode'] == 'note' else '表格画布'} rev {r['rev']}，涉及{what}")

if __name__ == "__main__":
    main()
