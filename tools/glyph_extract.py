#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抠手写字形 -> 字形库（v2：字母取自文件名，区分大小写；Windows / Linux 通用）

用法
----
新用法（推荐）：把图片按字母命名放进一个文件夹，双击 运行.bat（或直接跑本脚本）

    python glyph_extract.py <图片或文件夹> [--merge-h] [--out 输出根目录]

    a.png / b.png / c.png / F.png  →  文件名（去掉扩展名）就是那个字的身份
    a 与 A 是两套库（区分大小写）
    同一字母有多张图（a.png、a(1).png）自动合并、统一编号
    文件名看不出单字时，退回用所在文件夹名（samples/a/1.png → a）

旧用法（仍然可用）：

    python glyph_extract.py <样本图> <字母> [--merge-h]

输出
----
Windows：%USERPROFILE%\\handwriting\\<字母目录>\\
其他：   ~/.hermes/handwriting/<字母目录>\\

字母目录命名（跨平台安全）：
    A-Z 原样；小写 a-z 用 _a .. _z（Windows 文件系统不区分大小写，
    直接用 a 会和大写 A 撞成同一个目录、互相覆盖）；其他单字符用 x+4位十六进制。

每个字母目录：<字母>_01.png … + meta.json + _contact.png

算法部分与 v1 完全一致（连通域 → 合并 → 切分 → 清噪 → RGBA 导出），
--merge-h 只给 A 这种横杠会分离的字形开横向合并。
"""
import os
import sys
import json
import re
import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:                                    # scipy 有就用（输出与 v1 完全一致）
    from scipy import ndimage as ndi
    HAVE_SCIPY = True
except Exception:                       # 没有 scipy 也能跑：内置行游程 + 并查集
    ndi = None
    HAVE_SCIPY = False

IMG_EXT = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff')
DFLT_FONT = '/usr/share/fonts/truetype/lxgw/LXGWWenKaiMono-Medium.ttf'
WIN_FONTS = ['C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/msyhbd.ttc',
             'C:/Windows/Fonts/simhei.ttf', 'C:/Windows/Fonts/simsun.ttc']


# ───────────────────────── 字母身份：只看文件名 ─────────────────────────
def stem_letter(name):
    """从文件名（不含扩展名）读出单字；读不出返回 None。
    只读文件名，不做任何图像识别。"""
    s = os.path.splitext(name)[0]
    # 全角括号/全角空格 → 半角（中文输入法产物）
    s = s.replace('（', '(').replace('）', ')').replace('　', ' ')
    s = s.strip()
    if len(s) == 1:
        return s
    # 剥 Windows 副本后缀：a (1) / a(1) / a - 副本 / a的副本 / a_副本
    t = re.sub(r'\s*\(\d+\)\s*$', '', s)
    t = re.sub(r'\s*-\s*副本\s*$', '', t)
    t = re.sub(r'\s*的副本\s*$', '', t)
    t = re.sub(r'\s*_副本\s*$', '', t)
    t = t.strip()
    if len(t) == 1:
        return t
    # a(2)、E(2) 这类：括号里是副本号，括号前是正文
    m = re.match(r'^(.+?)\s*\((\d+)\)$', s)
    if m and len(m.group(1).strip()) == 1:
        return m.group(1).strip()
    return None


def letter_of(path):
    """单个文件的身份：先文件名，再父文件夹名。"""
    letter = stem_letter(os.path.basename(path))
    if letter:
        return letter
    parent = os.path.basename(os.path.dirname(os.path.abspath(path)))
    if len(parent) == 1:
        return parent
    return None


def dir_name(letter):
    """字母 -> 目录名（大小写分开、跨平台不撞名）。"""
    if 'A' <= letter <= 'Z':
        return letter
    if 'a' <= letter <= 'z':
        return '_' + letter          # 小写单独一套，Windows 上也和 A 不冲突
    return 'x%04X' % ord(letter)     # 数字/汉字等：x0037 / x4E2D


# ───────────────────────── 抠字（算法与 v1 一致）─────────────────────────
def _row_runs(mask):
    """每行的前景区间：[(y, x0, x1_exclusive), ...]，raster 顺序。"""
    runs = []
    h, w = mask.shape
    for y in range(h):
        row = mask[y]
        if not row.any():
            continue
        d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
        starts = np.flatnonzero(d == 1)
        ends = np.flatnonzero(d == -1)
        for a, b in zip(starts.tolist(), ends.tolist()):
            runs.append((y, int(a), int(b)))
    return runs


def label_components(mask, min_area):
    """8 连通域标记（scipy.ndimage.label 的等价实现，只 numpy）。
    返回 (kept, tiny)，元素为 (area, x0, y0, x1, y1)，x1/y1 开区间。"""
    runs = _row_runs(mask)
    if not runs:
        return [], []
    n = len(runs)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    by_row = {}
    for i, (y, _, _) in enumerate(runs):
        by_row.setdefault(y, []).append(i)

    for y in sorted(by_row):
        cur = by_row[y]
        nxt = by_row.get(y + 1, [])
        if not nxt:
            continue
        j0 = 0
        for i in cur:
            _, a0, a1 = runs[i]
            while j0 < len(nxt) and runs[nxt[j0]][2] < a0:
                j0 += 1
            k = j0
            while k < len(nxt):
                _, b0, b1 = runs[nxt[k]]
                if b0 > a1:
                    break
                if b0 <= a1 and a0 <= b1:     # 8 连通：±1 像素相接也算
                    union(i, nxt[k])
                k += 1

    groups, order = {}, []
    for i, (y, x0, x1) in enumerate(runs):
        r = find(i)
        g = groups.get(r)
        if g is None:
            g = {"area": 0, "x0": x0, "y0": y, "x1": x1, "y1": y + 1}
            groups[r] = g
            order.append(r)
        g["area"] += x1 - x0
        g["x0"] = min(g["x0"], x0)
        g["x1"] = max(g["x1"], x1)
        g["y0"] = min(g["y0"], y)
        g["y1"] = max(g["y1"], y + 1)

    kept, tiny = [], []
    for r in order:
        g = groups[r]
        item = (int(g["area"]), int(g["x0"]), int(g["y0"]), int(g["x1"]), int(g["y1"]))
        (kept if item[0] >= min_area else tiny).append(item)
    return kept, tiny


def components_full(mask, min_area=40):
    """8 连通域 -> [(area, x0, y0, x1, y1)]（x1/y1 开区间），raster 首遇顺序。
    有 scipy 走 scipy（与 v1 逐字节一致），没有就走内置实现。"""
    if HAVE_SCIPY:
        lab, n = ndi.label(mask, np.ones((3, 3), bool))
        sizes = ndi.sum(mask, lab, range(1, n + 1))
        objs = ndi.find_objects(lab)
        out = []
        for i, sl in enumerate(objs, 1):
            if sl is None or sizes[i - 1] < min_area:
                continue
            out.append((int(sizes[i - 1]), int(sl[1].start), int(sl[0].start),
                        int(sl[1].stop), int(sl[0].stop)))
        return out
    kept, _tiny = label_components(mask, min_area)
    return kept


def components(mask, min_area=300):
    """兼容旧接口：只要 bbox。"""
    return [[x0, y0, x1, y1] for (_a, x0, y0, x1, y1) in components_full(mask, min_area)]


def extract_one(src, merge_h=False):
    """处理一张图，返回 items: [{alpha(ndarray), w, h, ink, bbox}]"""
    img = Image.open(src).convert('RGBA')
    a = np.array(img)
    al = a[:, :, 3]
    if al.max() > 10:                      # 透明底（飞书常把 PNG 存成 jpg 后缀）
        m = al > 60
    else:                                  # 白底黑字
        g = np.array(img.convert('L'))
        m = g < 130
        al = np.where(m, 255, 0).astype(np.uint8)
    H, W = m.shape
    print(f'{W}x{H}  ink={int(m.sum())}  merge_h={merge_h}')

    # 连通域分两类：主块（字形主体）与「小点」（i/j 顶上的点、纸屑）。
    # 手写细笔的 i 竖笔只有 200~300 像素，不能按 300 一刀切丢掉 → 细长且够高也算主块。
    full = components_full(m, 15)
    bs, dots = [], []
    for area, x0, y0, x1, y1 in full:
        w, h = x1 - x0, y1 - y0
        if area >= 300 or (h >= 45 and area >= 90 and h >= w * 1.2):
            bs.append([x0, y0, x1, y1])
        else:
            dots.append([x0, y0, x1, y1])
    print(f'components {len(full)}（主块 {len(bs)}，小点候选 {len(dots)}）'
          + ('' if HAVE_SCIPY else ' [内置实现，无 scipy]'))

    # 第二轮：有些「点」面积超过 300（j 的点能到 400+）会被误当主块，单独成字形。
    # 按字号高度判断：又矮又小的块一律算点候选，交给后面合并。
    med_h0 = float(np.median([b[3] - b[1] for b in bs])) if bs else 0.0
    if med_h0:
        keep = []
        for b in bs:
            bw, bh = b[2] - b[0], b[3] - b[1]
            if bh <= 0.55 * med_h0 and bw <= 0.9 * med_h0:
                dots.append(b)
            else:
                keep.append(b)
        bs = keep

    def xov(p, q):
        return max(0, min(p[2], q[2]) - max(p[0], q[0]))

    def yov(p, q):
        return max(0, min(p[3], q[3]) - max(p[1], q[1]))

    for _ in range(10):
        used, out = set(), []
        for i in range(len(bs)):
            if i in used:
                continue
            cur = bs[i][:]
            for j in range(i + 1, len(bs)):
                if j in used:
                    continue
                b = bs[j]
                v = xov(cur, b) > 0.5 * min(cur[2] - cur[0], b[2] - b[0]) and \
                    max(0, b[1] - cur[3], cur[1] - b[3]) <= 18
                h = merge_h and yov(cur, b) > 0.5 * min(cur[3] - cur[1], b[3] - b[1]) and \
                    max(0, b[0] - cur[2], cur[0] - b[2]) <= 12
                if v or h:
                    cur = [min(cur[0], b[0]), min(cur[1], b[1]),
                           max(cur[2], b[2]), max(cur[3], b[3])]
                    used.add(j)
            out.append(cur)
        if len(out) == len(bs):
            break
        bs = out
    print('after merge', len(bs))

    def cut(bb, axis):
        x0, y0, x1, y1 = bb
        sub = m[y0:y1, x0:x1]
        prof = sub.sum(0) if axis == 'x' else sub.sum(1)
        L = len(prof)
        lo, hi = int(L * 0.2), int(L * 0.8)
        if hi - lo < 8:
            return [bb]
        k = lo + int(np.argmin(prof[lo:hi]))
        if prof[k] > 2:
            return [bb]
        if axis == 'x':
            A, B = [x0, y0, x0 + k, y1], [x0 + k, y0, x1, y1]
        else:
            A, B = [x0, y0, x1, y0 + k], [x0, y0 + k, x1, y1]
        if min(A[2] - A[0], A[3] - A[1]) < 45 or min(B[2] - B[0], B[3] - B[1]) < 45:
            return [bb]
        return [A, B]

    for _ in range(6):
        out = []
        for bb in bs:
            w, h = bb[2] - bb[0], bb[3] - bb[1]
            out.extend(cut(bb, 'y') if h > 200 else (cut(bb, 'x') if w > 150 else [bb]))
        if len(out) == len(bs):
            break
        bs = out
    print('after split', len(bs))

    def is_hline(b):
        x0, y0, x1, y1 = b
        h = max(1, y1 - y0)
        w = x1 - x0
        # 只删真正的纸面残线：又长又扁。手写的点常写成一短横（w 20-35 / h 8-15），不能删。
        if w <= 60 or w < 6 * h:
            return False
        return h < 35 and m[y0:y1, x0:x1].sum(0).max() >= h * 0.8

    for _ in range(6):
        # 宽度够、或者够高（i/j 的竖笔很窄但很高）都算主体，不当碎片吸附
        nb = [b for b in bs if (b[2] - b[0]) >= 45 or (b[3] - b[1]) >= 45]
        small = [b for b in bs if (b[2] - b[0]) < 45 and (b[3] - b[1]) < 45]
        if not small:
            break
        moved = False
        for s in small:
            if is_hline(s):
                continue
            best, bi = 999, None
            for i, b in enumerate(nb):
                if yov(s, b) >= 0.45 * (s[3] - s[1]):
                    d = max(0, s[0] - b[2], b[0] - s[2])
                    if d < best:
                        best, bi = d, i
            if bi is not None and best <= 40:
                b = nb[bi]
                nb[bi] = [min(b[0], s[0]), min(b[1], s[1]),
                          max(b[2], s[2]), max(b[3], s[3])]
                moved = True
        bs = nb
        if not moved:
            break
    bs = [b for b in bs if not is_hline(b)]

    # i / j 的点：面积太小被上面筛进 dots，但它是字形的一部分。
    # 判据：在某个主块正上方（x 中心对齐）、与块顶间隙不超过 1.4 倍块高、自身不是横线。
    med_h = float(np.median([b[3] - b[1] for b in bs])) if bs else 0.0

    def dot_like(d):
        w, h = d[2] - d[0], d[3] - d[1]
        if w < 3 or h < 3 or w > 5 * h or w > 80:
            return False                       # 太长的是残线，不是点
        return h <= max(20.0, 0.6 * med_h)

    # 点必须落在这个窗口里才算「这个字形的点」：正上方、间隙不超过半个字号（跨行的笔画不能误吸）
    gap_cap = 0.9 * (med_h if med_h else 90)

    merged = 0
    # 一对一贪心配对：每个字形最多吸一个点，按间隙从小到大配，避免两个点吸到同一个字上
    pairs = []
    for di, d in enumerate(dots):
        if not dot_like(d):
            continue
        dcx = (d[0] + d[2]) / 2.0
        for bi, b in enumerate(bs):
            bw = b[2] - b[0]
            bcx = (b[0] + b[2]) / 2.0
            gap = b[1] - d[3]                      # 点底 -> 块顶
            if abs(dcx - bcx) <= max(0.8 * bw, 14) and -12 <= gap <= gap_cap:
                pairs.append((abs(gap), di, bi))
    pairs.sort()
    used_d, used_b = set(), set()
    for _gap, di, bi in pairs:
        if di in used_d or bi in used_b:
            continue
        d, b = dots[di], bs[bi]
        bs[bi] = [min(b[0], d[0]), min(b[1], d[1]),
                  max(b[2], d[2]), max(b[3], d[3])]
        used_d.add(di)
        used_b.add(bi)
        merged += 1
    print('final blocks', len(bs), '| dots merged', merged)

    bs.sort(key=lambda b: (round((b[1] + b[3]) / 2 / 150), b[0]))
    items = []
    for bb in bs:
        x0, y0, x1, y1 = bb
        X0, Y0 = max(0, x0 - 3), max(0, y0 - 3)
        X1, Y1 = min(W, x1 + 3), min(H, y1 + 3)
        alpha = al[Y0:Y1, X0:X1].copy()
        alpha[alpha < 25] = 0
        items.append(dict(alpha=alpha, w=int(alpha.shape[1]), h=int(alpha.shape[0]),
                          ink=int((alpha > 60).sum()), src_bbox=[X0, Y0, X1, Y1]))
    return items


# ───────────────────────── 落盘：字形 + meta + 预览 ─────────────────────────
def pick_font(size=15):
    for p in [DFLT_FONT] + WIN_FONTS:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()


def save_glyphs(letter, items, out_root, sources):
    out = os.path.join(out_root, dir_name(letter))
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):
        if f.endswith('.png') or f.endswith('.json'):
            try:
                os.remove(os.path.join(out, f))
            except OSError:
                pass

    meta_items = []
    for i, it in enumerate(items, 1):
        name = f'{letter}_{i:02d}.png'
        alpha = it['alpha']
        Image.fromarray(np.dstack([np.zeros((*alpha.shape, 3), np.uint8), alpha]),
                        'RGBA').save(os.path.join(out, name))
        meta_items.append(dict(file=name, w=it['w'], h=it['h'], ink=it['ink'],
                               src_bbox=it['src_bbox']))

    ws = [i['w'] for i in meta_items] or [0]
    hs = [i['h'] for i in meta_items] or [0]
    json.dump(dict(letter=letter, dir=dir_name(letter), count=len(meta_items),
                   case='upper' if letter.isupper() else ('lower' if letter.islower() else 'other'),
                   sources=[os.path.abspath(s) for s in sources],
                   mode='RGBA：纯黑笔画 + 透明底，每文件一个独立字形',
                   w_range=[min(ws), max(ws)], h_range=[min(hs), max(hs)],
                   items=meta_items),
              open(os.path.join(out, 'meta.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)

    if meta_items:
        F = pick_font(15)
        cw, ch, cols = 150, 160, 9
        rows = (len(meta_items) + cols - 1) // cols
        sheet = Image.new('RGB', (cw * cols, ch * rows), (255, 255, 255))
        d = ImageDraw.Draw(sheet)
        for idx, it in enumerate(meta_items):
            im = Image.open(os.path.join(out, it['file']))
            sc = min(105 / max(1, im.width), 105 / max(1, im.height))
            im2 = im.resize((max(1, int(im.width * sc)), max(1, int(im.height * sc))),
                            Image.LANCZOS)
            cv = Image.new('RGB', (120, 115), (255, 255, 255))
            cv.paste(im2, ((120 - im2.width) // 2, (115 - im2.height) // 2), im2)
            x, y = (idx % cols) * cw, (idx // cols) * ch
            sheet.paste(cv, (x + 14, y + 28))
            d.text((x + 8, y + 5), str(idx + 1), font=F, fill=(180, 0, 0))
            d.rectangle([x + 1, y + 1, x + cw - 2, y + ch - 2], outline=(235, 235, 235))
        sheet.save(os.path.join(out, '_contact.png'))

    print(f'[{letter}] -> {out}  共 {len(meta_items)} 个字形')
    return out


# ───────────────────────── 输入收集 ─────────────────────────
def natural_key(p):
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r'(\d+)', os.path.basename(p))]


SKIP_DIR_NAMES = {'__pycache__', 'handwriting'}


def gather_images(root, depth=0):
    """目录里的图片：先本层，再下钻一层子目录（只下钻一层，避免把桌面/盘根扫爆）。
    跳过 _ 开头的目录/文件（那是本脚本自己的输出：_a、_contact.png）。"""
    out = []
    try:
        entries = sorted(os.listdir(root), key=natural_key)
    except OSError:
        return out
    for name in entries:
        full = os.path.join(root, name)
        if os.path.isdir(full):
            if os.path.exists(os.path.join(full, 'meta.json')):
                continue          # 字形库目录（输出），不再当输入扫
            if depth < 1 and not name.startswith('_') and name.lower() not in SKIP_DIR_NAMES:
                out.extend(gather_images(full, depth + 1))
        elif name.lower().endswith(IMG_EXT) and not name.startswith('_'):
            out.append(full)
    return out


def collect(paths):
    """返回 [(letter, [files])]，保持字母首次出现的顺序。"""
    groups, order = {}, []
    for p in paths:
        p = os.path.abspath(p)
        if os.path.isdir(p):
            files = gather_images(p)
            for f in files:
                lg = letter_of(f)
                if not lg:
                    print(f'[跳过] 文件名看不出是哪个字：{os.path.basename(f)}')
                    continue
                if lg not in groups:
                    groups[lg] = []
                    order.append(lg)
                groups[lg].append(f)
        elif os.path.isfile(p):
            lg = letter_of(p)
            if not lg:
                print(f'[跳过] 文件名看不出是哪个字：{os.path.basename(p)}（改成 a.png 这种）')
                continue
            if lg not in groups:
                groups[lg] = []
                order.append(lg)
            groups[lg].append(p)
        else:
            print(f'[跳过] 路径不存在：{p}')
    return [(lg, sorted(groups[lg], key=natural_key)) for lg in order]


def default_out_root():
    if sys.platform.startswith('win'):
        return os.path.join(os.path.expanduser('~'), 'handwriting')
    return os.path.join(os.path.expanduser('~'), '.hermes', 'handwriting')


def main():
    global HAVE_SCIPY
    argv = sys.argv[1:]
    if not argv or any(a in ('-h', '--help') for a in argv):
        print(__doc__)
        return 0
    if '--no-scipy' in argv:      # 内部用：强制走内置连通域，验证两条路径输出一致
        HAVE_SCIPY = False

    merge_h = '--merge-h' in argv
    out_root = os.environ.get('GLYPH_OUT') or default_out_root()
    pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--out' and i + 1 < len(argv):
            out_root = argv[i + 1]
            i += 2
            continue
        if a.startswith('--'):
            i += 1
            continue
        pos.append(a)
        i += 1

    if not pos:
        print('没有输入。把图片或文件夹路径传进来，或双击 运行.bat。')
        return 2

    # 旧用法：<图> <字母>
    if len(pos) == 2 and os.path.isfile(pos[0]) and len(pos[1]) == 1 and not os.path.exists(pos[1]):
        letter, src = pos[1], pos[0]
        print(f'== {os.path.basename(src)} -> {letter}（旧用法：手动指定字母）')
        items = extract_one(src, merge_h)
        save_glyphs(letter, items, out_root, [src])
        return 0

    tasks = collect(pos)
    if not tasks:
        print('没有可处理的图片。')
        return 1
    print(f'共 {sum(len(v) for _, v in tasks)} 张图，{len(tasks)} 个字母：'
          + '、'.join(f'{lg}×{len(v)}' for lg, v in tasks))
    for lg, files in tasks:
        items = []
        for f in files:
            print(f'== {os.path.basename(f)} -> {lg}')
            items.extend(extract_one(f, merge_h))
        save_glyphs(lg, items, out_root, files)
    print(f'\n全部完成，输出目录：{os.path.abspath(out_root)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
