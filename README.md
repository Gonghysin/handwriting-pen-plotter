# 手写写字机工具链（Handwriting Pen Plotter Studio）

用**自己的手写字体**，把纯文本、AI 生成的 Markdown（含 LaTeX 公式）、矢量图、图片描线稿，排版到真实纸张模板上，再交给步进电机写字机（GRBL）写出来。全部在本机离线运行，浏览器操作。

![笔记模式成品预览](docs/images/final_note.jpg)

## 功能一览

| 模块 | 说明 |
|---|---|
| **设备与对点** | 串口自动识别（GRBL 1.1 协议，115200）；抬笔/落笔、XY/Z 点动（小量程/大量程）；“释放电机 → 手推笔尖对点 → 锁定设原点”；自定义 G-code；操作日志 |
| **笔记模式** | 纯文本 / Markdown 按模板横线逐行手写；`$行内公式$`、`$$独立公式$$` 手写化；自动换行、避头尾、分页 |
| **表格模式** | 类 PPT 版面编辑器：文本框、公式、矩形、椭圆、直线、箭头、导入 SVG、图片转描线稿；拖动 / 缩放 / 旋转 / 双击编辑 / 撤销重做 / 保存文档；**框选多选**后整体移动、整体等比缩放（字号一起变）、统一改字号/字间距；⌘V 直接粘贴 AI 文本 |
| **纸张模板** | 手机拍照（支持 HEIC）→ 自动找纸角 → 透视校正 → 用社保卡（ID-1 卡 85.6×54 mm）标定实际尺寸 → 自动识别横线 → 保存模板 |
| **成品预览** | 在模板照片上以真实墨水笔迹（笔色、笔宽、笔压起伏）渲染将要书写的内容，可下载 PNG |
| **书写控制** | GRBL 字符计数流式发送（连续运动、笔画间不停顿）；暂停 / 继续 / 终止（停稳→复位→抬笔回原点，坐标不丢）/ 急停；进度条显示已用时间与剩余时间（按路程估算、实时校准）；**断点续写**：进度实时落盘，服务重启、急停、终止、断线后都能从断点所在笔画开头继续 |

<table><tr>
<td><img src="docs/images/ui_note.png" alt="笔记模式"></td>
<td><img src="docs/images/ui_table.png" alt="表格模式"></td>
</tr><tr>
<td><img src="docs/images/ui_device.png" alt="设备与对点"></td>
<td><img src="docs/images/ui_tpl.png" alt="纸张模板"></td>
</tr></table>

## 快速开始

```bash
git clone https://github.com/Gonghysin/handwriting-pen-plotter.git
cd handwriting-pen-plotter
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# 准备单线手写字体（格式见下文），二选一：
mkdir -p fonts && cp /path/to/你的字体.json fonts/font.json
# export PLOTTER_FONT=/path/to/你的字体.json

.venv/bin/python console.py
# 浏览器打开 http://127.0.0.1:8765
```

**macOS 桌面应用**：`.venv/bin/python macos/make_app.py` 会在「应用程序」里生成 **镜音雕刻.app**（图标用你自己的手写字体写成），从启动台点开即可。控制台没在运行就先启动，已在运行就直接打开网页（不会打断正在进行的书写）。

<img src="macos/icon_preview.png" width="96" alt="镜音雕刻图标">

写字机用 USB 接到电脑即可（macOS 下为 `/dev/cu.usbserial-*`；CH340 芯片的板子在新版 macOS 免驱）。

## 使用流程

1. **纸张模板**：拍一张纸的照片（整张纸入镜；要标定尺寸就把社保卡/银行卡平放在纸上一起拍）→ 拖动四角对准纸角 → 点卡片四角“用社保卡算尺寸”（或直接选 A4/16 开等）→ 校正 → “自动识别横线”核对行距、边距、行数 → 保存。
2. **对点**：纸放好后，顶部点 **① 释放电机**（抬笔并断电），用手把笔尖推到纸上的**定位点**，点 **② 锁定设原点**，可再点 **③ 点一下** 检查墨点是否对准。
3. **笔记模式**：选模板，粘贴文字 → 生成预览 → 成品预览（可选）→ 开始书写。
4. **表格模式**：选模板，自由摆放文本框/公式/图形/描线稿 → 生成预览 → 开始书写。

> **定位点约定**：默认的机器原点 = **第一条书写横线的最左端**；没有横线的纸在模板页上手动点选；不选模板时为纸的左上角（笔记模式自由排版为 (20, 20)）。
> 笔记模式和表格模式都可以在预览/画布上**拖动红色十字**或输入 X/Y 自定义定位点（靠近默认点自动吸附，可一键恢复默认）；改定位点不会移动纸上的文字，只改变机器原点对应的位置。

## 排版文件 `.penplot.json` 与 AI 协作

笔记模式和表格模式共用一种文件格式 **`.penplot.json`**（说明见 [AGENTS.md](AGENTS.md)，JSON Schema 见 [docs/penplot.schema.json](docs/penplot.schema.json)）：

- 网页里可以"⤓ 导出文件"保存到电脑，也可以"📂 导入文件"从电脑选择打开。导错了模式会自动跳转到对应页面。
- 表格模式的"保存"也存成这个格式（放在 `layouts/`），旧版文档照样能打开。
- 命令行 `penplot.py` 不启动控制台也能校验、统计、出成品预览图、生成 G-code，和网页的编译结果完全一致。

**AI 实时热编辑**：笔记模式或表格模式页面开着时，AI 可以用 `penplot.py live get / patch / preview` 读取和修改你眼前的内容（笔记的文字与参数、表格的元素），1 秒内显示并高亮被改的部分，可一键撤销；AI 能看到你当前选中的文字或元素（见 AGENTS.md 2.1）。

**给 AI 用**：把仓库交给任意 coding agent，它会读 [AGENTS.md](AGENTS.md)，按你的要求生成 `.penplot.json`、出预览图迭代，再交给你导入、对点、书写。程序化排版的完整例子见 [`examples/build_cavity.py`](examples/build_cavity.py)：

![AI 排版示例：共焦腔推导（表格模式，字间距 0.5）](docs/images/example_cavity.jpg)

```bash
.venv/bin/python penplot.py validate examples/共焦腔推导.penplot.json
.venv/bin/python penplot.py info     examples/共焦腔推导.penplot.json
.venv/bin/python penplot.py preview  examples/共焦腔推导.penplot.json -o out/预览.png
```

## 文本与公式

- 换行 = 新的一行；默认连续空行合并（可勾选“保留空行”）。
- 行内公式 `$...$` / `\(...\)` 与文字基线对齐；独立公式 `$$...$$` / `\[...\]` 居中，太高时跨多行。
- `\frac L2`、`\sqrt x` 这类省略花括号的写法自动补全。
- `aligned`、`gather`、`cases` 等多行环境按 `\\` 拆成多行；`\dfrac`、`\boxed`、`\operatorname`、`\text{中文}` 等常见写法自动兼容。
- Markdown 标题、粗体、斜体、列表、链接、代码标记自动去掉，可直接粘贴 AI 的回答。
- 可调：字号、字间距、公式比例、字底离横线距离、行首留白、段首缩进。
- **字体变形**（每个字在范围内随机取值，默认值）：随机大小 95–100%、随机间距 99–100%、随机倾斜 −1–1°、随机垂直拉伸 95–100%、随机水平拉伸 95–100%。

**公式手写化原理**（`mathhand.py`）：用 matplotlib mathtext 离线排版 LaTeX，取得每个字形的字符与墨迹框；用户字体里有的字符（字母、数字、`+ - = ( )` …）直接换成用户的手写笔画并对齐到墨迹框；没有的（希腊字母、∑ ∫ √ ∞ …）把印刷字形栅格化后骨架化提取中心线，变成单线笔画；分数线、根号横线画成带轻微弯曲的手绘线，并对每个字形加小幅随机抖动。

![手写化公式](docs/images/latex_handwritten.png)

![Markdown 粘贴到信纸](docs/images/markdown_on_letter.jpg)

## 图片转描线稿

表格模式“🖼 图片转描线稿”（`lineart.py`）：
1. 形态学**黑帽变换**提取比周围暗的细线（原画勾线）；
2. **滞后阈值**：强响应确定是线，再沿着它接上较淡的部分，避免断成虚线；
3. Lab 颜色空间 Canny 补充无勾线处的色块边界（描线附近的边缘去掉，防双线）；
4. 骨架化 → 追踪成折线 → 去短碎线 → RDP 简化 + Chaikin 平滑 → 端点相近的线首尾相连 → 最近邻排序减少空走。

三个滑块（细节 / 淡线 / 色块边）实时调整，结果同时保存为 SVG。

## 手写字体格式

`fonts/font.json`：每个字符对应若干**单线笔画**，每笔是展平的坐标序列 `[x0, y0, x1, y1, …]`，坐标位于 600×600 的 em 框内，y 轴向下，基线约在 y≈490。

```json
{"的": [[177.0,134.4, 179.1,127.3, ...], [135.7,226.9, ...]], "a": [[...]]}
```

单线（中心线）字体才适合写字机；普通 TTF 是轮廓字形，写出来会是空心双线。

## 模板格式

`templates/<id>.json`（模板照片 `templates/<id>.jpg` 为已校正、铺满整张纸的图像）：

```json
{
  "id": "hust_letter", "name": "华中科技大学信纸", "paper": [193.0, 270.0], "image": "hust_letter.jpg",
  "note": {"left": 14.6, "right": 16.1, "top": 57.1, "bottom": 22.2, "pitch": 9.0, "count": 22,
           "rows": [0, 9, 18, "…", 190.7]}
}
```

- `note`：笔记写入格式参数（mm）。给出左/右/上/下边距、行距、行数即可算出每一行；`rows` 可选，为实测的每条横线相对第一条的 y（处理末行不等距等情况）。
- 没有横线的纸省略 `note`，改为给出 `"origin": [x, y]`。

## 写字机与固件

开发与测试用机：GRBL 兼容控制器（固件 `VER:1.3a`，带蓝牙“BtWriter”模式），XY 步进电机，Z 轴步进电机 + 复位弹簧的抬笔机构。G-code 约定：

```
G21 / G90，单位 mm、绝对坐标；Z5 = 落笔，Z0 = 抬笔；Y 轴向下（纸面坐标）；结束 G90G0 X0Y0
```

调试中得到的关键设置：

| 设置 | 原值 → 现值 | 原因 |
|---|---|---|
| `$1` 步进电机空闲延时 | 25 → **255**（常保持） | 抬笔机构带复位弹簧，电机空闲断电后笔立刻弹回、Z 失步抽搐 |
| `$110/$111` XY 最高速度 | 5000 → **8000** mm/min | 提速 |
| `$11` 拐角偏差 | 0.010 → **0.020** | 手写笔画由大量小折线组成，拐角减速是主要瓶颈 |

其他经验：
- **空闲自动释放电机**（设备页可关）：不书写时 `$1=25` 电机断电、笔抬起，可直接手推笔架；开始书写、落笔、Z 点动时自动 `$1=255` 锁定，书写结束 / 终止 / 抬笔后再释放。
- “释放电机”是临时把 `$1` 改回 25 再走一个 **0.1 mm** 往返让控制器进入空闲（0.01 mm 小于 1 步会被忽略，电机不会断电）；“锁定”再改回 255。
- Z 轴没有传感器，读数是计算值；失步后在“设备”页把笔抬到顶点，点“当前高度设为 Z0”重新归零。
- 发送采用 GRBL 字符计数协议（保持 128 字节接收缓冲区满），规划器可前瞻，线段之间不减速停顿；逐行等 `ok` 的发送方式会让每段都停一下。

## 目录结构

```
penplot.py        排版文件格式 / 校验 / 编译 / 成品预览 / 命令行（AI 入口，见 AGENTS.md）
console.py        本地 Web 服务 + 串口控制 + 书写任务（GRBL 流式发送、暂停/终止）
plotter.py        字体加载、G-code 生成/解析/预览、命令行工具
rich.py           图文混排排版器（文字 + LaTeX + Markdown 清理 + 字体变形），笔记模式与文本框共用
mathhand.py       LaTeX 手写化
elements.py       表格模式元素 → 手写笔画（文本框/公式/图形/SVG）
lineart.py        图片 → 描线稿单线矢量
templates_lib.py  纸张模板：照片上传、纸角检测、透视校正、卡片标定、横线识别
device.html note.html table.html tpl.html   四个页面
static/           公共导航、样式、字体变形面板、成品预览渲染、示例
templates/        纸张模板（参数 JSON；照片不随仓库发布）
grbl_cmd.py       命令行给写字机发几条指令的小工具
restart.sh        安全重启控制台（正在书写时拒绝重启）
macos/make_app.py 生成 macOS 应用「镜音雕刻.app」
examples/         排版文件示例与程序化排版脚本
AGENTS.md         给 AI 的操作手册（CLAUDE.md 为其软链接）
```

本机运行时生成（不入库）：`fonts/`（手写字体）、`logs/`（操作日志）、`out/`（G-code、预览图、SVG）、`layouts/`（表格模式保存的版面）。

## 命令行

```bash
.venv/bin/python plotter.py preview a.gcode            # G-code 路径画成 PNG
.venv/bin/python plotter.py gen -f 文章.txt -o out/a.gcode
.venv/bin/python plotter.py send out/a.gcode           # 串口直写
.venv/bin/python plotter.py ports
```


## 独立 macOS 应用

`./build_app.sh` 用 PyInstaller 打包出自包含的 `build_tmp/dist/镜音雕刻.app`（原生窗口，不开浏览器，端口自动选空闲的），拷到 /Applications 即可。
打包后用户数据（手写字体、模板、日志、输出、版面、配置）都在 `~/Library/Application Support/镜音雕刻/`；源码方式运行（`python app.py` / `console.py`）仍用项目目录。路径见 `paths.py`。
