# AGENTS.md：给 AI 的操作手册

这是一个**手写写字机**工具链：把文字、Markdown、LaTeX 公式、图形和描线稿，用用户自己的**单线手写字体**排到纸上，再交给 GRBL 写字机写出来。
你作为 AI 的主要工作是：**按用户需求生成排版文件 `.penplot.json` → 出预览图让用户确认 → 用户在网页里导入、核对、对点后书写**。

人类界面在 `http://127.0.0.1:8765`（`console.py`）；你能用的是命令行 `penplot.py` 和 HTTP 接口。

---

## 0. 安全规则（必须遵守）

1. **绝不在写字机正在书写时重启服务**。重启只用 `./restart.sh`（有任务在跑会拒绝）；不要 `pkill`、不要 `--force`。先查 `GET /api/state` 的 `job.running`。只改 html/js/css 不需要重启，刷新页面即可。
2. **不要擅自开始书写**。`penplot.py send` / `POST /api/doc_write` / `/api/write` 会让机器真的动起来。只有用户明确说"写吧"，并且确认了"纸已放好、笔尖已对准定位点并锁定设原点"才能调用。
3. 不要改固件参数（`$` 开头的 GRBL 设置）、不要发 `/api/action raw`，除非用户要求。
4. 不要把用户的手写字体（`fonts/`）、模板照片、日志上传到任何外部服务。

---

## 1. 环境

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# 手写字体：fonts/font.json（或环境变量 PLOTTER_FONT=/path/font.json）。没有字体什么都生成不了，先问用户要。
.venv/bin/python console.py        # 启动网页控制台（若已在运行，不要重复启动）
```

所有命令都用 `.venv/bin/python`。坐标单位一律 **mm**，**y 轴向下**，原点在纸的左上角（"纸面坐标"）。

---

## 2. 推荐工作流

```bash
# 1) 看有哪些纸张模板、哪些字缺字
.venv/bin/python penplot.py templates
.venv/bin/python penplot.py chars "要写的中文内容"

# 2) 写出 xxx.penplot.json（手写 JSON，或用 Python 程序化生成，参考 examples/build_cavity.py）

# 3) 校验 + 统计 + 预览（不需要启动控制台）
.venv/bin/python penplot.py validate xxx.penplot.json
.venv/bin/python penplot.py info     xxx.penplot.json        # 页数、笔画数、预计书写分钟
.venv/bin/python penplot.py preview  xxx.penplot.json -o out/xxx.png --res 10   # 成品预览图（真实墨迹效果）

# 4) 看预览图（你能读图就自己检查：越界？重叠？公式对不对？），迭代修改
# 5) 交给用户：放进 layouts/ 就会出现在表格模式“打开…”里；或让用户用“📂 导入文件”选择它
cp xxx.penplot.json layouts/xxx.json
```

用户确认后才能书写（见安全规则 2）：

```bash
.venv/bin/python penplot.py send xxx.penplot.json --page 1   # 会再次提示确认
```

### 2.1 实时热编辑（用户正开着笔记 / 表格页面时优先用）

用户在浏览器打开了笔记模式 `/note` 或表格模式 `/table` 时，你可以**直接改他眼前的内容**。`live` 命令默认作用于最近在前台的页面，`--mode note|table` 可指定。

#### 笔记模式

`live get` 会打印全文、排版参数和**用户当前选中的文字及其位置**。改完后页面会选中被改的文字、自动刷新预览，并显示"撤销 AI 修改"按钮。

```bash
.venv/bin/python penplot.py live get --mode note
.venv/bin/python penplot.py live patch - --note "改写第二段" <<'JSON'
[{"op": "replace", "find": "迭代法收敛", "text": "迭代法一定收敛吗？"},
 {"op": "append", "text": "补充：$\\rho(B)<1$ 时收敛"},
 {"op": "set", "style": {"size": 8, "char_space": 0.5}}]
JSON
```

| op | 字段 | 说明 |
|---|---|---|
| `set_text` | `text` | 替换全文 |
| `replace` | `find, text, count` | 查找替换；`count` 默认 1，0 = 全部 |
| `replace_range` | `start, end, text` | 按字符位置替换，常配合 `live get` 给出的选中范围，改"用户选中的这段" |
| `insert` | `at, text` | 在第 `at` 个字符处插入 |
| `append` | `text, sep` | 追加到末尾；默认另起一行 |
| `set` | `style / note / template / origin / write` | 改排版参数，例如 `{"style": {"size": 8}}`、`{"note": {"indent": 2}}` |

#### 表格模式

用户在浏览器打开了 `http://127.0.0.1:8765/table` 时，你可以**直接改他眼前的画布**：改动 1 秒内出现在页面上，被改的元素会被选中高亮，页面显示"🤖 AI 更新了画布"，用户可以 ⌘Z 撤销。适合"把我选中的这段字调大""在右上角加个批注""把表格往下挪 10mm"这类对话式修改。

```bash
.venv/bin/python penplot.py live get                     # 元素清单（id/类型/位置/字号/内容），▶ 标记的是用户当前选中的元素
.venv/bin/python penplot.py live get -o out/cur.json     # 同时导出完整 JSON
.venv/bin/python penplot.py live preview -o out/cur.png  # 当前画布的成品预览图（改之前、改之后都可以看）
.venv/bin/python penplot.py live patch - --note "标题放大" <<'JSON'
[{"op": "update", "id": "e1", "set": {"size": 8}},
 {"op": "add", "element": {"type": "text", "x": 150, "y": 12, "w": 45, "h": 8, "text": "重点！$f=L/2$", "size": 5}}]
JSON
.venv/bin/python penplot.py live set new.penplot.json    # 整个替换画布（大改时用）
```

操作（ops）：

| op | 字段 | 说明 |
|---|---|---|
| `add` | `element` | 新增元素；`id` 可省略（自动生成），`rot/jitter/seed` 自动补 |
| `update` | `id, set:{…}, unset:[…]` | 改字段，如 `{"size": 7}`、`{"text": "…"}`、`{"x": 20, "y": 30}` |
| `move` | `id, dx, dy` | 相对移动 mm |
| `delete` | `id` | 删除元素 |
| `clear` | 无 | 清空所有元素 |
| `meta` | `template / origin / style / write` | 改纸张模板、定位点、字体变形等 |

- 也可以直接调接口：`GET /api/live`、`POST /api/live/edit {"ops":[…], "note":"…", "base_rev":N}`。
- 带上 `base_rev`（`live get` 显示的 rev）可以防止覆盖用户刚做的改动；冲突时会报错，重新 `live get` 再改即可。
- 改之前先 `live get` 看清 id；用户说"这个 / 选中的"就是 ▶ 标记的元素。改完用 `live preview` 自查效果。
- latex 元素改 `size` 后框会自动跟随公式的自然尺寸；text 元素的 `h` 会自动跟随文字高度。
- `note` 会显示在用户页面上，用一句话说明你改了什么。

---

## 3. 文件格式 `.penplot.json`

一个文件 = 一份排版。两种模式：

- `note`（笔记模式）：一段文字，按模板横线自动换行、分页。**长文、作业、信件优先用它**，省事且必然对齐横线。
- `table`（表格模式）：自由摆放元素，类似 PPT。要做标题层级、表格、图形、公式居中、图文混排时用它。只有一页。

JSON Schema：`docs/penplot.schema.json`。缺省字段会自动补默认值，所以只写需要的字段即可。

### 3.1 公共字段

```jsonc
{
  "format": "penplot", "version": 1,
  "mode": "note",                 // "note" | "table"
  "template": "hust_letter",      // 模板 id（penplot.py templates 查看）；null = A4 白纸 210×297
  "origin": null,                 // 定位点 = 机器原点（纸面 mm）[x, y]；null = 默认（见下）
  "write": {"feed": 8000, "flip_y": false},   // 书写速度 mm/min（上限 8000）
  "style": {
    "size": 7.5,                  // 字号 mm（字身高度；笔记模式常用 6–8，表格正文 4.5–6）
    "char_space": 0.0,            // 额外字间距 mm（0.5 = 中等密）
    "math_scale": 0.72,           // 行内公式相对字号
    "deform": {"size": [95,100], "spacing": [99,100], "tilt": [-1,1], "vstretch": [95,100], "hstretch": [95,100]}
  }
}
```

**定位点默认值**：有模板 = 第一条书写横线的最左端；无模板的笔记模式 = (20, 20)；无模板的表格模式 = (0, 0) 纸的左上角。
用户写之前要把笔尖手动对到这个点并"锁定设原点"。改 `origin` 不会移动纸上的文字，只改变机器原点在纸上的位置。

### 3.2 笔记模式 `note`

```jsonc
{
  "format": "penplot", "mode": "note", "template": "hust_letter",
  "style": {"size": 7.5, "char_space": 0.3},
  "note": {
    "text": "第一段……行内公式 $x^2$\n\n$$\\int_0^1 f(x)\\,dx$$\n第二段……",
    "baseline_gap": 1.2,   // 字底离横线 mm
    "line_pad": 1.0,       // 行首/行尾留白 mm
    "indent": 0,           // 段首缩进（字数）
    "keep_blank": false,   // 保留空行（默认连续空行合并）
    "free": {"line_height": 10, "left": 20, "top": 20, "width": 170, "height": 257}   // 仅无模板时使用
  }
}
```

`text` 规则：
- 换行 = 新的一行。
- `$...$` / `\(...\)` 是行内公式；`$$...$$` / `\[...\]` 是独立公式，居中，太高时跨多行。
- Markdown 标记（`#`、`**`、列表符号、链接、代码标记）会被自动去掉，可以直接放 AI 的 Markdown 回答。
- **Markdown 表格不会画成表格**。需要表格就用表格模式。

### 3.3 表格模式 `table`

```jsonc
{
  "format": "penplot", "mode": "table", "template": null,
  "elements": [
    {"id": "t1", "type": "text",  "x": 16, "y": 14, "w": 178, "h": 9, "rot": 0,
     "text": "标题", "size": 6.5, "lh": 1.5, "align": "left", "char_space": 0.5},
    {"id": "m1", "type": "latex", "x": 80, "y": 30, "w": 40, "h": 8, "latex": "f=\\frac{L}{2}", "size": 5.8},
    {"id": "r1", "type": "rect",  "x": 100, "y": 29, "w": 20, "h": 10},
    {"id": "l1", "type": "line",  "x": 20, "y": 60, "w": 150, "h": 1},
    {"id": "v1", "type": "line",  "x": 0,  "y": 80, "w": 40,  "h": 1, "rot": 90},
    {"id": "a1", "type": "arrow", "x": 20, "y": 90, "w": 30, "h": 1},
    {"id": "e1", "type": "ellipse", "x": 60, "y": 90, "w": 20, "h": 12},
    {"id": "s1", "type": "svg", "x": 20, "y": 120, "w": 100, "h": 80,
     "vb": [0, 0, 500, 400], "paths": [[[0,0],[100,50],[200,0]]]}
  ]
}
```

每个元素都有 `x, y, w, h`（外框左上角与宽高，纸面 mm）和 `rot`（度，绕外框中心顺时针）。可选 `jitter`（手抖程度，默认 0.6）和 `seed`（随机种子）。

| type | 专有字段 | 说明 |
|---|---|---|
| `text` | `text, size, lh, align(left/center/right), char_space` | 在宽度 `w` 内自动换行，支持行内 `$公式$`；`h` 只影响编辑框，不裁剪 |
| `latex` | `latex, size` | 公式按比例**缩放进** `w×h` 框并居中。要原始大小，就把框设为自然尺寸（见 4.2） |
| `rect` / `ellipse` | 无 | 手绘风格 |
| `line` / `arrow` | 无 | 从 `(x, y+h/2)` 画到 `(x+w, y+h/2)`，`h` 取 1。竖线用 `rot: 90`：长度为 L、中心在 (cx, cy) 时，取 `x=cx-L/2, y=cy-0.5, w=L` |
| `svg` | `vb:[x,y,w,h], paths:[[[x,y],…],…]` | 折线组，按 `vb` 映射进外框。图片转描线稿用 `penplot.py lineart` |

**单页**：表格模式只有一页。内容放不下时，缩小字号，或拆成多个文件。

---

## 4. 排版要点（做出"好看"的手写版面）

### 4.1 尺寸经验（0.5 mm 笔）

| 用途 | size（mm） |
|---|---|
| 正文 | 4.5–5.5（表格模式）；6–8（笔记模式，取决于行距，约为行距的 0.8 倍） |
| 小标题 | 6–7 |
| 独立公式 | 5.5–6，比正文大约 15%，分式才清楚 |
| 小于 4 mm | 中文笔画会糊，避免使用 |

- 行高：`lh` 1.4–1.6；段落之间留 1.5–3.5 mm，标题前多留一些。
- 页边距：左右至少 15 mm，上下至少 12 mm。用户的写字机有效行程以实际为准，超出纸面会报警告。
- 字间距 `char_space`：0 偏紧，0.3–0.5 是中等，0.8 以上偏松。

### 4.2 程序化排版（推荐）

手算 `h` 很难，用 Python 调用项目本身的渲染函数量尺寸。完整示例见 **`examples/build_cavity.py`**，包括逐行累加 y、标题、居中公式、给结果画框（代替 `\boxed`）、画网格表格。

```python
import sys; sys.path.insert(0, ".")
import plotter, elements, mathhand, penplot
F = plotter.StrokeFont(plotter.DEFAULT_FONT)

# 文本框实际高度
e = {"type": "text", "x": 16, "y": 30, "w": 178, "h": 10, "text": "……", "size": 5, "lh": 1.5, "char_space": 0.5}
_, meta = elements.render_local(e, F); e["h"] = meta["content_h"]

# 公式自然尺寸（作为 latex 元素的 w、h，就不会被缩放）
strokes, w, h, ascent = mathhand.latex_strokes(r"\frac{L}{2}", 5.8, F)
```

### 4.3 LaTeX 支持范围

- 渲染器是 matplotlib mathtext，经 `mathhand.normalize_latex` 预处理。
- 可直接使用：
  - `\frac \dfrac \tfrac`，包括省略花括号的 `\frac L2`；
  - `\sqrt`、上下标、希腊字母；
  - `\left( \right)`、`\quad \qquad`、`\Longrightarrow`、`\pm`、`\int \sum`；
  - `\operatorname`、`\mathrm`、`\text{中文}`（仅在笔记 / 文本框的行内公式里）。
- 不支持，需要自己处理：
  - `\boxed{}`：内容会保留，但框会丢掉，请另外画一个 `rect`。
  - `aligned` 等多行环境：在笔记模式会按 `\\` 拆行；在表格模式请拆成多个 `latex` 元素。
  - `\begin{array}`、`\tag`、`\color`。
- 一定要先跑 `penplot.py validate`。公式解析失败、缺字都会在这里提示。

### 4.4 缺字

手写字体只覆盖常用字，缺的字会留空。用 `penplot.py chars "文本"` 检查，换成近义字，或告诉用户。

---

## 5. HTTP 接口（控制台运行时）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/state` | 连接状态、坐标、书写进度 `job`（含 `eta` 剩余秒数、`resume` 断点） |
| GET | `/api/templates` | 模板列表（纸张尺寸、定位点、横线） |
| GET | `/api/docs`, `/api/doc?name=` | `layouts/` 里保存的排版文件 |
| POST | `/api/doc_save` `{name, doc}` | 保存到 `layouts/<name>.json`（网页"打开…"可见） |
| POST | `/api/doc_compile` `{doc}` | 编译检查：页数、行数、预计分钟、警告。**不动机器** |
| POST | `/api/doc_write` `{doc, page}` | 编译并开始书写。⚠️ 机器会动，见安全规则 |
| POST | `/api/pause` `/api/resume` `/api/abort` `/api/stop` | 暂停 / 继续 / 终止（回原点）/ 急停 |
| POST | `/api/resume_job` | 断点续写 |
| GET | `/api/live?mode=note\|table` | 实时内容：`{mode, rev, doc, sel, by}`；笔记的 `sel` 是 `{start, end, text}`，表格的是元素 id 列表 |
| POST | `/api/live/edit` `{mode, ops \| doc, note, base_rev}` | 热编辑浏览器里的笔记 / 表格（见 2.1） |

---

## 6. 其他命令

```bash
.venv/bin/python penplot.py lineart 图片.png -o 图.penplot.json --width 150   # 照片/插画 -> 描线稿（表格模式文件）
.venv/bin/python penplot.py gcode   xxx.penplot.json -o out/xxx.gcode         # 只生成 G-code
.venv/bin/python plotter.py preview out/xxx.gcode                             # G-code 路径画成 PNG
```

纸张模板（拍照 → 校正 → 识别横线）需要人在网页"纸张模板"页上操作。AI 只能读取模板，不要自己新建。

## 7. 代码地图

| 文件 | 作用 |
|---|---|
| `penplot.py` | 文件格式、校验、编译、预览、命令行（AI 入口） |
| `rich.py` | 图文混排（文字 + 公式 + Markdown 清理 + 字体变形） |
| `mathhand.py` | LaTeX 手写化 |
| `elements.py` | 表格模式元素 → 笔画 |
| `plotter.py` | 字体、G-code |
| `templates_lib.py` | 纸张模板 |
| `lineart.py` | 描线稿 |
| `console.py` | 网页服务、串口、书写任务、断点续写 |
| `note.html` / `table.html` / `device.html` / `tpl.html` / `static/` | 前端，原生 JS，无构建步骤 |
