"""图片 -> 简笔画单线矢量（给写字机画）。

步骤：
1. 缩放到工作分辨率（长边 work 像素）；
2. 线稿掩码 = 深色描线（局部自适应阈值，抓原画的黑/深色勾线）∪ 颜色边界（Canny，可选，抓头发丝/衣褶）；
3. 清理小噪点 → 骨架化成 1 像素中心线 → 追踪成折线 → 去掉短碎线 → RDP 简化 + 平滑；
4. 笔画排序（最近邻，减少空走），输出折线（像素坐标）和 SVG。
detail 0~1：越大保留越多细节（短线阈值越小、边缘越多）。
"""
import math
import numpy as np
import cv2
from skimage.morphology import skeletonize, remove_small_objects
from skimage.filters import apply_hysteresis_threshold

from mathhand import _trace_skeleton, _rdp, _chaikin


def extract(img_bgr, detail=0.85, edges=0.6, work=2000, dark=0.7):
    h, w = img_bgr.shape[:2]
    k = work / max(h, w)
    img = cv2.resize(img_bgr, (int(w * k), int(h * k)), interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
    H, W = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.GaussianBlur(g, (3, 3), 0)

    # 描线：黑帽变换 = 闭运算 - 原图，只对“比周围暗的细线”有响应（动漫线稿的勾线）
    ks = max(5, int(work / 160)) | 1
    bh = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks)))
    T = 10 + 24 * (1 - dark)                          # dark 越大，越淡的线也收
    # 滞后阈值：强响应确定是线，再沿着它把较淡的连续部分接上（避免断成虚线）
    lines = apply_hysteresis_threshold(bh, T * 0.45, T).astype(np.uint8) * 255
    lines = cv2.morphologyEx(lines, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    mask = lines
    if edges > 0:                                    # 颜色交界（无描线处，如头发分缕、衣褶）
        col = cv2.bilateralFilter(img, 9, 40, 9)
        lab = cv2.cvtColor(col, cv2.COLOR_BGR2LAB)
        hi = int(180 - 120 * edges); lo = hi // 2
        e = np.zeros((H, W), np.uint8)
        for c in range(3):
            e |= cv2.Canny(lab[..., c], lo, hi)
        near = cv2.dilate(lines, np.ones((ks + 4, ks + 4), np.uint8))   # 描线附近的边缘丢掉，避免双线
        e[near > 0] = 0
        mask = cv2.bitwise_or(mask, e)

    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    m = remove_small_objects(mask > 0, max_size=int(25 + 60 * (1 - detail)))
    sk = skeletonize(m)

    min_len = (6 + 40 * (1 - detail)) * work / 1000                   # 短于此（像素）的碎线丢掉
    polys = []
    for l in _trace_skeleton(sk):
        L = sum(math.dist(a, b) for a, b in zip(l[:-1], l[1:]))
        if L < min_len:
            continue
        l = _rdp(l, 0.9 * work / 1000)
        l = _chaikin(l, 1)
        polys.append([(x / k, y / k) for x, y in l])  # 回到原图坐标
    polys = _join(polys, tol=2.5 / k)
    polys = _order(polys)
    return polys, (w, h)


def _join(polys, tol):
    """端点很近的折线首尾相连，减少抬落笔次数。"""
    changed = True
    while changed:
        changed = False
        ends = {}
        for i, p in enumerate(polys):
            for which, pt in ((0, p[0]), (1, p[-1])):
                key = (round(pt[0] / tol), round(pt[1] / tol))
                ends.setdefault(key, []).append((i, which))
        used = set(); out = []
        for i, p in enumerate(polys):
            if i in used:
                continue
            key = (round(p[-1][0] / tol), round(p[-1][1] / tol))
            mate = next(((j, wh) for j, wh in ends.get(key, []) if j != i and j not in used), None)
            if mate:
                j, wh = mate
                q = polys[j] if wh == 0 else polys[j][::-1]
                out.append(p + q[1:]); used.update((i, j)); changed = True
            else:
                out.append(p); used.add(i)
        polys = out
    return polys


def _order(polys):
    if not polys:
        return polys
    rest = polys[:]; out = [rest.pop(0)]
    while rest:
        ex, ey = out[-1][-1]
        bi, rev, bd = 0, False, 1e18
        for i, p in enumerate(rest):
            d0 = (p[0][0] - ex) ** 2 + (p[0][1] - ey) ** 2
            d1 = (p[-1][0] - ex) ** 2 + (p[-1][1] - ey) ** 2
            if d0 < bd: bi, rev, bd = i, False, d0
            if d1 < bd: bi, rev, bd = i, True, d1
        p = rest.pop(bi); out.append(p[::-1] if rev else p)
    return out


def to_svg(polys, size):
    w, h = size
    body = "\n".join('<polyline points="%s"/>' % " ".join(f"{x:.1f},{y:.1f}" for x, y in p) for p in polys)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">\n'
            f'<g fill="none" stroke="black" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round">\n{body}\n</g></svg>')


if __name__ == "__main__":
    import sys
    img = cv2.imread(sys.argv[1])
    for det in (0.3, 0.6):
        polys, size = extract(img, detail=det)
        n = sum(len(p) for p in polys)
        print(f"detail={det}: {len(polys)} 笔, {n} 点, 总长 {sum(sum(math.dist(a,b) for a,b in zip(p[:-1],p[1:])) for p in polys):.0f}px")
        canvas = np.full((size[1], size[0]), 255, np.uint8)
        for p in polys:
            cv2.polylines(canvas, [np.int32(p)], False, 0, 2, cv2.LINE_AA)
        cv2.imwrite(sys.argv[2].replace(".png", f"_{det}.png"), canvas)
