"""纸张模板：照片校正、社保卡标定、横线识别、笔记格式参数 -> 行位置。

模板 JSON（templates/<id>.json）：
{
  "id", "name", "paper": [W, H] (mm), "image": "<id>.jpg"（已校正，铺满整张纸）,
  "origin": [x, y]   定位点（纸面 mm）。约定 = 第一条书写横线的最左端；
  "note": {          笔记写入格式参数（没有横线的纸可省略）
     "left", "right", "top", "bottom", "pitch", "count",  (mm / 行)
     "rows": [...]   可选：每条横线相对第一条的 y，给了就以它为准（处理不等距的末行等）
  }
}
"""
import json, math, re, subprocess, uuid
from pathlib import Path

import numpy as np
import cv2

HERE = Path(__file__).resolve().parent
TDIR = HERE / "templates"; TDIR.mkdir(exist_ok=True)
RAW = TDIR / "raw"; RAW.mkdir(exist_ok=True)
CARD = (85.6, 54.0)          # 社保卡 / 银行卡 ID-1 标准尺寸
PXMM = 5.0                   # 模板图分辨率：像素 / mm


def note_rows(t):
    n = t.get("note")
    if not n:
        return None
    if n.get("rows"):
        return [float(v) for v in n["rows"]]
    pitch = float(n["pitch"])
    count = n.get("count")
    if not count:
        usable = t["paper"][1] - float(n["top"]) - float(n.get("bottom", 0))
        count = int(usable // pitch) + 1
    return [round(k * pitch, 3) for k in range(int(count))]


def normalize(t):
    """补全派生字段：origin、line_length、rows。"""
    n = t.get("note")
    if n:
        t["origin"] = [float(n["left"]), float(n["top"])]
        t["line_length"] = round(t["paper"][0] - float(n["left"]) - float(n["right"]), 2)
        t["rows"] = note_rows(t)
    t.setdefault("origin", [0.0, 0.0])
    return t


def load(tid):
    return normalize(json.loads((TDIR / f"{tid}.json").read_text(encoding="utf-8")))


def load_all():
    out = []
    for f in sorted(TDIR.glob("*.json")):
        try:
            out.append(normalize(json.loads(f.read_text(encoding="utf-8"))))
        except Exception:
            pass
    return out


def save(t):
    t = dict(t)
    for k in ("rows", "line_length"):
        t.pop(k, None)
    if not re.fullmatch(r"[\w\-]+", t["id"]):
        raise ValueError("模板 id 只能含字母数字下划线")
    (TDIR / f"{t['id']}.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
    return normalize(t)


# ---------------------------------------------------------------- 上传
def upload(data: bytes, filename: str):
    rid = uuid.uuid4().hex[:10]
    ext = Path(filename).suffix.lower() or ".jpg"
    src = RAW / f"{rid}{ext}"
    src.write_bytes(data)
    dst = RAW / f"{rid}.jpg"
    if ext in (".heic", ".heif"):
        subprocess.run(["sips", "-s", "format", "jpeg", str(src), "--out", str(dst)], check=True,
                       capture_output=True)
    elif ext != ".jpg":
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        cv2.imwrite(str(dst), img)
    img = cv2.imread(str(dst))
    if img is None:
        raise ValueError("无法读取图片")
    h, w = img.shape[:2]
    m = max(h, w)
    if m > 3000:                              # 保存一份适中尺寸，坐标都按这份算
        img = cv2.resize(img, (int(w * 3000 / m), int(h * 3000 / m)), interpolation=cv2.INTER_AREA)
        cv2.imwrite(str(dst), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    h, w = img.shape[:2]
    return {"raw": rid, "url": f"/templates/raw/{rid}.jpg", "w": w, "h": h, "corners": auto_corners(img)}


def auto_corners(img):
    """自动找纸张四角（白纸 + 深色背景时有效），找不到返回 None。"""
    try:
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        m = ((hsv[..., 2] > 165) & (hsv[..., 1] < 70)).astype(np.uint8) * 255
        k = max(5, int(max(img.shape[:2]) / 120)) | 1
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
        cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        c = max(cs, key=cv2.contourArea)
        if cv2.contourArea(c) < 0.15 * img.shape[0] * img.shape[1]:
            return None
        for eps in np.linspace(0.005, 0.05, 40):
            a = cv2.approxPolyDP(c, eps * cv2.arcLength(c, True), True)
            if len(a) == 4:
                return _order(a).round(1).tolist()
    except Exception:
        pass
    return None


def _order(p):
    p = np.asarray(p, np.float32).reshape(4, 2)
    s = p.sum(1); d = np.diff(p, axis=1).ravel()
    return np.array([p[np.argmin(s)], p[np.argmin(d)], p[np.argmax(s)], p[np.argmax(d)]], np.float32)


# ---------------------------------------------------------------- 校正 + 标定
def paper_size_from_card(paper_q, card_q):
    """纸四角 + 卡四角（原图像素）-> 纸张实际尺寸 (W, H) mm。
    先把纸拉成边长比例的临时矩形，在其中量卡片；卡长短边各给一个方程，解 x / y 两个方向的比例尺。"""
    q = _order(paper_q)
    w0 = (np.linalg.norm(q[1] - q[0]) + np.linalg.norm(q[2] - q[3])) / 2
    h0 = (np.linalg.norm(q[3] - q[0]) + np.linalg.norm(q[2] - q[1])) / 2
    Hm = cv2.getPerspectiveTransform(q, np.float32([[0, 0], [w0, 0], [w0, h0], [0, h0]]))
    c = cv2.perspectiveTransform(np.float32(card_q).reshape(-1, 1, 2), Hm).reshape(4, 2)
    sides = [c[(i + 1) % 4] - c[i] for i in range(4)]
    lens = [np.hypot(*v) for v in sides]
    # 较长的一对边 = 85.6，较短 = 54
    pair_a = (sides[0], sides[2]); pair_b = (sides[1], sides[3])
    la, lb = (lens[0] + lens[2]) / 2, (lens[1] + lens[3]) / 2
    long_p, short_p = (pair_a, pair_b) if la >= lb else (pair_b, pair_a)
    rows, rhs = [], []
    for pair, L in ((long_p, CARD[0]), (short_p, CARD[1])):
        for v in pair:
            rows.append([v[0] ** 2, v[1] ** 2]); rhs.append(L ** 2)
    sol, *_ = np.linalg.lstsq(np.array(rows), np.array(rhs), rcond=None)
    u, v = sol                                 # u = (mm/px_x)^2, v = (mm/px_y)^2
    if u <= 0 or v <= 0:
        raise ValueError("卡片角点不合理，请重新点")
    return round(float(w0 * math.sqrt(u)), 1), round(float(h0 * math.sqrt(v)), 1)


def rectify(raw, corners, W, H, tid):
    img = cv2.imread(str(RAW / f"{raw}.jpg"))
    q = _order(corners)
    Wp, Hp = int(round(W * PXMM)), int(round(H * PXMM))
    Hm = cv2.getPerspectiveTransform(q, np.float32([[0, 0], [Wp, 0], [Wp, Hp], [0, Hp]]))
    war = cv2.warpPerspective(img, Hm, (Wp, Hp), flags=cv2.INTER_AREA)
    bg = cv2.GaussianBlur(war, (0, 0), 20)
    war = cv2.divide(war, bg, scale=245)       # 去阴影、提亮纸面
    cv2.imwrite(str(TDIR / f"{tid}.jpg"), war, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return f"{tid}.jpg"


def detect_lines(image_name, W, H):
    """识别已校正模板上的横线：返回 {top, pitch, count, left, right, rows}。"""
    img = cv2.imread(str(TDIR / image_name))
    h, w = img.shape[:2]
    px = w / W
    g = img.astype(float)
    # 横线一般是彩色（蓝/红）或深色：用“偏离纸白”的程度
    score = np.clip(255 - g.min(2), 0, None) * 0.5 + np.clip(g.max(2) - g.min(2), 0, None)
    band = score[:, int(w * 0.45):int(w * 0.9)]
    prof = band.mean(1)
    base = np.median(prof)
    pk = []
    R = max(2, int(px * 0.4))
    for y in range(R, len(prof) - R):
        if prof[y] == prof[y - R:y + R + 1].max() and prof[y] > base + 6:
            pk.append(y)
    merged = []
    for y in pk:
        if merged and y - merged[-1] < px * 2:
            if prof[y] > prof[merged[-1]]:
                merged[-1] = y
        else:
            merged.append(y)
    ys = np.array(merged) / px
    if len(ys) < 3:
        raise ValueError("没识别到足够的横线")
    # 找最长的等距序列
    d = np.diff(ys)
    pitch = float(np.median(d))
    best, cur = [], [ys[0]]
    for a, b in zip(ys[:-1], ys[1:]):
        if abs((b - a) - pitch) < 0.08 * pitch:
            cur.append(b)
        else:
            best = cur if len(cur) > len(best) else best
            cur = [b]
    best = cur if len(cur) > len(best) else best
    k = np.arange(len(best)); p = np.polyfit(k, best, 1)
    pitch, top = float(p[0]), float(p[1])
    # 左右端点：在第一、中间几条线上找连续墨迹
    lefts, rights = [], []
    for yy in best[: min(6, len(best))]:
        r = int(round(yy * px))
        strip = score[max(r - 2, 0):r + 3].max(0) > base + 25
        xs = np.where(strip)[0]
        if len(xs) < 10:
            continue
        runs = np.split(xs, np.where(np.diff(xs) > px * 1.5)[0] + 1)
        run = max(runs, key=len)
        lefts.append(run[0] / px); rights.append(run[-1] / px)
    left = float(np.median(lefts)) if lefts else 15.0
    right = float(W - np.median(rights)) if rights else 15.0
    return {"top": round(top, 2), "pitch": round(pitch, 3), "count": len(best),
            "left": round(left, 2), "right": round(right, 2),
            "bottom": round(H - (top + pitch * (len(best) - 1)), 2),
            "all_lines": [round(float(v), 2) for v in ys]}
