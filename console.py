#!/usr/bin/env python3
"""写字机本地手动控制台（离线）。

运行：.venv/bin/python console.py      然后浏览器打开 http://127.0.0.1:8765
日志：logs/操作日志_YYYYMMDD.log（每条操作、发出的指令、机器回复）
"""
import glob, json, math, queue, re, threading, time, datetime, sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import serial

from paths import RES, DATA
HERE = RES
LOG_DIR = DATA / "logs"; LOG_DIR.mkdir(exist_ok=True)
CFG_FILE = DATA / "console_config.json"
import os
HOST, PORT = "127.0.0.1", int(os.environ.get("PLOTTER_PORT", "8765"))   # 原生 app 用空闲端口（app.py），命令行默认 8765
BAUD = 115200

DEFAULT_CFG = {"pen_down": 5.0, "pen_up": 0.0, "feed": 1500, "z_feed": 3000,
               "auto_release": True}   # 没有书写任务、笔抬起时电机断电（可手推笔架）


def load_cfg():
    try:
        return {**DEFAULT_CFG, **json.loads(CFG_FILE.read_text(encoding="utf-8"))}
    except Exception:
        return dict(DEFAULT_CFG)


def save_cfg(cfg):
    CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


log_lock = threading.Lock()
recent_logs = []


def log(kind, msg):
    now = datetime.datetime.now()
    line = f"{now:%Y-%m-%d %H:%M:%S.%f}"[:-3] + f" [{kind}] {msg}"
    with log_lock:
        with open(LOG_DIR / f"操作日志_{now:%Y%m%d}.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
        recent_logs.append(line)
        del recent_logs[:-300]
    print(line, flush=True)


class Machine:
    def __init__(self):
        self.ser = None
        self.port = None
        self.status = "未连接"
        self.raw_status = ""
        self.wco = [0.0, 0.0, 0.0]
        self.cmd_lock = threading.Lock()
        self.replies = queue.Queue()
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._poller, daemon=True).start()

    def ports(self):
        return sorted(set(glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.wchusbserial*")
                          + glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.SLAB*")))

    def connect(self, port=None):
        self.disconnect()
        port = port or (self.ports() or [None])[0]
        if not port:
            raise RuntimeError("没找到写字机串口，请检查 USB 线")
        self.ser = serial.Serial(port, BAUD, timeout=0.1)
        self.port = port
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        log("连接", f"{port} @ {BAUD}")

    def disconnect(self):
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            log("连接", f"断开 {self.port}")
        self.ser = None
        self.status = "未连接"

    def _reader(self):
        buf = b""
        while self.alive:
            s = self.ser
            if not s:
                time.sleep(0.2); continue
            try:
                d = s.read(256)
            except Exception as e:
                log("错误", f"串口读取失败: {e}")
                self.ser = None; self.status = "未连接"; continue
            if not d:
                continue
            buf += d
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                t = line.decode(errors="ignore").strip()
                if not t:
                    continue
                if t.startswith("<"):
                    self.raw_status = t
                    for part in t.strip("<>").split("|"):
                        if part.startswith("WCO:"):
                            try:
                                self.wco = [float(v) for v in part[4:].split(",")]
                            except Exception:
                                pass
                    self.status = t[1:].split("|")[0]
                elif t.startswith(("ok", "error")):
                    self.replies.put(t)
                else:
                    log("机器", t)
                    if t.startswith("ALARM"):
                        self.replies.put(t)

    def _poller(self):
        while self.alive:
            if self.ser:
                try:
                    self.ser.write(b"?")
                except Exception:
                    pass
            time.sleep(0.4)

    def realtime(self, b, name):
        if not self.ser:
            raise RuntimeError("未连接")
        self.ser.write(b)
        log("实时", name)

    def send(self, cmds, timeout=120):
        if not self.ser:
            raise RuntimeError("未连接")
        out = []
        with self.cmd_lock:
            while not self.replies.empty():
                self.replies.get_nowait()
            for c in cmds:
                self.ser.write((c + "\n").encode())
                try:
                    r = self.replies.get(timeout=timeout)
                except queue.Empty:
                    r = "超时无回复"
                log("指令", f"{c}  ->  {r}")
                out.append([c, r])
                if not r.startswith("ok"):
                    break
        return out

    def pos(self):
        """返回工作坐标（WPos = MPos - WCO），与 G-code 里的坐标一致。"""
        s = self.raw_status
        for part in s.strip("<>").split("|"):
            try:
                if part.startswith("WPos:"):
                    return [float(v) for v in part[5:].split(",")]
                if part.startswith("MPos:"):
                    m = [float(v) for v in part[5:].split(",")]
                    return [a - b for a, b in zip(m, self.wco)]
            except Exception:
                pass
        return None


M = Machine()
CFG = load_cfg()

# ---------------------------------------------------------------- 写字任务
sys.path.insert(0, str(HERE))
import plotter  # noqa: E402
import rich, elements, templates_lib, penplot  # noqa: E402

_font = None
JOB = {"running": False, "paused": False, "i": 0, "n": 0, "file": "", "msg": "", "stop": False, "t0": 0}
PAGES = []          # 最近一次生成的 [(gcode_path, strokes)]

# ---------------------------------------------------------------- 实时画布（AI 热编辑）
# 笔记模式 / 表格模式页面把当前内容推到这里（by=ui）；AI 读取 / 修改（by=ai）后，页面在 1 秒内拉取并显示。
# 每个模式一个通道；AI 不指定 mode 时用最近活动的页面。
def _chan():
    return {"rev": 0, "doc": None, "by": "", "client": "", "name": "", "sel": [], "touched": [], "t": 0, "seen": 0, "note": ""}


LIVES = {"table": _chan(), "note": _chan()}
LIVE = LIVES["table"]          # 兼容旧引用
LIVE_LOCK = threading.Lock()
ELEMENT_DEFAULTS = {"rot": 0, "jitter": 0.6}


def live_mode(m=None):
    if m in LIVES:
        return m
    open_ = [k for k, c in LIVES.items() if c["doc"] is not None]
    if not open_:
        raise RuntimeError("笔记模式 / 表格模式页面都没有打开（请先在浏览器打开 http://127.0.0.1:8765/note 或 /table）")
    return max(open_, key=lambda k: LIVES[k]["seen"])


def live_view(m=None):
    m = live_mode(m)
    c = LIVES[m]
    return {"mode": m, **{k: c[k] for k in ("rev", "doc", "by", "name", "sel", "touched", "t", "note")},
            "open": {k: v["doc"] is not None and time.time() - v["seen"] < 10 for k, v in LIVES.items()}}


def _note_ops(doc, ops):
    """笔记模式的文字操作。返回改动后文字中被改区域 [start, end]。"""
    n = doc.setdefault("note", {})
    t = n.get("text", "")
    rng = None
    for op in ops:
        k = op.get("op")
        if k == "set_text":
            t = op["text"]; rng = [0, len(t)]
        elif k == "append":
            sep = op.get("sep", "\n" if t and not t.endswith("\n") else "")
            rng = [len(t) + len(sep), len(t) + len(sep) + len(op["text"])]; t = t + sep + op["text"]
        elif k == "insert":
            i = max(0, min(len(t), int(op.get("at", len(t)))))
            t = t[:i] + op["text"] + t[i:]; rng = [i, i + len(op["text"])]
        elif k == "replace":
            f, r = op["find"], op.get("text", op.get("replace", ""))
            if f not in t:
                raise RuntimeError(f"文字里找不到：{f[:40]!r}")
            cnt = int(op.get("count", 1))           # 0 = 全部
            i = t.index(f); t = t.replace(f, r, cnt if cnt > 0 else -1); rng = [i, i + len(r)]
        elif k == "replace_range":
            a, b = int(op["start"]), int(op["end"])
            t = t[:a] + op["text"] + t[b:]; rng = [a, a + len(op["text"])]
        elif k == "set":                             # 改排版参数：{"style":{…}, "note":{…}, "template":…, "origin":…, "write":{…}}
            for key in ("template", "origin"):
                if key in op:
                    doc[key] = op[key]
            for key in ("style", "write"):
                if key in op:
                    doc[key] = {**doc.get(key, {}), **op[key]}
            if "note" in op:
                n.update({kk: vv for kk, vv in op["note"].items() if kk != "text"})
        else:
            raise RuntimeError(f"笔记模式未知操作 {k}（set_text / append / insert / replace / replace_range / set）")
    n["text"] = t
    return rng


def _table_ops(doc, a):
    import random, uuid
    els = doc.setdefault("elements", [])
    touched = []

    def find(i):
        for e in els:
            if e.get("id") == i:
                return e
        raise RuntimeError(f"没有 id={i} 的元素")

    for op in a.get("ops", []):
        k = op.get("op")
        if k == "add":
            e = {**ELEMENT_DEFAULTS, "seed": random.randint(1, 999999), **op["element"]}
            e.setdefault("id", uuid.uuid4().hex[:7])
            els.append(e); touched.append(e["id"])
        elif k == "update":
            e = find(op["id"]); e.update(op.get("set", {}))
            for key in op.get("unset", []):
                e.pop(key, None)
            touched.append(e["id"])
        elif k == "move":
            e = find(op["id"]); e["x"] = round(e["x"] + float(op.get("dx", 0)), 2); e["y"] = round(e["y"] + float(op.get("dy", 0)), 2)
            touched.append(e["id"])
        elif k == "delete":
            find(op["id"]); els[:] = [e for e in els if e.get("id") != op["id"]]
        elif k == "clear":
            els.clear()
        elif k == "meta":
            for key in ("template", "origin", "style", "write"):
                if key in op:
                    doc[key] = op[key]
        else:
            raise RuntimeError(f"表格模式未知操作 {k}（add / update / move / delete / clear / meta）")
    for e in els:
        for key, v in ELEMENT_DEFAULTS.items():
            e.setdefault(key, v)
        e.setdefault("seed", random.randint(1, 999999))
    return [t for t in touched if any(e.get("id") == t for e in els)]


def live_apply(a):
    """AI 修改实时内容。a = {"mode"?, "ops":[...]} 或 {"doc":{...}}；可带 base_rev 做冲突检测、note 说明改了什么。"""
    with LIVE_LOCK:
        m = live_mode(a.get("mode"))
        c = LIVES[m]
        if a.get("base_rev") is not None and int(a["base_rev"]) != c["rev"]:
            raise RuntimeError(f"内容已被改动（当前 rev={c['rev']}，你基于 {a['base_rev']}），请重新读取后再改")
        doc = json.loads(json.dumps(c["doc"]))
        if "doc" in a:
            nd = penplot.normalize(a["doc"])
            if nd["mode"] != m:
                raise RuntimeError(f"文件是 {nd['mode']} 模式，当前页面是 {m} 模式")
            doc = nd
        if m == "note":
            rng = _note_ops(doc, a.get("ops", []))
            touched = rng or ([0, len(doc["note"]["text"])] if "doc" in a else [])
        else:
            touched = _table_ops(doc, a)
            if "doc" in a:
                touched = [e.get("id") for e in doc.get("elements", [])]
        errs, warns = penplot.validate(penplot.normalize(doc))
        if errs:
            raise RuntimeError("；".join(errs))
        c.update(doc=doc, rev=c["rev"] + 1, by="ai", client="", touched=touched, t=time.time(), note=str(a.get("note", ""))[:200])
        log("AI", f"热编辑{'笔记' if m == 'note' else '表格'} rev {c['rev']}：{a.get('note') or ''}（{len(a.get('ops', []))} 个操作）")
        return {"mode": m, "rev": c["rev"], "touched": touched, "warnings": warns}


def live_push(a):
    """页面推送当前内容。若 AI 的修改页面还没拉取，拒绝（页面会先拉取 AI 版本）。"""
    with LIVE_LOCK:
        c = LIVES[a.get("mode", "table")]
        base = int(a.get("base_rev", 0))
        if c["by"] == "ai" and base < c["rev"]:
            return {"ok": False, "stale": True, "rev": c["rev"]}
        c.update(doc=a["doc"], rev=c["rev"] + 1, by="ui", client=a.get("client", ""), name=a.get("name", ""),
                 sel=a.get("sel", []), touched=[], t=time.time(), seen=time.time(), note="")
        return {"ok": True, "rev": c["rev"]}


# matplotlib / FreeType 不是线程安全的：多个请求同时渲染公式会让进程原生崩溃（ft2font）。
# 所有排版/渲染一律串行。
RENDER_LOCK = threading.RLock()


def font():
    global _font
    with RENDER_LOCK:
        return _font_load()


def _font_load():
    global _font
    if _font is None:
        log("书写", "加载手写字体（首次约需几秒）")
        _font = plotter.StrokeFont(plotter.DEFAULT_FONT)
    return _font


def gen_text(p):
    from types import SimpleNamespace as NS
    a = NS(size=float(p.get("size", 8)), cjk_width=float(p.get("cjk_width", 0.68)), letter_gap=0.06,
           line_height=float(p.get("line_height", 10)), width=float(p.get("width", 160)),
           height=float(p.get("height", 195)), margin_left=float(p.get("margin_left", 0)),
           margin_top=float(p.get("margin_top", 2)), indent=float(p.get("indent", 0)),
           jitter=float(p.get("jitter", 0.6)), seed=None,
           feed=int(p.get("write_feed", 3000)), travel=int(p.get("travel", 5000)),
           pen_down=CFG["pen_down"], pen_up=CFG["pen_up"], z_feed=int(CFG["z_feed"]),
           flip_y=bool(p.get("flip_y")))
    a.math_scale = float(p.get("math_scale", 0.72))
    a.char_space = float(p.get("char_space", 0))
    a.deform = p.get("deform")
    a.keep_blank = bool(p.get("keep_blank"))
    a.align = "left"
    tid = p.get("template")
    if tid:   # 笔记写入格式：按模板横线逐行书写，原点 = 第一条横线左端
        t = templates_lib.load(tid)
        if not t.get("rows"):
            raise RuntimeError("这个模板没有设置笔记格式（横线参数），请到模板管理里设置")
        pad = float(p.get("line_pad", 1.0))
        a.rows = t["rows"]
        a.baseline_gap = float(p.get("baseline_gap", 1.2))
        # 默认定位点 = 第一条横线最左端；可自定义：坐标相对自定义原点（字仍落在横线上）
        ox, oy = p.get("origin") or t["origin"]
        a.margin_left = pad + (t["origin"][0] - float(ox))
        a.margin_top = t["origin"][1] - float(oy)
        a.width = t["line_length"] - 2 * pad
    pages = rich.layout_rich(p.get("text", ""), font(), a)
    out = DATA / "out"; out.mkdir(exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    PAGES.clear()
    for i, st in enumerate(pages, 1):
        g = out / f"console_{stamp}_p{i}.gcode"
        g.write_text(plotter.to_gcode(st, a), encoding="utf-8")
        PAGES.append((g, st))
    log("书写", f"生成 {len(pages)} 页，{sum(len(s) for _, s in PAGES)} 笔，文字前 30 字：{p.get('text','')[:30]!r}，"
               f"字号 {a.size} 行距 {a.line_height} 速度 F{a.feed} 落笔 Z{a.pen_down} 翻转Y {a.flip_y}")
    return [{"file": g.name, "strokes": [[[round(x, 2), round(y, 2)] for x, y in s] for s in st],
             "lines": len(g.read_text().splitlines())} for g, st in PAGES]


DOCS = DATA / "layouts"; DOCS.mkdir(exist_ok=True)   # 表格模式保存的版面文档


def gen_table(p):
    """表格模式：模板 + 元素 -> G-code（原点 = 模板定位点）。"""
    from types import SimpleNamespace as NS
    t = templates_lib.load(p["template"]) if p.get("template") else {"origin": [0, 0], "paper": [210, 297]}
    ox, oy = p.get("origin") or t["origin"]          # 表格模式可自定义定位点
    els = sorted(p.get("elements", []), key=lambda e: (round(float(e["y"]) / 4), float(e["x"])))
    paper_strokes = []
    for el in els:
        st, meta = elements.render_local(el, font())
        if meta.get("error"):
            log("书写", f"元素 {el.get('type')} 跳过：{meta['error']}")
        paper_strokes += elements.to_paper(el, st)
    machine = [[(x - ox, y - oy) for x, y in s] for s in paper_strokes if s]
    a = NS(feed=int(p.get("write_feed", 5000)), travel=int(p.get("travel", 8000)), pen_down=CFG["pen_down"],
           pen_up=CFG["pen_up"], z_feed=int(CFG["z_feed"]), flip_y=bool(p.get("flip_y")))
    out = DATA / "out"; out.mkdir(exist_ok=True)
    g = out / f"table_{datetime.datetime.now():%Y%m%d_%H%M%S}.gcode"
    g.write_text(plotter.to_gcode(machine, a), encoding="utf-8")
    PAGES.clear(); PAGES.append((g, machine))
    log("书写", f"表格模式生成 {g.name}：{len(els)} 个元素，{len(machine)} 笔，模板 {p.get('template') or '无'}，定位点 ({ox:.1f}, {oy:.1f})")
    return [{"file": g.name, "strokes": [[[round(x, 2), round(y, 2)] for x, y in s] for s in paper_strokes],
             "lines": len(g.read_text().splitlines())}]


JOB_FILE = DATA / "logs" / "job_state.json"      # 断点：书写进度实时落盘，服务重启也能续写
RESUME_BACK = 30                                 # 已确认行再往回退的行数（GRBL 规划缓冲里可能还没执行）


def job_save(status):
    try:
        JOB_FILE.write_text(json.dumps({"file": JOB.get("file"), "i": JOB.get("i", 0), "n": JOB.get("n", 0),
                                        "status": status, "time": time.time()}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def job_load():
    try:
        d = json.loads(JOB_FILE.read_text(encoding="utf-8"))
        return d if (DATA / "out" / d["file"]).is_file() else None
    except Exception:
        return None


def resume_info():
    d = job_load()
    if not d or d.get("status") in ("done", None) or JOB["running"] or not d.get("n"):
        return None
    return {"file": d["file"], "i": d["i"], "n": d["n"], "pct": round(100 * d["i"] / d["n"], 1), "status": d["status"]}


def estimate(lines):
    """逐行估算书写耗时（秒，累计）：路程 / 速度 + 每段固定开销（加减速）。实际值会在书写中用真实用时校准。"""
    x = y = z = 0.0; f = 3000.0; cum = []; t = 0.0
    vmax = 8000.0
    for l in lines:
        u = l.upper()
        mx = re.search(r"X(-?[\d.]+)", u); my = re.search(r"Y(-?[\d.]+)", u)
        mz = re.search(r"Z(-?[\d.]+)", u); mf = re.search(r"F([\d.]+)", u)
        if mf:
            f = float(mf.group(1))
        nx = float(mx.group(1)) if mx else x; ny = float(my.group(1)) if my else y; nz = float(mz.group(1)) if mz else z
        d = math.hypot(nx - x, ny - y, nz - z)
        if d:
            v = vmax if u.startswith("G0") else min(f, vmax)
            t += d / (v / 60) + 0.025
        x, y, z = nx, ny, nz
        cum.append(t)
    return cum


def halt(go_home, why):
    """停止书写：进给保持 → 等减速停稳（不丢坐标）→ 软复位清空缓冲 → 抬笔（→ 回原点）。断点保留，可续写。"""
    JOB["stop"] = True
    if not M.ser:
        raise RuntimeError("未连接")
    M.realtime(b"!", f"{why}：进给保持 !")
    t = time.time()
    while time.time() - t < 6:                       # 停稳后再复位，GRBL 才能保留坐标
        st = M.raw_status
        if st.startswith("<Hold:0") or st.startswith("<Idle") or st.startswith("<Alarm"):
            break
        time.sleep(0.1)
    M.realtime(b"\x18", f"{why}：软复位，清空指令缓冲")
    time.sleep(1.5)
    t = time.time()
    while JOB["running"] and time.time() - t < 5:
        time.sleep(0.1)
    cmds = ["$X", "G90", f"G1 Z{CFG['pen_up']:.3f} F{CFG['z_feed']}"]
    if go_home:
        cmds.append("G0 X0 Y0")
    try:
        M.send(cmds, timeout=60)
    except Exception as e:
        log("错误", f"{why}后抬笔/回原点失败: {e}")
    JOB.update(running=False, paused=False, stop=False, i=0, n=0, file="", msg="")
    auto_release(why)
    r = resume_info()
    log("书写", f"{why}完成：已抬笔{'并回到原点' if go_home else ''}" + (f"；断点已保存（{r['pct']}%），可“断点续写”" if r else ""))


def run_job(path, start=0):
    lines = [l.split(";")[0].strip() for l in path.read_text(encoding="utf-8").splitlines()]
    lines = [l for l in lines if l]
    cum = estimate(lines)
    if CFG.get("auto_release", True):
        try:
            M.send(hold_cmds(), timeout=30)        # 书写全程电机常保持（否则笔会被弹簧顶起）
            log("电机", "书写开始：锁定电机")
        except Exception as e:
            log("错误", f"书写开始时锁定电机失败，取消书写: {e}"); return
    JOB.update(running=True, paused=False, stop=False, i=start, n=len(lines), file=path.name, msg="书写中",
               t0=time.time(), paused_total=0.0, pause_t=None, cum=cum, start=start)
    job_save("running")
    if start:
        log("书写", f"断点续写 {path.name}：从第 {start + 1}/{len(lines)} 行（笔画开头）继续")
        send_lines = ["G21", "G90", f"G1 Z{CFG['pen_up']:.3f} F{CFG['z_feed']}"] + lines[start:]
    else:
        log("书写", f"开始 {path.name}（{len(lines)} 行，预计 {cum[-1] / 60:.1f} 分钟）")
        send_lines = lines
    offset = start - (3 if start else 0)             # send_lines 下标 -> 原文件行号
    # 字符计数流式发送：让 GRBL 的 128 字节接收缓冲区始终装着后续指令，
    # 规划器能前瞻，线段之间不停顿、笔画之间不空等。
    RX = 120
    try:
        with M.cmd_lock:
            while not M.replies.empty():
                M.replies.get_nowait()
            inflight = []           # 已发出未确认的 (行号, 长度, 内容)
            sent = 0
            bad = False
            last_save = time.time()
            while (sent < len(send_lines) or inflight) and not JOB["stop"] and not bad:
                while sent < len(send_lines) and sum(n for _, n, _ in inflight) + len(send_lines[sent]) + 1 <= RX:
                    l = send_lines[sent]
                    M.ser.write((l + "\n").encode())
                    sent += 1
                    inflight.append((sent, len(l) + 1, l))
                try:
                    r = M.replies.get(timeout=1)
                except queue.Empty:
                    if not M.ser:
                        break
                    continue
                if r.startswith("ALARM"):
                    log("书写", f"机器报警 {r}"); bad = True; break
                k, _, l = inflight.pop(0)
                if r.startswith("error"):
                    log("书写", f"第 {k + offset} 行 {l} -> {r}")
                JOB["i"] = max(start, k + offset)
                if time.time() - last_save > 0.5:
                    job_save("running"); last_save = time.time()
        done = JOB["i"] >= JOB["n"] and not JOB["stop"] and not bad
        JOB["msg"] = "完成" if done else ("已停止" if JOB["stop"] else "中断")
        job_save("done" if done else "interrupted")
    except Exception as e:
        JOB["msg"] = f"出错: {e}"
        job_save("interrupted")
    log("书写", f"{JOB['msg']} {path.name} {JOB['i']}/{JOB['n']}，用时 {(time.time()-JOB['t0'])/60:.1f} 分")
    JOB["running"] = False
    if JOB["msg"] == "完成":
        auto_release("书写完成")              # 停止/终止由 halt() 负责释放


def resume_start_line(lines, i):
    """断点行 i（已确认）往回退 RESUME_BACK 行，再退到所在笔画开头（抬笔后的 G0 空走行）。"""
    k = max(0, i - RESUME_BACK)
    while k > 0 and not lines[k].upper().startswith("G0"):
        k -= 1
    return k


def job_progress():
    j = {k: JOB.get(k) for k in ("running", "paused", "i", "n", "file", "msg")}
    if JOB.get("running") and JOB.get("cum"):
        cum, i, st = JOB["cum"], JOB["i"], JOB.get("start", 0)
        now = time.time()
        paused = JOB.get("paused_total", 0.0) + ((now - JOB["pause_t"]) if JOB.get("pause_t") else 0.0)
        elapsed = now - JOB["t0"] - paused
        est_done = cum[min(i, len(cum)) - 1] - (cum[st - 1] if st else 0.0) if i else 0.0
        factor = elapsed / est_done if est_done > 8 else 1.15        # 用实际用时校准估计
        factor = min(max(factor, 0.5), 4.0)
        j["elapsed"] = round(elapsed)
        j["eta"] = round(max(0.0, (cum[-1] - (cum[i - 1] if i else 0.0)) * factor))
    j["resume"] = resume_info()
    return j


# 电机保持 / 释放。GRBL 的 $1=255 让电机一直通电；$1=25 让电机在运动结束 25ms 后断电。
# 改 $1 之后要再走一次运动才会生效，所以都带一个 0.1mm 往返（0.01mm 小于 1 步会被忽略）。
NUDGE = ["G91", "G1 X0.1 F300", "G1 X-0.1 F300", "G90"]


def hold_cmds():
    return ["$1=255"] + NUDGE


def release_cmds():
    return ["G90", f"G1 Z{CFG['pen_up']:.3f} F{int(CFG['z_feed'])}", "$1=25"] + NUDGE


def auto_release(why):
    """空闲自动释放：书写结束 / 终止 / 抬笔后调用。"""
    if not CFG.get("auto_release", True) or not M.ser or JOB["running"]:
        return
    try:
        M.send(release_cmds(), timeout=60)
        log("电机", f"{why}：自动释放电机（抬笔并断电）")
    except Exception as e:
        log("错误", f"自动释放电机失败: {e}")


def handle_action(a):
    """把前端动作翻译成 G-code。"""
    act = a.get("action")
    label = a.get("label", act)
    f = int(a.get("feed") or CFG["feed"])
    zf = int(CFG["z_feed"])
    log("操作", label)
    if act == "jog":
        dx, dy = float(a.get("dx", 0)), float(a.get("dy", 0))
        return M.send(["G91", f"G1 X{dx:.3f} Y{dy:.3f} F{f}", "G90"])
    auto = CFG.get("auto_release", True)
    hold = ["$1=255"] if auto else []          # 要压住笔的动作先恢复常保持，否则弹簧会把笔顶回去
    if act == "zjog":
        dz = float(a["dz"])
        return M.send(hold + ["G91", f"G1 Z{dz:.3f} F{zf}", "G90"])
    if act == "zabs":
        return M.send(hold + ["G90", f"G1 Z{float(a['z']):.3f} F{zf}"])
    if act == "pen_down":
        return M.send(hold + ["G90", f"G1 Z{CFG['pen_down']:.3f} F{zf}"])
    if act == "pen_up":
        return M.send(release_cmds() if auto else ["G90", f"G1 Z{CFG['pen_up']:.3f} F{zf}"])
    if act == "home":
        return M.send(["G90", f"G1 Z{CFG['pen_up']:.3f} F{zf}", f"G0 X0 Y0 F{f}"])
    if act == "set_origin":
        return M.send(["G10 L20 P1 X0 Y0"])
    if act == "test_line":
        L = float(a.get("len", 10))
        p = M.pos() or [0, 0, 0]
        return M.send(hold + ["G90", f"G1 Z{CFG['pen_down']:.3f} F{zf}", "G4 P0.5",
                       "G91", f"G1 X{L:.3f} F{f}", "G90", f"G1 Z{CFG['pen_up']:.3f} F{zf}"]
                      + (release_cmds() if auto else []))
    if act == "release":
        # 先抬笔，再把空闲释放改回 25ms，走一个极小的往返让控制器进入空闲 -> 电机断电
        return M.send(["G90", f"G1 Z{CFG['pen_up']:.3f} F{zf}", "$1=25",
                       "G91", "G1 X0.1 F300", "G1 X-0.1 F300", "G90"])
    if act == "lock_origin":
        # 弹簧已把笔架顶到最高 -> 这里就是 Z0；当前 XY 设为原点；恢复常保持并走极小往返让电机通电
        # 开了自动释放：只设原点，电机保持断电（书写开始时再自动锁定）
        if auto:
            return M.send(["G10 L20 P1 X0 Y0 Z0"])
        return M.send(["$1=255", "G10 L20 P1 X0 Y0 Z0"] + NUDGE)
    if act == "dot":
        return M.send(hold + ["G90", f"G1 Z{CFG['pen_down']:.3f} F{zf}", "G4 P0.3", f"G1 Z{CFG['pen_up']:.3f} F{zf}"]
                      + (release_cmds() if auto else []))
    if act == "raw":
        cmds = [c.strip() for c in a.get("cmd", "").splitlines() if c.strip()]
        return M.send(cmds)
    if act == "unlock":
        return M.send(["$X"])
    raise RuntimeError(f"未知动作 {act}")


class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def _file(self, f, ctype):
        b = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs, unquote
        u = urlparse(self.path); path = unquote(u.path); q = parse_qs(u.query)
        pages = {"/": "device.html", "/device": "device.html", "/note": "note.html", "/table": "table.html", "/tpl": "tpl.html"}
        if path in pages:
            return self._file(HERE / pages[path], "text/html; charset=utf-8")
        if path == "/api/templates":
            return self._json({"templates": templates_lib.load_all()})
        if path.startswith("/templates/") and ".." not in path:
            f = DATA / path.lstrip("/")
            if not f.is_file():
                return self.send_error(404)
            return self._file(f, "image/jpeg" if f.suffix == ".jpg" else "application/octet-stream")
        if path.startswith("/static/") and ".." not in path:
            f = HERE / path.lstrip("/")
            if not f.is_file():
                return self.send_error(404)
            ct = {".svg": "image/svg+xml", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".txt": "text/plain; charset=utf-8"}.get(f.suffix, "application/octet-stream")
            return self._file(f, ct)
        if path == "/api/docs":
            return self._json({"docs": sorted([f.stem for f in DOCS.glob("*.json")], key=lambda n: -(DOCS / f"{n}.json").stat().st_mtime)})
        if path == "/api/doc":
            name = Path(q.get("name", [""])[0]).name
            f = DOCS / f"{name}.json"
            if not f.is_file():
                return self._json({"ok": False, "error": "没有这个文档"}, 404)
            return self._json({"ok": True, "doc": json.loads(f.read_text(encoding="utf-8"))})
        if path == "/api/live":
            try:
                return self._json({"ok": True, **live_view(q.get("mode", [None])[0])})
            except Exception as e:
                return self._json({"ok": False, "error": str(e)})
        if path == "/api/state":
            lm = q.get("live", [None])[0]           # 页面轮询时报告“我开着且在前台”
            if lm in LIVES:
                LIVES[lm]["seen"] = time.time()
            with log_lock:
                logs = recent_logs[-120:]
            self._json({"connected": bool(M.ser), "port": M.port, "ports": M.ports(),
                        "status": M.status, "raw": M.raw_status, "pos": M.pos(),
                        "cfg": CFG, "logs": logs,
                        "job": job_progress(), "live": {k: {"rev": c["rev"], "by": c["by"]} for k, c in LIVES.items()}})
        else:
            self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        if self.path.startswith("/api/lineart"):
            try:
                from urllib.parse import urlparse, parse_qs
                import numpy as np, cv2, lineart
                q = {k: float(v[0]) for k, v in parse_qs(urlparse(self.path).query).items()}
                img = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    raise RuntimeError("无法读取图片（HEIC 请先导出为 JPG/PNG）")
                polys, (w, h) = lineart.extract(img, detail=q.get("detail", 0.85), dark=q.get("dark", 0.7),
                                                edges=q.get("edges", 0.6))
                svg = DATA / "out" / f"lineart_{datetime.datetime.now():%Y%m%d_%H%M%S}.svg"
                svg.write_text(lineart.to_svg(polys, (w, h)), encoding="utf-8")
                log("简笔画", f"提取 {w}x{h} -> {len(polys)} 笔（细节 {q.get('detail', 0.85)}），已存 {svg.name}")
                return self._json({"ok": True, "w": w, "h": h, "svg": svg.name,
                                   "paths": [[[round(x, 1), round(y, 1)] for x, y in p] for p in polys]})
            except Exception as e:
                log("错误", f"简笔画提取失败: {e}")
                return self._json({"ok": False, "error": str(e)}, 400)
        if self.path == "/api/tpl/upload":
            try:
                from urllib.parse import unquote
                r = templates_lib.upload(body, unquote(self.headers.get("X-Filename", "photo.jpg")))
                log("模板", f"上传照片 {r['raw']} {r['w']}x{r['h']}")
                return self._json({"ok": True, **r})
            except Exception as e:
                log("错误", f"上传失败: {e}")
                return self._json({"ok": False, "error": str(e)}, 400)
        a = json.loads(body or b"{}")
        heavy = self.path in ("/api/el_render", "/api/gen_table", "/api/gen", "/api/doc_compile", "/api/doc_write") \
            or self.path.startswith("/api/lineart")
        if heavy:
            with RENDER_LOCK:
                return self._post(a)
        return self._post(a)

    def _post(self, a):
        try:
            if self.path == "/api/live/push":
                return self._json(live_push(a))
            if self.path == "/api/live/edit":
                return self._json({"ok": True, **live_apply(a)})
            if self.path == "/api/live/sel":        # 页面选择变化（不改 rev）
                c = LIVES[a.get("mode", "table")]; c["sel"] = a.get("sel", []); c["seen"] = time.time()
                return self._json({"ok": True})
            if self.path == "/api/el_render":
                st, meta = elements.render_local(a["el"], font())
                return self._json({"ok": True, "strokes": [[[round(x, 2), round(y, 2)] for x, y in t] for t in st], **meta})
            if self.path == "/api/gen_table":
                return self._json({"ok": True, "pages": gen_table(a)})
            if self.path in ("/api/doc_compile", "/api/doc_write"):
                # 统一文件格式 .penplot.json -> 笔画 / G-code（AI 与命令行用；网页用 /api/gen 与 /api/gen_table）
                d = penplot.normalize(a["doc"])
                errs, warns = penplot.validate(d, font())
                if errs:
                    raise RuntimeError("；".join(errs))
                res = penplot.compile_doc(d, font())
                out = DATA / "out"; out.mkdir(exist_ok=True)
                stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                PAGES.clear(); pages = []
                for i, pg in enumerate(res["pages"], 1):
                    g = out / f"doc_{stamp}_p{i}.gcode"
                    text, machine = penplot.gcode_of(pg, res["origin"], d, CFG)
                    g.write_text(text, encoding="utf-8"); PAGES.append((g, machine))
                    pages.append({"file": g.name, "lines": len(text.splitlines()), "strokes": len(pg),
                                  "minutes": round(penplot.estimate_seconds(text) / 60, 1)})
                log("书写", f"排版文件编译（{d['mode']}）：{len(pages)} 页，模板 {d['template'] or '无'}，定位点 {res['origin']}")
                if self.path == "/api/doc_compile":
                    return self._json({"ok": True, "pages": pages, "warnings": warns, "origin": res["origin"], "paper": res["paper"]})
                if JOB["running"]:
                    raise RuntimeError("已有书写任务在进行")
                if not M.ser:
                    raise RuntimeError("未连接写字机")
                idx = int(a.get("page", 0))
                threading.Thread(target=run_job, args=(PAGES[idx][0],), daemon=True).start()
                return self._json({"ok": True, **pages[idx], "warnings": warns})
            if self.path == "/api/doc_save":
                name = Path(a["name"]).name.strip()
                if not name:
                    raise RuntimeError("文档名不能为空")
                (DOCS / f"{name}.json").write_text(json.dumps(a["doc"], ensure_ascii=False), encoding="utf-8")
                return self._json({"ok": True})
            if self.path == "/api/tpl/card_size":
                W, H = templates_lib.paper_size_from_card(a["corners"], a["card"])
                log("模板", f"社保卡标定纸张尺寸 {W} x {H} mm")
                return self._json({"ok": True, "W": W, "H": H})
            if self.path == "/api/tpl/rectify":
                img = templates_lib.rectify(a["raw"], a["corners"], float(a["W"]), float(a["H"]), a["id"])
                log("模板", f"校正 {a['id']} {a['W']}x{a['H']}mm")
                return self._json({"ok": True, "image": img})
            if self.path == "/api/tpl/detect":
                return self._json({"ok": True, **templates_lib.detect_lines(a["image"], float(a["W"]), float(a["H"]))})
            if self.path == "/api/tpl/save":
                t = templates_lib.save(a["t"])
                log("模板", f"保存模板 {t['id']} {t['name']}")
                return self._json({"ok": True, "t": t})
            if self.path == "/api/connect":
                M.connect(a.get("port")); auto_release("连接"); return self._json({"ok": True})
            if self.path == "/api/disconnect":
                M.disconnect(); return self._json({"ok": True})
            if self.path == "/api/cfg":
                for k in ("pen_down", "pen_up", "feed", "z_feed"):
                    if k in a:
                        CFG[k] = float(a[k]) if k.startswith("pen") else int(a[k])
                if "auto_release" in a:
                    CFG["auto_release"] = bool(a["auto_release"])
                    if CFG["auto_release"]:
                        auto_release("开启自动释放")
                    elif M.ser and not JOB["running"]:
                        M.send(hold_cmds()); log("电机", "关闭自动释放：锁定电机")
                save_cfg(CFG)
                log("设置", json.dumps({k: CFG[k] for k in a if k in CFG}, ensure_ascii=False))
                return self._json({"ok": True, "cfg": CFG})
            if self.path == "/api/gen":
                return self._json({"ok": True, "pages": gen_text(a)})
            if self.path == "/api/write":
                if JOB["running"]:
                    raise RuntimeError("已有书写任务在进行")
                if not M.ser:
                    raise RuntimeError("未连接")
                idx = int(a.get("page", 0))
                if idx >= len(PAGES):
                    raise RuntimeError("请先生成预览")
                threading.Thread(target=run_job, args=(PAGES[idx][0],), daemon=True).start()
                return self._json({"ok": True})
            if self.path == "/api/pause":
                M.realtime(b"!", "书写暂停 !"); JOB["paused"] = True
                if not JOB.get("pause_t"):
                    JOB["pause_t"] = time.time()
                return self._json({"ok": True})
            if self.path == "/api/resume":
                M.realtime(b"~", "书写继续 ~"); JOB["paused"] = False
                if JOB.get("pause_t"):
                    JOB["paused_total"] = JOB.get("paused_total", 0.0) + time.time() - JOB["pause_t"]; JOB["pause_t"] = None
                return self._json({"ok": True})
            if self.path == "/api/resume_job":
                if JOB["running"]:
                    raise RuntimeError("已有书写任务在进行")
                if not M.ser:
                    raise RuntimeError("未连接")
                r = resume_info()
                if not r:
                    raise RuntimeError("没有可续写的断点")
                path = DATA / "out" / r["file"]
                lines = [l.split(";")[0].strip() for l in path.read_text(encoding="utf-8").splitlines()]
                lines = [l for l in lines if l]
                k = resume_start_line(lines, int(a.get("line") or r["i"]))
                threading.Thread(target=run_job, args=(path, k), daemon=True).start()
                return self._json({"ok": True, "from": k + 1, "n": len(lines)})
            if self.path == "/api/discard_resume":
                job_save("done"); log("书写", "已放弃断点"); return self._json({"ok": True})
            if self.path == "/api/stop":
                halt(go_home=False, why="急停")
                return self._json({"ok": True})
            if self.path == "/api/abort":
                halt(go_home=True, why="终止书写")
                return self._json({"ok": True})
            if self.path == "/api/action":
                if JOB["running"]:
                    raise RuntimeError("正在书写，手动操作已锁定（可先暂停或急停）")
                return self._json({"ok": True, "result": handle_action(a)})
        except Exception as e:
            log("错误", str(e))
            return self._json({"ok": False, "error": str(e)}, 400)
        self.send_error(404)


def startup():
    try:
        M.connect()
    except Exception as e:
        log("提示", f"启动时未连接: {e}")
    d = job_load()
    if d and d.get("status") == "running":           # 上次书写被意外打断（服务退出/重启）
        job_save_status = dict(d); JOB.update(file=d["file"], i=d["i"], n=d["n"])
        job_save("interrupted"); JOB.update(file="", i=0, n=0)
        log("书写", f"检测到上次书写被打断：{d['file']} {d['i']}/{d['n']}，已保存断点，可“断点续写”")
        if M.ser:
            try:
                time.sleep(0.5)
                M.send(["G90", f"G1 Z{CFG['pen_up']:.3f} F{CFG['z_feed']}"], timeout=120)   # 等缓冲写完后抬笔
                log("书写", "已抬笔")
            except Exception as e:
                log("错误", f"抬笔失败: {e}")
    auto_release("启动")


if __name__ == "__main__":
    startup()
    log("启动", f"控制台 http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
