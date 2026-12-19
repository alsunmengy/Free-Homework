# Free-Homework —— 作业自动填答（手写体贴答案）

读一份**有文本层的 PDF 试卷**，问一次 LLM 拿「每题答案 + 是否易错 + 易错项 + 错误率」，
然后把 `Answer/A|B|C|D/` 里的手写字母图随机旋转（−4~6°）、随机缩放（0.8~1.2），
贴到每道题**题号的左侧**，逐页输出 400 DPI 成品图 + 成品 PDF。

**每题都必须贴，一道不留空**：普通题贴正确答案，只有易错题贴学生容易写错的那个易错项。

---

## 0. 语言选型

需求里是四件事：真实 chat/completions HTTP 调用、JSON 读写、图片旋转/缩放/拼贴、PDF 文本层取坐标。
Python 标准库自带前两件，`Pillow` 做图片变换，`pdftotext/pdftoppm` 做 PDF，四件全是现成的；
C++ 得引 libcurl + 手写 JSON + 手写 PNG 编解码。所以本项目用 **Python 3 + Pillow + poppler**，
"重活"（旋转/缩放/贴图）在 PIL 的 C 实现里跑，整卷 6 页合成约 5 秒。
`src/` 按"一个模块一件事"切分，若要翻成 C++ 可逐文件对应。

---

## 1. 只用一次 LLM（成本约束）

| 阶段 | 是否调模型 | 说明 |
|---|---|---|
| `tools/generate_answers.py` | **1 次**（整卷一次批量请求） | 题目清单 + 全文一次发过去，返回全部题目答案 |
| `tools/compose.py` | 0 | 只读 answer.json，取图 / 随机 n / 角度 / 缩放 / 旋转 / 贴图 / 出图 |
| `tools/check.py` | 0 | 纯本地规则 |
| `tools/check_multiselect.py` | 0 | 多选规格自检 |

没有"每题一次 HTTP"，没有"校验时再问模型"，也没有失败重试再调模型
（解析失败直接报错退出，把模型原始输出留档给人看）。
调用次数写进 `answer.json` 的 `llm.calls`，`check.py` 会核对它必须等于 1。

---

## 2. 目录结构（本目录就是仓库根）

```
Free-Homework/
├── Answer/                     # 手写字形库（48 个字符 / 1118 个字形，运行时探测，代码里不写死）
│   ├── A~Z/  A_01.png …            # 大写字母（A 68、B 58、C 65、D 63、E 61、F 33、I 18、N 25、O 20、R 16、T 18）
│   ├── a~z/  a_01.png …            # 小写字母（与大写是两套库，互不覆盖）
│   ├── 0~9/  0_01.png …            # 数字
│   └── %/    %_01.png …            # 符号
├── answer.json                 # 生成阶段产物：题号 → 答案（正确/易错/易错项/错误率）
├── config.example.json         # 配置模板（只有占位符，可安全提交）
├── config.local.json           # 本机真实配置（已 gitignore）
├── .env.example / .env         # key 模板 / 真实值（.env 已 gitignore）
├── layout.json                 # PDF 题号坐标（生成物，gitignore）
├── sample.pdf                  # 本地样例卷（6 页 A4 完形填空）——*.pdf 已忽略，不入库
├── run.sh                      # 一条命令跑完全流程
├── src/                        # 全部实现
│   ├── config.py               # 读配置、取 key（env/.env）、运行时算提示词哈希
│   ├── glyphs.py               # 运行时光盘扫 Answer/A~D，随机取一个字母图
│   ├── pdf_layout.py           # pdftotext -bbox-layout 取题号坐标 + 实测墨迹左边界
│   ├── llm.py                  # 唯一发 HTTP 的模块（chat/completions，证据不含 key）
│   ├── answers.py              # answer.json 结构与语义（易错判定、多选解析）
│   ├── compose.py              # 旋转/缩放/贴图 + placement.json + 成品 PDF + 预览
│   ├── check.py                # 结构性校验（不读像素）
│   └── paths.py                # 输出目录按日期隔离
├── prompts/answer_prompt.md    # 提示词模板
├── tools/                      # 命令行薄壳
│   ├── pdf_layout.py           # → layout.json
│   ├── render_pages.sh         # → pages/page-N.png（400 DPI）
│   ├── generate_answers.py     # → answer.json（唯一一次 LLM 调用）
│   ├── compose.py              # → out/<日期_时分>/ 成品
│   ├── check.py                # → verification.json（结构校验）
│   ├── check_multiselect.py    # 多选规格自检
│   ├── letters_selftest.py     # 字母全集自检（E/F 缺失容错 + A~F 全用上）
│   ├── build_glyphs_alpha.py   # 纯 alpha 拆字（E/F 这类带横杠字母用；不删横线）
│   └── verify_glyph_bars.py    # 横杠自检（E 三横 / F 两横），独立复核已入库字形
├── pages/                      # 400 DPI 原页（gitignore）
└── out/                        # 按日期隔离的成品（gitignore）
```

`Answer/<字符>/` 每个目录是一套字形库：黑笔画 + 透明底的 RGBA PNG，命名 `<字符>_<数字>.png`。
**大小写分库**（`A/` 与 `a/` 是两套，互不覆盖）；数字和符号直接用字符本身当目录与前缀（`0/`、`%/`）。
`_contact.png`、`meta.json` 不计入字形数。

当前共 **48 个字符 / 1118 个字形**，全部做过归一化（扶正到垂直、按类别统一高度：大写·数字 104px、x 高 62px、降部 133px、
笔画粗细用灰度形态学统一且保留笔锋），可直接用于排版。全库预览：

![字形库总览](docs/glyph-overview.jpg)

---

## 3. 运行方式

依赖：`python3` + `Pillow`、`poppler-utils`（`pdftotext` / `pdftoppm`）。

```bash
pip install Pillow          # 或 apt install python3-pil
sudo apt install poppler-utils
```

### 3.1 配置（key 只走环境变量 / .env，绝不进仓库）

```bash
cp config.example.json config.local.json     # 填 provider / base_url / model / api_key_env
cp .env.example .env                         # 填真实 key
# 或者只导出环境变量（优先于 .env）：
export HOMEWORK_LLM_API_KEY='你的 key'
```

`config.local.json` 字段：

| 字段 | 说明 |
|---|---|
| `provider` | 标签，会记录进 answer.json 便于溯源 |
| `base_url` | OpenAI 兼容根地址，程序请求 `{base_url}/chat/completions` |
| `model` | 模型名 |
| `api_key_env` | **存放 key 的环境变量名**；key 本身永远不写进配置文件 |
| `prompt_template` | 提示词文件路径（相对仓库根），也可内联多行文本 |
| `temperature` / `timeout_s` / `dpi` / `extra_headers` | 常规参数 |

**没有 key 时**（实测输出）：

```
[配置错误] 取不到 API key：环境变量 HOMEWORK_LLM_API_KEY 未设置，.env 里也没有这一项。
  export HOMEWORK_LLM_API_KEY='你的 key'      # 变量名来自 config 的 api_key_env
  或写进 ./.env：HOMEWORK_LLM_API_KEY=你的key
```

### 3.2 一条命令

```bash
./run.sh sample.pdf                            # 全流程（LLM 1 次）
./run.sh sample.pdf --seed 2026                # 固定 seed，可复现
./run.sh sample.pdf --dpi 300                  # 换 DPI
./run.sh sample.pdf --skip-llm                 # 复用已有 answer.json，0 次模型调用
./run.sh sample.pdf --run-id 2026-12-06_1530   # 指定输出目录名
```

等价分步：

```bash
python3 tools/pdf_layout.py sample.pdf -o layout.json
./tools/render_pages.sh sample.pdf pages 400
python3 tools/generate_answers.py --pdf sample.pdf     # ← 唯一一次 LLM 调用
python3 tools/compose.py --dpi 400 --seed 2026         # 纯脚本
python3 tools/check.py                                 # 结构校验
```

---

## 4. 输出按日期隔离

每次运行输出到 **`out/<YYYY-MM-DD_HHMM>/`**（例：`out/2026-12-06_1126/`）。
同一分钟内再跑会追加 `-2`、`-3` 后缀，不会覆盖已有目录。
**同一天多次运行靠"时分"隔离**（不是只按日期分），所以历史产物不会混在一起。

一次运行的目录内容：

```
out/2026-12-06_1126/
├── page-1.png … page-6.png     逐页成品
├── homework-filled.pdf         合成后的成品 PDF
├── placement.json              每题用的图片/角度/缩放/坐标/是否易错
├── verification.json           结构校验报告
├── llm_evidence.json           请求/响应要点（无 key）
├── llm_raw.txt                 模型原始输出
├── preview/page-N.jpg          缩小预览
└── multiselect-test/           多选规格自检产物（跑 check_multiselect 才有）
```

---

## 5. 语义规则

### 5.1 每题必答，易错题贴易错项

- 卷面**每一道题**都必须有手写答案：`answer.json` 少一条 → 报错；
  某题没贴上线 → `compose.py` 结尾的 `uncovered` 检查直接报错。
- 普通题贴 `correct`；易错题贴 `wrong_answer`。
  例：1~5 题只有第 4 题易错 → 1、2、3、5 贴正确项，第 4 题贴易错项，5 道题全都有手写。

### 5.2 易错判定

- 提示词要求模型逐题给出 `correct`、`error_rate`（0~1）、`easy_wrong`、`wrong_answer`。
- 程序侧兜一层：`error_rate > 0.75` **或** 模型标了 `easy_wrong`，都算易错题。
- 易错题没有 `wrong_answer` → 报错（不替你编一个"易错项"）；
  `wrong_answer == correct` → 报错。

### 5.3 多选（保留规格，当前不是默认）

语法填空现在一题一答案，但多答案分支是活的：

- `correct` / `wrong_answer` / `answer` 都可以是 `"A B C"`，`multi: true`；
- 贴图按字母**逐张**随机取图（各自随机角度/缩放），从右往左贴，保证读出来是 `A B C`；
- `python3 tools/check_multiselect.py` 会把两道题改成多选跑一遍验证。

### 5.4 素材数量与字母集合都运行时探测（含 E/F 兜底）

`src/glyphs.py:scan()` 每次初始化都重新扫 `Answer/` 下的**所有单大写字母目录**，
正则 `^<字母>_<数字>\.png$` 逐个统计。代码里没有写死的数量常量，也**没有写死的字母集合**
（当前 A~F，将来加 G/ 不用改代码）。

兜底语义（E、F 就是这种）：

- 先按 `answer.json` 算出**本次真正用到的字母**（`used_letters`）；
- 只有被用到的字母缺失/为空才报错：`答案里用到了 E，但缺少目录 .../Answer/E`；
- 没被用到的字母（比如这份卷子只用 A~D）**不取任何图片**，目录缺了也不影响，日志里标 `[未用到（不取图）]`；
- 每次运行都会把磁盘上各字母的数量打印出来，便于核对。

```
[字形库] 运行时扫描 .../Answer
   A = 68 张   [必需]
   B = 58 张   [必需]
   C = 65 张   [必需]
   D = 63 张   [必需]
   E = 67 张   [未用到（不取图）]
   F = 35 张   [未用到（不取图）]
   本次用到: A B C D
```

答案 A → 在 `1..N` 里取随机整数 `n` → 用 `<字母>_<n>.png`；E/F 与 A~D **走同一条代码路径**
（同一套随机取图 / −4~6° 旋转 / 0.8~1.2 缩放 / 贴题号左侧），没有第二套分支。

**怎么验证 A~F 全都能用**（不要求真跑到无限素材）：

```bash
python3 tools/letters_selftest.py        # 产物进 out/<日期_时分>/ 下的两个测试目录
```

它做两件事：
1. **兜底容错**：把字形库复制成"只有 A~D"的临时目录，用原 `answer.json` 跑一遍 → 必须 60/60 成功；
2. **全字母**：把前 6 题改成答案分别是 A/B/C/D/E/F，再单独造一题"易错项=E"，
   跑一遍完整合成 + 结构校验 → 六个字母都必须出现在贴图记录里。

### 5.5 E/F 这类"带横杠字母"的字形是怎么做的（纯 alpha，不删横线）

**为什么换做法**：通用拆字流水线（二值化→形态学→"删纸面残线"）会把手写 E 的上横、F 的顶横
当成噪点删掉（E 变成 Ⅰ/Ⅲ、F 变成 Ⅰ），也会把两个贴得近的字母并成一个块（贴出来双影）。
现在改成**只按 alpha 通道拆**，规则如下（`tools/build_glyphs_alpha.py`）：

1. 前景 = `alpha > 16`（实测 8/16/24/32 阈值下连通域数量与结果一致，取中间值最稳）；
2. 8 连通域标记 → 每个连通域只是"笔画片段"（手写 E 的三条横常与竖笔不连，是独立连通域）；
3. 同一字母的片段按几何邻近**归组**（x 重叠 ≥ 30% 且竖向间隙 ≤ 0.65×片段高度中位数）；
   **不删任何"看起来像横线"的片段**；
4. 每个字母的裁剪**直接从原图 RGBA 切**，保留原始像素与 alpha——不重新二值化、不腐蚀、不做形态学；
5. 疑似"两字粘连"（过高/过宽）先按行/列投影谷值切开；切不开就整块剔除并写进报告；
6. 入库前做**横杠自检**，不合格一律剔除并记录（绝不静默入库）：
   - E 必须同时具备 上/中/下 三条横杠，且横杠中心分别落在 0~40% / 20~78% / 55~100% 高度区间；
   - F 必须同时具备 上/中 两条横杠，中心落在 0~35% / 18~85%；
   - 横杠条数 ≥ 2×期望（E 6 条、F 4 条）→ 判为双影/两字重叠，剔除。

横杠检测用两个互补信号取最大值，避开"手写笔画倾斜导致单行覆盖率低"的坑：
跨度带（10% 高的滑动带内墨迹横跨 ≥ 50% 字宽）+ 密度峰（逐行墨点密度平滑后取峰）。

**当前结果**（`Answer/E/report.json`、`Answer/F/report.json` 有完整清单）：

| 字母 | 连通域 | 归组后 | 拆分 | 入库 | 剔除 | 横杠分布 |
|---|---|---|---|---|---|---|
| E | 132(+1 噪点) | 59 | 10 处 | **61** | 8 | 3 条×60、4 条×1 |
| F | 79 | 32 | 7 处 | **33** | 6 | 2 条×30、3 条×3 |

被剔除的都是"真有问题"的块（横杠只有 2 条 / 4 条双影 / 过高过宽粘连 / 行覆盖不足缺竖笔），
每一条都带源图坐标与原因，见 `Answer/E|F/report.json`。

**重建 & 复核命令**：

```bash
# 1. 重拆（源图直接给中转站那张 PNG）
python3 tools/build_glyphs_alpha.py /path/to/E.png E Answer/E
python3 tools/build_glyphs_alpha.py /path/to/F.png F Answer/F
# 2. 独立复核（重新从入库 PNG 算横杠，不看构建期结论）
python3 tools/verify_glyph_bars.py E Answer/E    # 期望 61/61 通过
python3 tools/verify_glyph_bars.py F Answer/F    # 期望 33/33 通过
```

**目视核对图**：`out/2026-12-06_1150/glyph-review/E_F_review.png`
（每个格子是一个入库存档字形，格内小字为编号 / 高度 / 横杠数；同时有单字母版
`E_glyphs.png`、`F_glyphs.png`）。

---

## 6. answer.json 结构（模型答案的中间产物）

键位 `p<页号>-<题号>` 按页分，多篇同卷同题号互不干扰；贴图阶段**只读这个文件**，不回头问模型。

```json
{
  "generated_at": "2026-12-06T11:27:10+08:00",
  "provider": "local-openai-compatible",
  "model": "deepseek/deepseek-flash",
  "rules": "每题必答；error_rate > 0.75 视为易错题并贴易错项，否则贴正确答案；多选按字母逐个拼贴",
  "llm": {
    "calls": 1,
    "prompt_path": ".../prompts/answer_prompt.md",
    "prompt_sha256": "4dcf235437149cd348c142c1595db01ec29a7e474b82615a5d869c0721437152",
    "prompt_sha256_source": "runtime",
    "http_status": 200,
    "usage": {"prompt_tokens": 3626, "completion_tokens": 20190, "total_tokens": 23816}
  },
  "questions": {
    "p1-42": {
      "page": 1, "number": "42",
      "correct": "D", "multi": false,
      "easy_wrong": true, "wrong_answer": "B",
      "error_rate": 0.78,
      "answer": "B"
    }
  }
}
```

| 字段 | 含义 |
|---|---|
| `correct` | 正确答案（多选 `"A C"`） |
| `multi` | 是否多选 |
| `easy_wrong` | 是否易错题 |
| `wrong_answer` | 易错项（易错题必有；普通题 `null`） |
| `error_rate` | 该题错误率 0~1 |
| `answer` | **最终要贴的答案**：易错题 = `wrong_answer`，普通题 = `correct` |
| `llm.calls` | 本轮模型调用次数，恒为 1（`check.py` 会核对） |
| `llm.prompt_sha256` | 提示词哈希，**运行时计算**后记录 |

### 提示词哈希不做断言

提示词随改随用，哈希是**运行时算出来记录**的，不是写死的白名单/断言值。
改了提示词只会让这个记录值变化，不会让流程失败；需要固定记录值时可 `--prompt-hash <值>` 覆盖
（`prompt_sha256_source` 会标成 `override`）。当前提示词 `prompts/answer_prompt.md`
完整哈希见 `answer.json` → `llm.prompt_sha256`。

---

## 7. 贴图参数

| 项 | 值 | 位置 |
|---|---|---|
| 位置 | 题号左侧，右边缘离题号墨迹 5px，基线与题号对齐 | `src/compose.py` |
| 旋转 | −4~6 度（整数度，与 MD 示例一致） | `rng.randint(-4, 6)` |
| 缩放 | 0.8~1.2，**浮点** | `rng.uniform(0.8, 1.2)` |
| 字高 | 题号字高 × 1.35，再按行距 ×0.92 封顶 | `HEIGHT_FACTOR` / `PITCH_CAP` |
| 随机 | `--seed` 固定即逐字节可复现 | 记录在 `placement.json` |
| 记录 | `placement.json`：图片/角度/缩放/坐标/易错标记 | `compose.py` |

> MD 里那段缩放示例是错的：`std::uniform_int_distribution<> dis(0.8, 1.2); int num = dis(gen);`
> —— 整数分布把 0.8/1.2 截断成 0 和 1，再赋给 `int` 又丢小数。本项目对应写法是
> `rng.uniform(0.8, 1.2)` 用 `float` 存，参与像素计算后才 `round`。

---

## 8. 校验：只做结构校验，不做图像判定

`python3 tools/check.py` 检查四类**非视觉**事实，任何一条不过退出码 1：

1. **覆盖**：`answer.json` 题数 == 卷面题数；每题至少 1 张贴纸（无空题）。
2. **语义**：每题贴出的字母序列（按 x 从左到右）== `answer` 字段；
   易错题 == `wrong_answer`、普通题 == `correct`；`wrong_answer != correct`。
3. **取值**：角度 ∈ [−4, 6]；缩放 ∈ [0.8, 1.2]；图片编号 ∈ 1..该字母实际张数（对 A~F 任意字母同一套判据）；
   若答案用到某字母但 placement 里没有它的数量记录，直接判失败。
4. **成本**：`answer.json` 的 `llm.calls` == 1（贴图阶段 0 次调用）。

**不做的事**：不读像素判断"有没有压字"，不做"题号是否被覆盖"的图像比对，
不需要人眼确认，也没有视觉验收产物。`preview/` 只是缩小图，方便快速翻看，不参与任何判定。

---

## 9. key 安全

- 代码里**没有**任何硬编码 key；`src/llm.py` 只从参数取 key，日志只记 `api_key_present: true` 和变量名。
- 真实 key 只有两个来源：环境变量（优先）或仓库根的 `.env`；配置文件里只写**变量名** `api_key_env`。
- `.gitignore` 排除：`config.json`、`config.local.json`、`.env`、`.env.*`（保留 `.env.example`）、
  `*.key`、`*.pem`、`secrets.json`、`out/`、`pages/`、`layout.json`、`*.pdf`。
- `config.example.json` / `.env.example` 只有占位符，可安全提交。

**怎么验证仓库里搜不到真实 key**（本项目实际执行过，结论见汇报）：

```bash
# 1) 精确字符串检索：把真实 key 当 needle（-F 固定串，含二进制）
grep -rFl --binary-files=text -F "$KEY" .
# 2) 整个 workspace 同样检索
# 3) 模式检索疑似密钥字面量
grep -rnE 'sk-[A-Za-z0-9_-]{16,}|Bearer [A-Za-z0-9_-]{16,}' .
# 4) 验证 .gitignore 真生效（临时 git 仓库里 git add -A -n 看待提交清单）
```

---

## 10. 已知限制

- **只支持有文本层的 PDF**；扫描件/照片没有文本层，`tools/pdf_layout.py` 会明确报错退出，OCR 本项目不做。
- 题号定位依赖"选项行行首 `41.`"这类版式（`xMin ≤ 100pt`、字高 ≥ 12pt），版式怪异可调 `--max-x` / `--min-height`。
- `error_rate` 是**模型估计值**，不是真实统计数据；有真实易错率表就直接改 `answer.json` 的
  `error_rate` / `easy_wrong` / `wrong_answer`，贴图阶段只读它。

---

## 11. 发布与从远端使用

仓库：<https://github.com/alsunmengy/Free-Homework>（分支 `main`）

**仓库里有什么、没有什么**：

| 入库 | 不入库（`.gitignore`） |
|---|---|
| `Answer/A~F/` 手写字形（3.7 MB，348 个笔画 PNG + 各字母 `_contact.png` / `meta.json`） | `out/`（成品，本次 137 MB）、`pages/`（400 DPI 原页） |
| `src/`、`tools/`、`prompts/`、`run.sh`、`README.md`、`LICENSE` | `*.pdf`（题目卷与成品 PDF，都可能是别人的卷子/大文件） |
| `answer.json`（60 题答案，含模型估计的错误率） | `config.local.json` / `config.json` / `.env`（真 key 只在这） |
| `config.example.json` / `.env.example`（只有占位符） | `layout.json`（题号坐标，本机路径） |

所以克隆下来后**没有现成的题目 PDF**，要自己放一份：

```bash
git clone https://github.com/alsunmengy/Free-Homework.git
cd Free-Homework
pip install Pillow && sudo apt install poppler-utils

cp config.example.json config.local.json   # 填 provider / base_url / model / api_key_env
cp .env.example .env                       # 填真实 key（或用 export）
cp /你的/卷子.pdf .                         # 文本层 PDF，名字随意
./run.sh 卷子.pdf --seed 2026              # 一条命令：layout → 渲染 → 问一次模型 → 贴图 → 校验
```

## 12. 已知限制（发布补充）

- `answer.json` 里的 `source` / `prompt_path` 只作溯源记录，发布时已改成相对路径（不含本机绝对路径）。
- `Answer/*/meta.json` 的 `source` 同样只记源文件名，不含中转站账号路径。

---

## 13. Windows：构建与使用（双击即用的 exe）

把整套流程做成 Windows 程序：**双击 `FreeHomework.exe` 就能用，用户机器上不需要装 Python、不需要编译器、不需要命令行。**

> **v1.3.1 起界面层改用 PySide6（Qt）重做**：`FreeHomework.exe` 变成极小的启动器，
> 拉起 `runtime\pythonw.exe app\ui\main.py`；原 01–04 卡片、G1–G3 字形页的文案与布局保持不变，
> 新增回弹动画、小米式加载、弹出式「字符偏移」菜单与彩纸礼花（见第 16 节）。
> 下面 13.1–13.3 的 C++ 自绘说明是 v1.0.x 的历史记录，`windows/FreeHomework.cpp` 仅留作参考；
> 构建命令与绿色包目录结构仍然适用（`windows/pyside/` → `app/ui/`）。

![Windows 界面](docs/windows/ui-windows.png)

### 13.1 形态选择：原生 GUI + 绿色包（不是单文件 exe）

| 方案 | 代价 | 结论 |
|---|---|---|
| 单文件 exe（PyInstaller / Nuitka 打包 Python） | 需要能跑 Windows 版打包器；Pillow + PyMuPDF + 内嵌解释器塞进一个 PE，首次启动解压到临时目录，杀软误报率高，体积 200 MB+ | 放弃 |
| **原生 Win32 GUI（C++）+ 同目录内嵌 Python 运行时** | 一个 874 KB 的 exe + 一个 133 MB 的绿色目录 | **采用** |

理由：界面是纯原生 Win32 + GDI+ 自绘（无 Qt/Electron/WebView），启动 <200 ms；
业务逻辑仍在 Python 里（`app/` 目录），依赖 **Python embeddable 包 + win_amd64 wheel**，
解压即用、不写注册表、不装任何东西。整个目录拷走就能跑。

```
dist/FreeHomework-Windows-x64/          ← 整包拷给用户
├── FreeHomework.exe                    # 874 KB 原生 GUI（PE32+ x86-64，无控制台）
├── runtime/                            # Python 3.11 embeddable + Pillow + PyMuPDF
│   ├── python.exe / python311.dll …
│   ├── python311._pth                  # 让内嵌解释器认识 Lib\site-packages
│   └── Lib/site-packages/{PIL,pymupdf,…}
├── app/                                # 业务代码（与仓库同源）
│   ├── src/ tools/ prompts/ Answer/    # 贴图、字形库、提示词
│   └── config.example.json
├── fonts/                              # 霞鹜文楷（界面字体，OFL）
├── out/                                # 默认输出目录（界面里可改）
└── README-Windows.txt                  # 给用户看的三步说明
```

**为什么不把 Python 编进 exe**：交叉编译机是 Linux，把 CPython + C 扩展静态编进 PE
需要 MSVC 工具链和整套 Windows 版依赖，成本远高于收益；而「绿色目录 + 同名 exe」
对用户来说体验一样是双击即用。

### 13.2 构建（Linux 交叉编译，一条命令）

```bash
sudo apt install mingw-w64            # x86_64-w64-mingw32-g++ / windres
./tools/build_windows.sh              # 产出 dist/FreeHomework-Windows-x64/ 与 .zip
```

脚本做的事（`tools/build_windows.sh`，6 步，全部可复跑）：

| 步骤 | 内容 |
|---|---|
| 0 | 检查 `x86_64-w64-mingw32-g++` / `windres` / `curl` / `unzip`，缺哪个直接报名字 |
| 1 | 下载 Python 3.11.9 embeddable amd64 包（华为云镜像，失败回退 python.org）解到 `runtime/` |
| 2 | `pip download --platform win_amd64 --python-version 3.11` 拉 `pymupdf` + `pillow` 的 win_amd64 wheel，解压进 `runtime/Lib/site-packages` |
| 3 | 拷 `src/ tools/ prompts/ Answer/` 到 `app/`，**剥掉** `config.local.json` / `.env` / `answer.json` / `__pycache__` |
| 4 | 打包霞鹜文楷（本机没有就警告并退回系统字体，不中断构建） |
| 5 | `windres` 编资源（图标 + 版本信息 + manifest），`g++ -municode -mwindows` 编 exe |
| 6 | 写 `README-Windows.txt`，打 `dist/FreeHomework-Windows-x64.zip` |

下载缓存放 `build/windows-cache/`（已 gitignore，删了会自动重下）。
Windows 侧不需要任何东西；如果想在 Windows 上重编 exe，用 MSYS2 的 mingw-w64 跑同一条命令即可。

### 13.3 界面（参考 guanmo-ai/ui-moments 的视觉语言）

| 参考站的做法 | 本项目的实现 |
|---|---|
| 近黑底 `#0b0b0c`、卡片 `#16161a` | 同一套色值，竖向微渐变 + 顶部一圈微光 |
| 1px 头发丝描边（`rgb(250 250 250 / .09)`） | `Pen(Color(33,33,37), 1.0)` 描边，不用阴影 |
| 大圆角（卡片 16px、按钮胶囊 999px） | `GDI+ GraphicsPath` 圆弧：卡片 16px，按钮 `h/2` 胶囊 |
| 等宽小标签带字距（eyebrow） | `DrawEyebrow()` 逐字画 + 1.6px 字距，`LXGW WenKai Mono` 11px |
| 黑白灰三级文字（`#fafafa` / `#c8c8cd` / `#96969d`） | 同三级；按钮主色白底黑字（`#fafafa` on `#0b0b0c`） |
| 五列卡片画廊 | 四块卡片：`01 输入` / `02 进度与日志` / `03 API 设置` / `04 运行` |

### 13.3.1 高 DPI 与清晰度（v1.0.1 重做）

v1.0.0 的做法是"1080×720 逻辑像素 + 绘制时整幅 `ScaleTransform`"，实测在 4K/200% 下偏糊。
v1.0.1 直接把这一层拆掉，改成**物理像素直绘**：

| 项 | 实现 | 位置 |
|---|---|---|
| DPI 感知 | `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)`，失败降级 Per-Monitor → System；manifest 同时声明 `permonitorv2,system` | `EnableDpiAwareness()` / `windows/app.manifest` |
| 初始 DPI | 先用系统 DPI 估，窗口落到具体监视器后用 `GetDpiForMonitor` 校正并重设窗口尺寸 | `DpiForMonitorOfWindow()` |
| 跨屏拖动 | `WM_DPICHANGED` 里重建字体 + 按系统建议矩形 `SetWindowPos` + 重排 | `WndProc` |
| 尺寸/间距 | 全部走 `PX(logical) = round(logical × dpi / 96)`，没有任何写死像素 | `static inline int PX(double)` |
| 字号 | 字体在 `LoadFonts()` 里按 `px(逻辑字号 × dpi/96)` 直接造物理像素高（`UnitPixel`） | `LoadFonts()` |
| 文字光栅化 | `TextRenderingHintClearTypeGridFit`；画布是 **32bpp DIB**（`CreateCompatibleBitmap` 常给 24bpp，会让 GDI+ 静默关掉 ClearType） | `Paint()` / `WM_PAINT` |
| 边框/圆角 | 1.0px 描边 + 官方圆弧路径，按物理像素落点，不发虚 | `StrokeRound()` |
| 两套版式 | 标准版（边距 28、右栏 340、字号 26/15/13/12）需要 876×770 逻辑像素；紧凑版（18/300、22/14/12/11）只要 748×666。空间不够就自动切紧凑版 | `MakeMetrics()` / `SelectMetrics()` |
| 最小尺寸 | `WM_GETMINMAXINFO` 用**紧凑版**下限（748×666 逻辑；v1.0.3 起按实测行高算出的实际下限是 **748×676**），所以小屏也能缩到不压字的尺寸 | `WndProc` |
| 窗口初始尺寸 | 设计尺寸按 DPI 放大 → 夹到监视器工作区 → 保底最小；4K@100% 铺满、1080p@250% 允许超屏（宁可超出也不压字） | `ComputeInitialSize()` |
| 文本防重叠 | `DrawText()` 先 `MeasureString` 实测：装不下按 ×0.94/0.88/0.82 换小字号（仍按 DPI 真实光栅化），最后才 `EllipsisCharacter` 截断，永不越过自己的矩形 | `DrawText()` / `ShrunkFont()` |
| 字体 | `AddFontResourceExW(FR_PRIVATE\|FR_NOT_ENUM)` + `PrivateFontCollection::AddFontFile`，只用包内 `fonts/`，不写系统目录、不需要管理员；缺失时回退雅黑 | `RegisterPrivateFont()` |

右上角胶囊会显示当前实际百分比与 DPI 值（例如 `v1.0.1 · x64 · 150% (144 dpi)`），
用户随时能确认程序有没有正确识别缩放。

**多分辨率取证**（不弹窗、不改系统设置，走同一套渲染代码）：

```bat
:: 包根目录里的「生成多分辨率截图.bat」双击即可
FreeHomework.exe --screenshot out.png --dpi 144 --screen 2560x1440
```

`--dpi` 指定缩放（96/120/144/168/192/240 = 100%/125%/150%/175%/200%/250%），
`--screen WxH` 指定"假装屏幕工作区这么大"，程序用与真实启动完全相同的尺寸公式算窗口大小。
每张图旁边会生成同名 `.txt`，写着实际出图尺寸与 DPI，避免"图多大"靠猜。

能做的事：选 PDF（按钮或拖拽进窗口）、选输出根目录、填随机种子、填 base_url/model/API key、
看 5 步进度条与实时日志（滚轮翻历史）、`打开产物目录`、`停止`。
key 输入框默认显示为圆点，右侧 `显示` 按钮可临时明文。

### 13.4 key 处理（硬约束）

1. **不编进 exe**：`FreeHomework.exe` 里没有任何 key 字面量，也没有读 key 的编译期常量。
2. **不写进仓库/产物**：仓库 `.gitignore` 已排除 `config.local.json` / `.env` / `*.key`；
   构建脚本第 3 步显式 `rm` 掉打包目录里的私有配置。
3. **存哪里**：界面输入后 `CryptProtectData`（Windows DPAPI，当前用户作用域）加密写入
   `%APPDATA%\FreeHomework\key.bin`。换 Windows 账户或换机器都解不开。
4. **怎么用**：只在启动子进程时通过**环境变量** `HOMEWORK_LLM_API_KEY` 传给 Python，
   子进程环境块用完 `SecureZeroMemory` 抹掉；不落明文文件、不进日志。
5. **自检**：`python3 tools/scan_for_secrets.py` —— 把环境变量/`~/.bashrc` 里的真实 key
   当查找串，对整个仓库（含 `dist/` 的 exe 与 zip）做二进制精确子串搜索，要求 0 命中。

### 13.5 Windows 侧没有任何 bash / poppler 依赖

原流程用 `pdftoppm` / `pdftotext`（poppler-utils），Windows 用户机器上不可能有。
新增 `src/pdfio.py` 做双后端：

| 后端 | 何时使用 | 说明 |
|---|---|---|
| poppler（`pdftotext`/`pdftoppm`） | Linux 上有就用 | 保持原有行为一字不变 |
| PyMuPDF | 没有 poppler 时（Windows 绿色包） | `page.get_text("words")` 与 `pdftotext -bbox-layout` 同为 pt、左上角原点坐标系 |

两种后端在 `sample.pdf` 上产出的 `layout.json` **完全一致**（60 个题号、bbox 逐个相同、
`num_left` 相同），所以贴图位置不会因平台漂移。`FH_PDF_BACKEND=pymupdf` 可强制指定后端。

### 13.6 与命令行版的关系

`run.sh` 保留不变（Linux/macOS 继续用它）。Windows GUI 走的是 `tools/gui_run.py`，
5 个步骤与 `run.sh` 一一对应，区别只有：

1. 用 `src/pdfio.py` 渲染，不再调 `pdftoppm`；
2. `layout.json` / `answer.json` 写进**本次输出目录**，不再污染程序目录；
3. 向 GUI 输出结构化的 `@@STEP|@@PROGRESS|@@DONE|@@ERROR` 行。

日期目录规则完全相同：`out/<YYYY-MM-DD_HHMM>/`，同一分钟第二次运行自动加 `-2` 后缀，
所以历史产物永远不会混在一起。

### 13.7 可以单独跑的辅助脚本

```bash
python3 tools/gui_run.py --pdf 卷子.pdf --out-root ./out --seed 2026     # 完整流程（GUI 用的就是它）
python3 tools/render_pages.py 卷子.pdf pages 400                        # 只渲染页面
python3 tools/mock_llm_server.py --port 8791                           # 假 LLM（测试不烧 token）
python3 tools/scan_for_secrets.py                                      # key 泄漏自检
```

---

## 14. 用自己的手写体（GUI 内置拆字）

程序里已经内置了"按 alpha 通道确定性拆字"，用户不需要命令行、不需要装 Python：
主界面右下角 **「手写体 / 字形素材…」** 进面板，选自己的透明底 PNG，点「拆分并应用」就行。

![手写体页（真机 2560×1440 @150%，已导入用户 E/F）](docs/windows/glyph_2_imported.png)

### 14.1 算法：与命令行版完全同一套代码

拆字逻辑只有一份，放在 `src/glyphcut.py`，`tools/build_glyphs_alpha.py`（命令行）
和 `tools/glyphs_gui.py`（GUI 后端）都是它的薄壳。逐条保持原实现，没有任何"为了用户素材好过而放松"：

| 步骤 | 做的事 | 不做什么 |
|---|---|---|
| 前景 | `alpha > 16` | 不二值化彩色通道 |
| 连通域 | 8 连通标记（等价 `ndimage.label(ones((3,3)))`） | 不腐蚀、不膨胀、不开闭运算 |
| 归组 | x 重叠 ≥ 较窄者 30% 且竖向间隙 ≤ `0.65 × 连通域高度中位数` | **不删任何"像横线"的片段**（上一版削掉上横就是这个原因） |
| 裁剪 | **直接从原图 RGBA 数组切** | 不重画、不改 alpha、不缩放 |
| 粘连 | 过高按行投影谷值切、过宽按列投影谷值切；切不开 → 整块剔除并进报告 | 不猜、不硬切 |
| 横杠校验 | 只有**声明过**的字符（内置 E/F）才要求 3/2 条横杠并落到上/中(/下)区间；任意其它字符走"自适应"：横杠数 ≥ 2× 中位即判双影/重叠 | 不用"这是哪个字"来决定规则（不做识图/字库推断） |
| 双影检测 | 横杠数 ≥ 2×期望 → 判双影/重叠，剔除 | — |
| 入库后复核 | `verify_dir()` 重新从 PNG 算一遍（不看构建期结论） | — |

**没有 scipy**：连通域用行游程 + 并查集实现，峰值检测用等价的"严格局部极大 + 平台取中点 +
prominence = peak − max(左基, 右基)"。

等价性实测（真实素材 `A/C/D/E/F.png`，旧 scipy 版 vs 新 numpy 版）：

```
$ diff -rq /tmp/gcap_old/E /tmp/gcap_new/E
（仅差 _contact.png —— 那是旧 CLI 额外生成的总览图，不是字形）
$ md5sum 两个目录里的 E_01..E_61.png 与 meta.json / report.json  → 全部逐字节相同
E: 连通域 132(+1) → 归组 59 → 拆分 10 → 候选 69 → 通过 61 / 剔除 8
F: 连通域  79(+0) → 归组 32 → 拆分  7 → 候选 39 → 通过 33 / 剔除 6
```

### 14.2 用户字形存在哪

| 内容 | 位置 | 说明 |
|---|---|---|
| 拆出的字形 | `%APPDATA%\FreeHomework\glyphs\<目录>\<字符>_NN.png` | RGBA，直接来自用户原图 |
| 每字母报告 | 同目录 `meta.json` / `report.json` | 含源图坐标、横杠数、剔除原因 |
| 上次运行摘要 | `%APPDATA%\FreeHomework\glyphs_last_run.txt` | 给界面读的纯文本 |
| **不进** | exe / 仓库 / 产物输出目录 | 用户素材不会被塞进 exe 或 out/ |

**目录名是"字符的编码"**（`src/glyphs.py::dir_name_for`）：`A`~`Z` 原样，其余字符一律写成
`x<4 位十六进制>`（`a → x0061`、`7 → x0037`、`中 → x4E2D`、`Ω → x03A9`）。
原因很硬：**Windows 文件系统不区分大小写**，用户的小写 `a` 会和内置的 `A` 落到同一个目录，
导入时会把内置 68 张 A 整个覆盖掉（真机实测踩到：贴图报 `字形库 .../A 是空的`）。
编码后 `A` 与 `x0061` 是两个不同目录，可以共存。老版本直接用小写/汉字当目录名的写法仍被识别（向后兼容）。

重启程序仍然生效（读的是同一目录）。点 **「恢复内置默认」** 会删掉 `%APPDATA%\FreeHomework\glyphs`，
回到包内 `app/Answer/`。

### 14.3 与主流程的接法

`tools/gui_run.py` 在贴图前调 `resolve_glyph_root()`：

- 用户目录里没有任何字母 → 用包内 `app/Answer/`；
- 有 → 在 `%APPDATA%\FreeHomework\glyphs_merged` 里做一份"**用户覆盖 + 内置补齐**"的合并集
  （用户只换了 E/F 也能跑，其它字母继续用内置的），日志里会打印
  `[字形] 使用：用户自定义字形（E、F）+ 内置补齐 → …\glyphs_merged`。

**什么才算不合格**（v1.0.3 起，只有两条硬失败，逐字符判断）：

1. 这个字符 **0 个**候选通过像素校验（一个都没切出来）；
2. 复核（重新从入库 PNG 算横杠/宽高）**有失败项** —— 说明切出来的块本身结构不对。

**数量不再是拒绝理由**：只拆出 2 个、1 个也能用，界面会用黄字提示
`⚠ a：只有 2 个样本，贴图时会重复用这几个字形`，但照常安装。
这条改动的理由：以前"少于 3 个就整批回滚"会让任意字符（尤其只有一两个样本的中文）永远装不上，
与"任意字符都能拆"直接冲突。

**部分成功也照装**：一批里某个字符硬失败，其余字符照常安装，退出码 1、面板显示 `PART`（琥珀色），
消息里同时列出"已应用"和"未应用（保留原默认）"。全部失败才退出码 2、`FAIL`。

### 14.4 命令行等价操作

**字符身份只取自文件名，不需要括号**：文件名本身就是那个字 ——
`E.png` → 字符 E、`拆.png` → 字符「拆」、`7.png` → 字符「7」、`中.png` → 字符「中」、`Ω.png` → 字符 Ω。

兼容写法（只为旧素材，不是要求）：`(E).png`、`（拆）.png`（半角/全角括号都认）、
`试卷(拆).png`、`IMG_001(7).png`。Windows 副本后缀会自动剥掉：`E (1).png` / `E(2).png` /
`拆 - 副本.png` → `E` / `E` / `拆`。

文件名看不出是哪个字的（`微信图片_20251206.png`、`scan_01.png`）会被列出并跳过，
程序**不会**去"看图猜这是什么字"。这时两条路：改文件名，或用 `--letter`（界面上的「字符」框）指定。

```bash
# 导入：文件名就是字符
python3 tools/glyphs_gui.py --src E.png --src F.png
python3 tools/glyphs_gui.py --src 拍照.png --letter 拆     # 文件名看不出时显式指定
python3 tools/glyphs_gui.py --status        # 现在用的是哪套
python3 tools/glyphs_gui.py --restore       # 回到内置默认
```

`glyphs_gui.py` 的摘要文件是 `|` 分隔的纯文本，GUI 直接按行解析，不需要 JSON 解析器。

### 14.5 零 LLM

整套拆字只有 `numpy` 与 `Pillow` 的像素运算，**一次模型调用都没有**。
`--skip-llm` 复跑仍然 0 次调用；A~D 的逐页 md5 与未装用户字形时完全一致（实测见报告）。

### 14.6 真机实测记录（Windows 11 build 26100）

| 步骤 | 结果 |
|---|---|
| 恢复默认 → 面板 | `glyphs` 目录不存在，面板显示"没有被剔除的块" |
| 导入 `E.png` `F.png` | `E：连通域 132(+1) → 归组 59 → 拆分 10 → 候选 69 → 通过 61 / 剔除 8`；`F：79(+0) → 32 → 7 → 39 → 通过 33 / 剔除 6`；两者复核 61/61、33/33 全过 |
| 面板显示 | G2 缩略图网格计数 `1-30 / 94`；G3 列出 14 条红色剔除条目（源图坐标 + 原因），底部 `已应用：E×61、F×33` / `当前生效：E×61、F×33` |
| 恢复默认 | 一次点击后 `glyphs` 目录消失，面板与导入前**逐字节相同的截图**（66163 B） |
| 面板截图 | `docs/windows/glyph_1_default.png`（66163 B）、`glyph_2_imported.png`（184059 B）、`glyph_3_restored.png`（66163 B） |
| 用户字形跑完整流程 | `--skip-llm`，1 秒，产物 `out/2026-12-06_1321/`，6 页 + `homework-filled.pdf` + `verification.json`，`exit=0` |
| A~D 逐页 md5 | 装用户字形 / 恢复默认 / 基线 三次运行**逐页完全相同**（`b37e8e48… fa0496…`） |

剔除清单样例行（真机面板上原样显示）：

```
E  [975,58,1071,183]    横杠不足：E 需要 3 条，实测 2 条（span=2 peak=2）
E  [1583,478,1744,596]  宽度 161 > 1.8×中位 75，疑似两字并排且切不开
F  [998,582,1097,759]   横杠 4 条 ≥ 2×2，疑似双影/两字重叠
F  [1317,540,1424,995]  高度 455 > 1.75×中位 195，疑似两字粘连且切不开
```

## 15. v1.0.3：任意字符、布局自检、清晰度取证

这一节只讲"怎么证明"，因为界面好不好看不是靠截图说的，而是靠**可复现的数字**。

### 15.1 任意字符：字符身份只在文件名里

| 环节 | 代码位置 | 规则 |
|---|---|---|
| 从文件名取字符 | `src/glyphcut.py::char_from_filename` | 文件名本身就是那个字（`拆.png` → `拆`）；兼容 `(拆).png`/`（拆）.png`/`试卷(拆).png`；自动剥 ` (1)`/`- 副本` 后缀；读不出返回 `None` |
| 字符合法性 | `src/glyphcut.py::normalize_char` | 只挡文件系统非法字符 ` \ / : * ? " < > | .`，**没有字符白名单**，不转大小写（`a` 与 `A` 是两个字形） |
| 不合规清单 | `tools/glyphs_gui.py`（`nonconform`）+ `windows/FreeHomework.cpp::LoadGlyphSummary` | 跳过并逐条打印/显示，不猜、不降级 |
| 目录编码 | `src/glyphs.py::dir_name_for` | `A~Z` 原样，其余 `x<hex4>`（避开 Windows 大小写不敏感） |
| 结构校验 | `src/glyphcut.py::verify_dir` | 只判"这块切得好不好"：横杠数/位置、宽高离群、粘连未分开 |

`git grep -n "VALID_LETTERS\|isupper()\|tesseract\|OCR" src tools windows` 现在只会命中注释与"本工具不做 OCR"的说明，
没有一条代码路径会根据图像内容去判断"这是哪个字"。

文件名看不出是哪个字的文件会被列出来（真机 stdout 原样，故意放了一个截图名）：

```
[跳过] 1 个文件名看不出是哪个字（同名规则：文件名就是那个字（E.png / 7.png / 拆.png），括号写法也认但不要求）：
    微信图片_20251206.png  —— 文件名看不出是哪个字
```

界面上对应的状态提示是可执行的，不是甩规则：

```
这些图的文件名看不出是哪个字（清单在下方）。把文件名改成那个字（E.png / 拆.png / 7.png），
或在「字符」框里填上它再点「拆分并应用」。
```

### 15.2 布局：用"文字矩形"判有没有压字（不是看图）

`FreeHomework.exe --dump-layout <txt>` 会在绘制时把**每一项文字的矩形、实测宽高、对齐方式**写下来
（`DrawText()` 里记录，不开开关时零开销）。`tools/check_layout_dump.py` 再按对齐方式换算成"墨迹框"，
统计：越界（实测 > 框）、被省略号截断、**两块文字墨迹相交**、同列最小行间隙。

真机 12 个场景全部 `越界 0 / 截断 0 / 压字 0`：

| 场景 | 客户区 | 文字项 | 结果 |
|---|---|---|---|
| 1920×1080 @100% | 1888×1016 | 28 | 0 / 0 / 0，最小行间隙 2px |
| 2560×1440 @150% | 2512×1344 | 28 | 0 / 0 / 0，2px |
| 3840×2160 @200% | 3776×2032 | 28 | 0 / 0 / 0，4px |
| 3840×2160 @250% | 3760×2000 | 28 | 0 / 0 / 0，4px |
| 最小窗口（请求 748×666） | 748×676（夹到下限） | 28 | 0 / 0 / 0，1px |
| 最小窗口（请求 640×600） | 748×676（夹到下限） | 28 | 0 / 0 / 0，1px |
| 长路径 `--fill-longpath` @150% | 2512×1344 | 28 | 0 / 0 / 0，2px |
| 字形页 @150% | 2512×1344 | 45 | 0 / 0 / 0，2px |
| 字形页 最小窗口 | 748×676 | 35 | 0 / 0 / 0，4px |
| 字形页 @250% | 3760×2000 | 45 | 0 / 0 / 0，4px |
| 250% 下强行要 900×700 | 1870×1690（夹到下限） | 17 | 0 / 0 / 0，1px |
| 字形页（导入 6 个字符后） | 2512×1344 | 44 | 0 / 0 / 0，2px |

修复前后对比（同一台真机、同一参数、只用数据说话）：

![字形页最小窗口：修复前溢出 / 修复后不压](docs/windows/compare/glyph_min_before_after.png)

![主界面最小窗口：key 提示压在输入框上 / 修复后移开](docs/windows/compare/main_min_before_after.png)

两个被修掉的真实缺陷（都是 `--dump-layout` 量出来的，不是"看起来还行"）：

1. **G2 缩略图网格写死 6 列**：紧凑版卡片变窄后 6×74px 溢出到右侧 G3 文字区
   → 748×676 下 `重叠 3 处 / 截断 2 处`。改为 `cols = max(1, (cardW-36)/74)` 后 `0 / 0`。
2. **key 提示按卡片底对齐**：紧凑版卡片矮，提示落进 `sk-...` 输入框
   → `重叠 2 处`（"sk-..." × 提示、"显示" × 提示）。改为挂在输入框下方、按剩余高度算行数后 `0`。

**最小窗口尺寸说明**：逻辑下限 748×666，但按实测行高算出来是 **748×676**；
`--size` 给更小的值会被夹到下限（截图 `.txt` 里记 `clamped=1`），因为真实窗口本来就拖不到那么大——不是"截图画小了"。

### 15.3 清晰度：逐层排查，每一层都有数字

| 层 | 怎么查 | 真机实测 |
|---|---|---|
| manifest 有没有进 exe | 二进制里搜 `dpiAwareness` / `permonitorv2` / `longPathAware` | 都命中（`.rsrc` 里 2/2/2 次） |
| DPI 感知是否真生效 | 2560×1440 @150% 时客户区实际像素 | **2512×1344**（= 2560−48 × 1440−96）。如果没生效，系统会给一个 1707×960 的虚拟桌面再拉伸，绝不可能拿到这个数 |
| 系统兼容缩放 | `FontSmoothing=2 / FontSmoothingType=2`（ClearType 开） | 读注册表实测 |
| 字体创建 | `--dump-args` 打印实际字号 | `font_h1_px=39 / body=20 / mono_sm=17` —— **全是整数**（v1.0.3 把 `logical*dpi/96` 改成 `round()`，非整数字号会让字形落进亚像素格） |
| 抗锯齿方式 | 子像素彩边占比（`dev≥20` 占笔画邻居的比例） | **0.41~0.49** —— 有彩边 = ClearType 子像素在跑，不是灰阶糊 |
| 画布像素比 | 源码：32bpp DIB、无 `ScaleTransform`、`TextRenderingHintClearTypeGridFit` | 24bpp 会直接关掉 ClearType（v1.0.1 已改） |
| 像素偏移模式 A/B | `--pxmode 0/1/2` 三档同参数实测 | `Half` 1.115px / `None` 1.236px / `HQ` 1.115px → **保留 Half**（更好） |
| 文字原点整像素 | `--snap 0/1` 对比 | 无差异（矩形原点本来就是整数），默认仍开启 |

清晰度指标（`tools/measure_text_crisp.py`）：亮度过渡宽度 **1.11~1.30 px**（1.0 = 一个像素走完），
边缘梯度 p99 **116.5~117 / 255**，中间调占比 **0.25~0.26**。三条都指向"原生像素级渲染"，
不存在"画小再放大"的糊。

![150% 缩放下标题与正文的 3× 最近邻放大（含实测值）](docs/windows/compare/crisp_zoom_150pct.png)

![最小窗口小字号档的 3× 放大](docs/windows/compare/crisp_zoom_min.png)

### 15.4 自检工具（都在 `tools/`，可复跑）

| 脚本 | 作用 |
|---|---|
| `tools/check_layout_dump.py` | 读 `--dump-layout` 的文本，算越界/截断/压字/最小行间隙；有问题退出码 1 |
| `tools/measure_text_crisp.py` | 对 PNG 做纯 numpy 统计：过渡宽度、边缘梯度、中间调占比、ClearType 彩边占比 |
| `tools/make_crisp_zoom.py` | 把截图局部最近邻放大，并把上面这些实测值标在图上 |
| `tools/make_compare_images.py` | 拼"修前/修后"对比图（补边不缩放，避免改动像素） |
| `tools/make_sample_sheet.py` | 生成任意字符的测试素材表（透明底 RGBA，可复现） |
| `tools/analyze_sharpness.py` | 早期版本（指标定义有误，保留作参照，结论以上面那个为准） |

### 15.5 最新交付物（v1.0.6）

直接下载（不用自己编译）：

- Release 页面：https://github.com/alsunmengy/Free-Homework/releases/latest
- 或 `git clone` 后用包内 `tools/build_windows.sh` 自己构建（见第 13 节）

| 文件 | 大小 | MD5 |
|---|---|---|
| `FreeHomework-Windows-x64.zip` | 80,164,713 B（解压后 196,054,250 B / 1,602 个文件） | `529b0eb03b5d84a760a6b0b815bf0c74` |
| `FreeHomework.exe` | 985,313 B | `6a82dfe23d61a7c6fbb79ee01567f8d8` |

（v1.0.3 的旧交付：exe 976,889 B / `0111adc6…`，zip 80,149,418 B / `f9bc5f4f…`；
其后 v1.0.4 修字号与缩放、v1.0.5 修标签对齐、v1.0.6 放开文件名规则，各版本都能 `git checkout v1.0.x` 拿到源码。）

包内：`FreeHomework.exe`（原生 Win32+GDI+，PE32+ x64，~0.96 MB）、`runtime\`（Python 3.11 embeddable）、
`app\`（`src/`、`tools/`、`prompts/`、`Answer/`）、`fonts\`（霞鹜文楷，程序私有加载，不装进系统）、
`out\`（默认产物根）、`README-Windows.txt`、`生成多分辨率截图.bat`。

### 15.6 v1.0.5：标签与框内文字对齐（"字对不齐有偏移"）

问题现象：标签「试卷 PDF / 输出目录 / 随机种子」比输入框里的文字**偏左 12px**，
而且标签的 y 是写死的（30/115/196），实测行高一变就压到卡片标题上。

根因（两处，都在代码里）：

| 问题 | 错误写法 | 位置 |
|---|---|---|
| 水平差 12px | 标签 x = `card.x + innerPad`，框内文字 x = `fr.x + PX(12)` —— 两个不同源 | `Paint()` 卡 A / 卡 C |
| 垂直错位 | 标签 y 写死 `card.y + PX(30/115/196)`，而输入框 y 由 `g_rowA[]`（实测行高）算 | 同上 |
| 卡片高度写死 | `cardAh = 250`，但三行实测需要 306 → 第三行贴到卡片底边 | `MakeMetrics()` |

修法：

1. 新增常量 `FIELD_INSET = 12`，框内文字与标签**共用**它；
2. 标签矩形改由 `Layout()` 算（`g_lblA[] / g_lblC[]`），Paint 直接取用，两边不再各算一套；
3. 卡片高度改由实测行高推：`headH(46) + 3×(lblH + lblGap + fieldH) + 2×rowGap + 底部留白`，
   存 `g_cardAhPx / g_cardChPx`，Layout 与 Paint 用同一个值；
4. 字形页 G1 卡同样统一成 `Glyph*Y()` 一组函数（Layout 摆控件、Paint 画标签都调它）。

验证（脚本，不是看图）：

- `--dump-layout` 新增 `role` 列（1=标签，2=框内文字），`tools/check_layout_dump.py`
  直接比对"标签墨迹左边界 vs 框内文字墨迹左边界"，差 >1px 就报。真机 8 个场景（100/150/200/250%、
  最小窗口 774×740、长路径、字形页、字形页最小）**全部 0 处不齐、0 压字**。
- `tools/check_label_align.py` 更进一步：在真机截图上按阈值扫描墨迹左边界，
  100% / 150% / 最小窗口各 6 对标签全部对齐，差 0~2px（1~2px 是字形自带的左侧留白，
  布局矩形本身完全相同）。

| 场景 | 标签↔框内文字 左边界差 | 文字互相压住 |
|---|---|---|
| 1920×1080 @100% | 0 处不齐（像素差 0/0/0/-1/1/1） | 0 |
| 2560×1440 @150% | 0 处不齐 | 0 |
| 3840×2160 @200% | 0 处不齐 | 0 |
| 3840×2160 @250% | 0 处不齐 | 0 |
| 最小窗口 774×740 | 0 处不齐 | 0 |
| 长路径 @150% | 0 处不齐 | 0（长路径按设计省略号截断） |
| 字形页 @150% | 0 处不齐 | 0 |
| 字形页 最小窗口 | 0 处不齐 | 0 |

### 15.7 v1.0.6：文件名规则彻底放开（不再要求括号）

v1.0.4 起功能就认 `E.png` 了，但界面和日志里还留着 7 处 **"文件名必须是 (字).png"** 的旧文案，
用户看到红字自然以为仍强制带括号。这版把文案和逻辑一起收拾干净。

**现在的规则（只读文件名，不猜内容）**：

| 文件名 | 认成 | 说明 |
|---|---|---|
| `E.png` / `7.png` / `拆.png` / `中.png` / `Ω.png` | 该字符 | **主用法**，不需要任何括号 |
| `(E).png` / `（拆）.png` | 该字符 | 兼容旧写法，半角/全角括号都认 |
| `试卷(拆).png` / `IMG_001(7).png` | 括号里那个字 | 文件名里夹一对标注 |
| `E (1).png` / `E(2).png` / `拆 - 副本.png` | `E` / `E` / `拆` | 自动剥掉 Windows 副本后缀 |
| `微信图片_20251206.png` / `scan_01.png` | **跳过并列出** | 看不出是哪个字，绝不猜 |

代码位置：`src/glyphcut.py::char_from_filename`（+ `_char_from_stem`、`_COPY_SUFFIX_RE`、`_ONE_CHAR_COPY_RE`）。

**文案改了什么**（全部改成"可执行的两条路"，不再甩命名规则）：

| 位置 | 旧 | 新 |
|---|---|---|
| `tools/glyphs_gui.py` 全部跳过时 | 没有一个文件符合 (字).png 规则，全部跳过… | 这些图的文件名看不出是哪个字（清单在下方）。把文件名改成那个字（E.png / 拆.png / 7.png），或在「字符」框里填上它再点「拆分并应用」。 |
| 同上，逐条跳过 | 文件名不合规则（要 (字).png） | 文件名看不出是哪个字 |
| 界面 G1 空态 | …文件名必须是 (字).png，例如 (拆).png | …文件名就是那个字，如 E.png / 拆.png |
| 界面 G3 标题 | 不合 (字).png 规则的文件（已跳过） | 文件名看不出是哪个字（已跳过，可在「字符」框填空） |
| 字形页副标题 | 字符身份只取自文件名：… | 文件名就是那个字（E.png / 7.png / 拆.png），不用加括号 |
| 包内 README-Windows.txt | ★ 必须叫 (字).png | ★ 文件名就是那个字，**不用加括号** |

**同时修掉一个会崩的缺陷**：同一个字符有多张素材时（`E.png` + `E (1).png`），
以前每个源都往同一个 staging 目录拆，而 `cut_sheet()` 会先清空目录 —— 第二个源把第一个清掉，
安装阶段就 `FileNotFoundError`。现在按字符分组、每个源拆到独立临时目录，再按编号顺序合并
（`tools/glyphs_gui.py` 的 `groups` / `parts_dir` / `natkey`）。

真机验证（Windows 11 build 26100，包内 `runtime\python.exe`）：

```
[跳过] 1 个文件名看不出是哪个字：
    微信图片_20251206.png  —— 文件名看不出是哪个字
[拆字] E.png → E（第 1/2 张）   连通域 4 → 归组 4 → 通过 4 / 剔除 0
[拆字] E (1).png → E（第 2/2 张） 连通域 2 → 归组 2 → 通过 2 / 剔除 0
      合并 2 张 → 6 个字；复核 6/6
[拆字] f.png → f  合并 1 张 → 2 个字
[拆字] 7.png → 7  合并 1 张 → 3 个字
[拆字] 中.png → 中 合并 1 张 → 2 个字
[完成] 已应用：E×6、f×2、7×3、中×2；1 个文件名看不出是哪个字，已跳过
退出码=0
```

全部认不出时的提示（就是上一版用户截图那个红条，现在换成这个）：

```
这些图的文件名看不出是哪个字（清单在下方）。把文件名改成那个字（E.png / 拆.png / 7.png），
或在「字符」框里填上它再点「拆分并应用」。
```

布局回归：100% / 150% / 最小窗口 774×740 / 字形页 四场景
越界 0、截断 0、文字压住 0、标签↔框内文字左边界不齐 0。A~D 逐页 md5 与基线逐字节一致。

## 16. v1.3.1：界面改用 PySide6（回弹动画 / 小米加载 / 字符偏移菜单 / 彩纸礼花）

界面层整体重写为 PySide6（Qt6）：`windows/pyside/{main.py,effects.py,backend.py}` → 打包进 `app/ui/`。
业务代码（`src/`、`tools/`）一行没改，界面通过 `tools/gui_run.py` / `tools/glyphs_gui.py` 走原有流程。

### 16.1 形态

| 文件 | 说明 |
|---|---|
| `FreeHomework.exe` | 674 KB 启动器（mingw 交叉编译），`CreateProcessW(runtime\pythonw.exe app\ui\main.py …)`，参数原样转发 |
| `runtime/` | Python 3.11 embeddable + PyMuPDF + Pillow + numpy + **PySide6-Essentials 6.8.1**（只剩 QtCore/QtGui/QtWidgets，47 MB） |
| `app/ui/` | 界面代码（main / effects / backend） |
| 整包 | 268 MB（zip 109 MB）——比 v1.0.6 的 196 MB 多出约 72 MB（Qt 运行时） |

构建：仍是 `./tools/build_windows.sh`（第 2 步多下 `PySide6-Essentials==6.8.1` + `shiboken6==6.8.1` 并裁剪，
第 5 步改成编译 `windows/launcher.cpp`）。构建机的 pip 可用 `~/.venvs/fh-build`（`FH_HOST_PYTHON` 可指定）。

### 16.2 界面与文案

- 主界面 `01 输入` / `02 进度与日志` / `03 API 设置` / `04 运行`、字形页 `G1 素材与字母` / `G2 拆出的字形` /
  `G3 剔除清单` 的文案、顺序、布局与原 C++ 版一致；右上角多了「答题位置…」和「字符偏移…」两个按钮（答题位置弹窗调兜底优先级，每题位置由模型在提示词里逐题给 anchor 自己决定），版本号 v1.3.1。
- 视觉：同一套色值（`#0b0b0c` 底、卡片渐变、1px `rgba(250,250,250,.09)` 描边、16px 圆角）、霞鹜文楷字体；
  API KEY 的「显示」按钮叠在输入框右端内侧。
- 「界面 100%」胶囊仍可点击循环 100→125→150→175→200%，改完重建界面并保留字段/日志/进度。
- 内容默认不显示：`AppWindow` 构造/初始化失败时不 `show()`，只弹一条错误提示（脚本出错或没执行时界面内容不可见）。

![v1.3.1 主界面](docs/windows/ui-v1.3.1-main.png)

![v1.3.1 字形页](docs/windows/ui-v1.3.1-glyphs.png)

![v1.3.1 字符偏移菜单](docs/windows/ui-v1.3.1-offsets.png)

![v1.3.1 答题位置顺序](docs/windows/ui-v1.3.1-anchor.png)

### 16.3 动效（`windows/pyside/effects.py`）

| 项 | 实现 |
|---|---|
| 界面打开/关闭（主↔字形页、弹出菜单） | 阻尼弹簧解析解采样（`spring_value`，stiffness 200 / damping 16），`FxPage` 用子控件快照做「缩放 0.94→1 + 上移 14px + 淡入」；退出反向。对话框按窗口几何从 92% 弹簧放大到 100% |
| 等待加载 | `MiLoader`：22px 圆球（细边 + 内发光）+ 一个 2.6px 的点沿 1.05s 一圈绕行，运行时出现在进度卡片「等待开始/步骤文字」旁 |
| 减少动态 | `reduced_motion()` 读 `SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION)`（可用 `FH_REDUCE_MOTION=1` 覆盖）；开启时跳过页面动画、弹窗动画，**彩纸什么都不画**（不建层、不播动画） |

### 16.4 弹出式「字符偏移」菜单

- 字符列表（读盘扫描 `Answer/` + `%APPDATA%\FreeHomework\glyphs`，用户覆盖内置；只认 `<字符>_<数字>.png`，
  不会把 `_contact.png` 这类合并大图当成单字）→ 右侧实时预览（白纸 + 稿线 + 虚线格 + 当前字符字形 PNG）。
- 预览里上下左右各放一个别的字做参照（淡一点、小一号、不跟着偏移），一眼能看出当前字偏了多少。
- 两个轴各一行：**左右**与**上下**，每行 **QSpinBox 输入框 + QSlider 滑块**，范围 −80..+80、默认居中 0；
  左右：负数=左、正数=右；上下：负数=上、正数=下。
- 落盘：`%APPDATA%\FreeHomework\glyph_offsets.json`，形如 `{"A":{"x":20,"y":-10}}`；
  旧的四方向格式 `{"up":..,"down":..,"left":..,"right":..}` 读入时自动归一（`x=right-left`、`y=down-up`）。
- 生效：`tools/compose.py --glyph-offsets <json>`（`gui_run.py` 自动传入；不传则在文件存在时默认读同一路径）。
  `src/compose.py::glyph_offset_for` 直接取 `x`/`y`（兼容旧格式），贴图坐标直接加，
  并写进 `placement.json` 每条贴纸的 `dx`/`dy`（默认 0，位置与旧版逐字节一致）。
  实测：`A{x:20,y:-10}` → 30 个 A 贴纸 x+20 y-10，`B{x:-8,y:5}` → x-8 y+5，其余不动，0 条偏差。
- 界面缩放（右上角胶囊）会把窗口按比例一起放大；屏幕放不下就拒绝并提示（同原 C++），
  重建界面时旧的中心控件会先摘掉删除，不会叠出两层。动画期间页面快照是透明底的（不闪白背景）。

#### 16.4.1 答题位置：模型按【行,列】坐标逐题自己决定（写进提示词）

- `prompts/answer_prompt.md` 里约定：模型为每道题在返回记录的 `anchor` 字段填一个**【行,列】坐标**（如 `[4, 2]`），
  坐标只能从 user message 发来的「每题可用答题位置」清单里原样选；判断不了时填 `"位置待确认"`。
  v1.3.1 起并入用户给的完整规则：通用规则 6 条（题号只是定位标记、禁止题号前、先判断题型再判断位置、
  原文横线/括号/方框/表格才是答题位置、多位置按从左到右从上到下编号、无法判断输出【位置待确认】）、
  语文/数学/物理/化学/生物/历史/地理/政治 8 科细则、最终判定 4 条。
- 行列编号（`src/pdf_layout.py::_page_grid`）：整页文本层按 y 聚成行（从上到下 1..N），行内按 x 排词（左到右 1..M）；
  每个检测到的位置带 `loc: [行,列]` 写进 `layout.json` 的 `anchors`（列表，每项 `{loc, kind, rect}`）。
  检测的 kind：`answer_area` 答题区框 / `brackets` 括号 / `underline` 横线 / **`number_before` 题号前**（题号左侧留白，兜底位置）。
- `tools/generate_answers.py` 的 user message 里多一段「每题可用答题位置」：
  `- p1-1 → [1,2] 括号`、`- p1-1 → [1,1] 题号前`（坐标 + 中文提示），由 `layout.json` 的 `anchors` 生成。
- `answers.py::normalize_anchor`：解析 `[4,2]` / `"4,2"` / `"第4行第2列"` / `{"row":4,"col":2}` 等写法，
  必须是本题候选坐标之一，否则记 warning 并忽略；`"位置待确认"` 原样保留；兼容旧版语义名 → 映射到对应 kind 坐标。
- `src/compose.py`：**优先用 `answer.json` 里的坐标找 `anchors` 里对应位置**；没给/坐标无效/待确认才退回
  「答题位置…」弹窗里设的兜底优先级（默认 答题区→括号→横线→题号前，兜底题号前）。
  `number_before` 的贴法：回到原先的题号左侧逻辑（右对齐到 num_left - RIGHT_GAP_PX、底对齐题号 bbox 底部，多字母左→右排），不会压到题号后面的题干文字。
- 「答题位置…」弹窗：4 项为 答题区 / 括号 / 横线 / 题号前（旧配置里的 `after_number` 自动归一到 `number_before`）。
- 验证：合成试卷 layout 得到 `p1-1 [[1,2] brackets, [1,1] number_before]`、`p1-2 [[2,3] underline, …]`、
  `p1-3 [[4,1] answer_area, …]`、`p1-4 [[5,1] number_before]`；mock LLM 逐题返回坐标
  `[1,2] / [2,3] / [4,1] / [5,1]`，compose 贴出的 anchor 依次是 brackets/underline/answer_area/number_before，
  p1-4 贴纸贴在题号左侧（x + w ≤ num_left_px）；`"位置待确认"` 时走兜底优先级；
  `[99,99]` 记 warning 并忽略。

#### 16.4.2 字形目录名统一编码（Windows 大小写冲突）

- 仓库/包内 `Answer/` 的 48 个字符目录此前直接用了原名（`a/` 与 `A/`、`b/` 与 `B/`… 共 11 组），
  在 Linux 可以共存，但 Windows 文件系统不区分大小写，解压/导入时同名互相覆盖，字形库会坏。
- 现已全部按 `dir_name_for` 的规则改名：`A~Z` 保留原样，其余 `a→x0061`、`0→x0030`、`%→x0025`（共 37 个目录），
  目录内 `a_01.png` 这类文件名不变（扫描按 `<字符>_<数字>.png` 识别）。改后 `Answer/` 下不再有任何
  忽略大小写后重名的目录，`src/glyphs.py::scan()` 的 48 字符 / 1118 字形计数与改名前一致。
- 用户目录 `%APPDATA%\FreeHomework\glyphs\` 原本就走 `dir_name_for`，无需改动。

### 16.5 彩纸礼花爆开（Confetti burst）

- 触发：主流程 `@@DONE`（图片转换成功、脚本执行完毕）且 `code==0` 后，从进度条上方喷出。
- 参数：`duration=1600ms`、`spread=70°`、`power=700px/s`、`fall=260px`、`count=36`，上限 300 片。
- 结构：**每片彩纸是一个独立对象** `ConfettiPiece`，各自有一个 `QVariantAnimation`（1600ms 线性 0..1），
  21 个关键帧由物理公式算好：`x(t)=vx·t`、`y(t)=vy·t+½g·t²`，`g=2(fall−vy·T)/T²` 使飞完正好落点下方 260px；
  `speed∈[0.6,1]×power`，方向在正上方 ±35°；转角 ±(360..1080)°；前 70% 不透明、后 30% 线性淡出。
- 飞完一整层 `hide()` 并清空；`prefers-reduced-motion` / Windows 关闭动画时什么都不画。
- 可读性：`--dump-confetti <文件>` 导出 36×21 条 `KF|片号|offset|dx|dy|rot|alpha`（+ `PIECE|…` 初速参数），
  用来逐片核对关键帧（等价于网页参考实现的「每片动画都能被读到」）。

### 16.6 验证（本机 offscreen + wine 冒烟；Windows 真机未连上）

| 项 | 结果 |
|---|---|
| 本机 offscreen 截图 | `--screenshot` 主界面 1180×800、`--page glyphs`、`--open-offsets-menu` 三张均正常出图；文本截断扫描 0 命中 |
| 弹簧 / 减少动态 | `spring_value(t)` 过冲到 1.0x 再回落；`FH_REDUCE_MOTION=1` 时 `burst()` 返回 False、0 片、层不可见 |
| 彩纸生命周期 | 36 片，250ms 时全部已位移，1.8s 后 overlay 不可见、`live=0`；dump 793 行（756 条 KF） |
| 偏移菜单 | 48 字符按钮、改 spin/slider 实时更新 delta 与预览、160ms 后写盘、重开读取 |
| 主流程集成（本机） | 用 `sample.pdf` + `answer.json` 跑完 5 步：进度 100、状态「完成，产物已生成」、日志 158 行、触发 1 次彩纸 |
| 打包后 Windows 运行时（wine 9.0 冒烟） | PySide6 import + Qt 事件循环 OK；主界面/字形页/偏移菜单三张截图 1180×800 出图；包内 `gui_run.py --skip-llm` 跑完并 `@@DONE` |
| **Windows 真机（192.168.6.145）** | **未验证**：`No route to host`（机器离线，两次探测均不可达）。双击交互、DPI、DPAPI key 的真实 Windows 行为待真机补验 |
