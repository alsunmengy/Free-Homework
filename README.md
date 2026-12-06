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
├── Answer/                     # 手写字形库（数量与字母集合都运行时探测，代码里不写死）
│   ├── A/  A_01.png … A_68.png     （68 张）
│   ├── B/  B_01.png … B_58.png     （58 张）
│   ├── C/  C_01.png … C_65.png     （65 张）
│   ├── D/  D_01.png … D_63.png     （63 张）
│   ├── E/  E_01.png … E_61.png     （61 张，兜底字母：答案用到 E 才取用）
│   └── F/  F_01.png … F_33.png     （33 张，兜底字母：答案用到 F 才取用）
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

`Answer/A~D` 的图片是黑笔画 + 透明底的 RGBA PNG，命名必须是 `<大写字母>_<数字>.png`；
`_contact.png`、`meta.json`、小写 `a_1.png` 一律不计入（**严格区分大小写**）。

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
