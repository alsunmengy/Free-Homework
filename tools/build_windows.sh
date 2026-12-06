#!/usr/bin/env bash
# build_windows.sh —— 在 Linux 上交叉编译出 Windows 绿色包（FreeHomework-Windows-x64/）
#
# 用法：
#   ./tools/build_windows.sh              # 全自动（缺什么自动下载）
#   ./tools/build_windows.sh --no-cache   # 忽略下载缓存，重新拉
#
# 产物：
#   dist/FreeHomework-Windows-x64/        ← 整个目录拷给用户就行
#     FreeHomework.exe                    原生 GUI（mingw 交叉编译，PE32+）
#     runtime/                            内嵌 Python 3.11（用户机器不需要装 Python）
#     app/                                源码 + 提示词 + 字形库
#     fonts/                              霞鹜文楷（界面字体）
#     README-Windows.txt                  给用户的说明
#   dist/FreeHomework-Windows-x64.zip     同上的压缩包
#
# 依赖（构建机）：x86_64-w64-mingw32-g++ / windres、curl、unzip、python3（仅用于校验）
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
cd "$ROOT"

CACHE="${FH_CACHE:-$ROOT/build/windows-cache}"
DIST="$ROOT/dist/FreeHomework-Windows-x64"
PYVER="3.11.9"
PY_EMBED="python-$PYVER-embed-amd64.zip"
PY_MIRROR="${FH_PY_MIRROR:-https://mirrors.huaweicloud.com/python/$PYVER}"
PIP_INDEX="${FH_PIP_INDEX:-https://pypi.tuna.tsinghua.edu.cn/simple}"
# numpy 是拆字算法（src/glyphcut.py）的依赖；不带 scipy（用 numpy 实现等价算法，省 40MB）
PY_PKGS=("pymupdf==1.25.5" "pillow==13.0.0" "numpy==1.26.4")

log() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { printf '\033[31m[失败] %s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 0. 工具链检查
log "0/6 检查构建工具链"
command -v x86_64-w64-mingw32-g++ >/dev/null || die "缺 x86_64-w64-mingw32-g++（apt install mingw-w64）"
command -v x86_64-w64-mingw32-windres >/dev/null || die "缺 windres（apt install mingw-w64）"
command -v curl >/dev/null || die "缺 curl"
command -v unzip >/dev/null || die "缺 unzip"
echo "   mingw: $(x86_64-w64-mingw32-g++ --version | head -1)"

mkdir -p "$CACHE" "$ROOT/dist"

# ---------------------------------------------------------------- 1. Python 运行时
log "1/6 准备内嵌 Python 运行时（$PYVER amd64）"
if [[ ! -f "$CACHE/$PY_EMBED" ]]; then
  echo "   下载 $PY_MIRROR/$PY_EMBED"
  env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
    curl -fL --retry 3 -o "$CACHE/$PY_EMBED.part" "$PY_MIRROR/$PY_EMBED" || \
    curl -fL --retry 3 -o "$CACHE/$PY_EMBED.part" "https://www.python.org/ftp/python/$PYVER/$PY_EMBED"
  mv "$CACHE/$PY_EMBED.part" "$CACHE/$PY_EMBED"
fi
rm -rf "$DIST"
mkdir -p "$DIST/runtime"
unzip -q "$CACHE/$PY_EMBED" -d "$DIST/runtime"
echo "   $(ls "$DIST/runtime" | tr '\n' ' ')"

# ---------------------------------------------------------------- 2. Windows 依赖
log "2/6 下载 Windows 版依赖 wheel（win_amd64 / cp311）"
WHEELDIR="$CACHE/wheels-cp311"
if [[ ! -d "$WHEELDIR" || "${FH_REFRESH:-0}" == "1" ]]; then
  PYHOST="${FH_HOST_PYTHON:-python3}"
  if ! "$PYHOST" -m pip --version >/dev/null 2>&1; then
    for cand in /home/*/.hermes/tools/python-3.*/bin/python3; do
      [[ -x "$cand" ]] && { PYHOST="$cand"; break; }
    done
  fi
  "$PYHOST" -m pip --version >/dev/null 2>&1 || die "构建机 python 没有 pip，无法下载 wheel（可用 FH_HOST_PYTHON 指定）"
  rm -rf "$WHEELDIR"
  "$PYHOST" -m pip download -q --only-binary=:all: --platform win_amd64 \
      --python-version 3.11 --implementation cp --abi cp311 \
      -d "$WHEELDIR" -i "$PIP_INDEX" "${PY_PKGS[@]}" \
      || die "wheel 下载失败（检查网络/镜像）"
fi
ls -1 "$WHEELDIR"

SITE="$DIST/runtime/Lib/site-packages"
mkdir -p "$SITE"
for whl in "$WHEELDIR"/*.whl; do
  unzip -q -o "$whl" -d "$SITE"
done

# 让内嵌运行时认识 site-packages
cat > "$DIST/runtime/python311._pth" <<'PTH'
python311.zip
.
Lib\site-packages
import site
PTH

# ---------------------------------------------------------------- 3. 应用代码
log "3/6 收集应用代码（src / tools / prompts / 字形库）"
mkdir -p "$DIST/app"
cp -r src tools prompts "$DIST/app/"
cp -r Answer "$DIST/app/"
cp -f config.example.json README.md LICENSE "$DIST/app/"
# 不打包任何本机私有配置/产物
rm -rf "$DIST/app/tools/__pycache__" "$DIST/app/src/__pycache__"
find "$DIST/app" -name '*.pyc' -delete
for f in config.local.json config.json .env answer.json layout.json; do
  rm -f "$DIST/app/$f"
done

# 多分辨率取证脚本放到包根，双击就能生成 dpi-shots/
cp -f tools/make_dpi_shots.bat "$DIST/生成多分辨率截图.bat"

# ---------------------------------------------------------------- 4. 字体
log "4/6 打包界面字体（霞鹜文楷）"
mkdir -p "$DIST/fonts"
for f in LXGWWenKai-Regular.ttf LXGWWenKaiMono-Regular.ttf; do
  src_p=""
  for cand in "/usr/share/fonts/truetype/lxgw/$f" "$HOME/.fonts/$f" "/usr/share/fonts/$f"; do
    [[ -f "$cand" ]] && { src_p="$cand"; break; }
  done
  if [[ -n "$src_p" ]]; then
    cp -f "$src_p" "$DIST/fonts/$f"
    echo "   $f  $(du -h "$src_p" | cut -f1)"
  else
    echo "   [警告] 本机没有 $f，界面会退回系统字体（雅黑/Consolas）。"
    echo "   下载：https://github.com/lxgw/LxgwWenKai/releases"
  fi
done

# ---------------------------------------------------------------- 5. 编译 exe
log "5/6 交叉编译 FreeHomework.exe"
OBJ="$CACHE/res.o"
x86_64-w64-mingw32-windres windows/FreeHomework.rc -O coff -o "$OBJ"
x86_64-w64-mingw32-g++ -std=c++17 -O2 -municode -mwindows \
  -DUNICODE -D_UNICODE -Wno-cast-function-type \
  windows/FreeHomework.cpp "$OBJ" -o "$DIST/FreeHomework.exe" \
  -lgdiplus -lole32 -luuid -lshell32 -lcomdlg32 -lcrypt32 -lcomctl32 \
  -static-libgcc -static-libstdc++ \
  -Wl,--no-insert-timestamp    # 去掉 PE 时间戳：同源码同输入 → 逐字节相同的 exe（可复现）
file "$DIST/FreeHomework.exe"
ls -lh "$DIST/FreeHomework.exe"

# ---------------------------------------------------------------- 6. 说明 + 打包
log "6/6 写用户说明并打 zip"
cat > "$DIST/README-Windows.txt" <<'TXT'
Free Homework · Windows 版
==========================

双击 FreeHomework.exe 即可，不需要装 Python、不需要命令行、不需要编译器。

第一次使用
----------
1. 点「选择…」挑一份试卷 PDF（也可以直接把 PDF 拖进窗口）。
   注意：PDF 必须有文本层（电子版试卷）；扫描件/照片要先 OCR。
2. 在右侧「API 设置」里填 服务地址(base_url)、模型名(model)、API Key。
   Key 保存时会用 Windows DPAPI 加密，存在
   %APPDATA%\FreeHomework\key.bin，只有当前 Windows 账户能解开；
   它不会写进 exe、不会写进仓库、不会出现在任何产物里。
3. 点「开始处理」。进度条和日志会实时更新。
4. 跑完点「打开产物目录」：每次都会新建一个「日期_时分」文件夹，
   里面是 page-N.png（400DPI 成品页）、homework-filled.pdf、preview/。

换成自己的手写体
----------------
1. 右下角点「手写体 / 字形素材…」。
2. 点「选择图片…」，选你自己的透明底 PNG（RGBA）。可以选多张。
   ★ 文件名就是那个字，**不用加括号**：
       E.png → 字符 E      拆.png → 字符「拆」      7.png → 字符 7      中.png → 字符「中」
     （旧写法 (E).png、（拆）.png 也认，但只是兼容；E (1).png / 拆 - 副本.png 会自动认成 E / 拆。）
     文件名看不出是哪个字的（如 微信图片_20251206.png）会被列进「已跳过」清单，
     这时两种办法：① 把文件名改成那个字；② 在界面「字符」框里填上那一个字。
     程序绝不猜它是什么字。
3. 点「拆分并应用」。程序会：
   - 按 alpha>16 找连通域 → 按几何邻近归组 → 直接从原图裁 PNG，不二值化、不腐蚀；
   - 粘连块先按投影谷值切，切不开整块剔除并写明原因；
   - 结构校验只判断"这块切得好不好"（横杠数/宽高离群/未分开），
     不对任何字符做"这是什么字"的识别，也没有字符白名单——汉字、数字、希腊字母一样对待。
4. 拆出来的字形会显示在「拆出的字形」里（滚轮翻页），
   「剔除清单」会列出没通过的块：源图坐标 + 原因。
   只有"一个都没切出来"或"复核不通过"才算失败；只切出 1~2 个也能用，
   界面会用黄字提示样本偏少。
5. 不满意点「恢复内置默认」即可回到自带字形。

★ 素材要求：字与字之间要留白。整行字贴在一起会被判成一个大块随后剔除，
  程序会明确报错并保留原字形，不会静默生成坏字。

目录说明
--------
FreeHomework.exe   界面程序（原生 Win32 自绘，无控制台窗口）
runtime\           内嵌 Python 3.11 + Pillow + PyMuPDF + numpy
app\               业务脚本、提示词、内置手写字形库
fonts\             界面字体（霞鹜文楷，OFL 许可）
out\               默认输出目录（可以在界面里改）

想跳过模型、复用已有答案
------------------------
勾选「跳过模型」，程序会直接用 PDF 同目录下的 answer.json，
适合已经跑过一次、只想重贴图的情况（0 次模型调用）。

多分辨率 / 多缩放看界面
------------------------
双击「生成多分辨率截图.bat」会在 dpi-shots\ 里生成 18 张
（1920x1080 / 2560x1440 / 3840x2160 × 100%~250%）界面渲染图，
每张旁边有同名 .txt 记录实际出图尺寸与 DPI。

只可自怡悦，不堪持赠君。
本项目开源，不卖货：https://github.com/alsunmengy/Free-Homework
TXT

mkdir -p "$DIST/out"
(cd "$ROOT/dist" && rm -f FreeHomework-Windows-x64.zip && zip -qr9 FreeHomework-Windows-x64.zip FreeHomework-Windows-x64)

log "完成"
echo "目录：$DIST"
echo "压缩：$ROOT/dist/FreeHomework-Windows-x64.zip  ($(du -h "$ROOT/dist/FreeHomework-Windows-x64.zip" | cut -f1))"
echo "整包大小：$(du -sh "$DIST" | cut -f1)"
