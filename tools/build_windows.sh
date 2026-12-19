#!/usr/bin/env bash
# build_windows.sh —— 在 Linux 上交叉打包 Windows 绿色包（FreeHomework-Windows-x64/）
#
# 形态：FreeHomework.exe（极小启动器，拉起内嵌 Python 跑 app/ui/main.py）
#       + runtime/（Python 3.11 embeddable + numpy/pillow/pymupdf + PySide6-Essentials）
#       + app/（业务脚本 src/ tools/ prompts/ Answer/ + 界面 ui/）
#       + fonts/（霞鹜文楷）
#
# 用法：./tools/build_windows.sh   [--no-cache]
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
PY_PKGS=("pymupdf==1.25.5" "pillow==13.0.0" "numpy==1.26.4" "PySide6-Essentials==6.8.1" "shiboken6==6.8.1")

log() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { printf '\033[31m[失败] %s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 0. 工具链检查
log "0/6 检查构建工具链"
command -v x86_64-w64-mingw32-g++ >/dev/null || die "缺 x86_64-w64-mingw32-g++（apt install mingw-w64）"
command -v x86_64-w64-mingw32-windres >/dev/null || die "缺 windres"
command -v curl >/dev/null || die "缺 curl"
command -v unzip >/dev/null || die "缺 unzip"
echo "   mingw: $(x86_64-w64-mingw32-g++ --version | head -1)"
mkdir -p "$CACHE" "$ROOT/dist"

# 找一个带 pip 的 python（只用于下载 win_amd64 wheel）
PYHOST=""
for cand in "${FH_HOST_PYTHON:-}" "$HOME/.venvs/fh-build/bin/python" python3; do
  [[ -n "$cand" ]] || continue
  if "$cand" -m pip --version >/dev/null 2>&1; then PYHOST="$cand"; break; fi
done
[[ -n "$PYHOST" ]] || die "找不到带 pip 的 python（可用 FH_HOST_PYTHON 指定；见 /home/sever/.venvs/fh-build）"
echo "   pip host: $PYHOST"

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
NEED_DL=0
for w in pymupdf pillow numpy PySide6 shiboken6; do
  compgen -G "$WHEELDIR/${w}*win_amd64.whl" >/dev/null || NEED_DL=1
done
if [[ "${FH_REFRESH:-0}" == "1" || $NEED_DL == 1 ]]; then
  mkdir -p "$WHEELDIR"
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

# PySide6-Essentials 解压后有 190MB，只保留 QtCore/QtGui/QtWidgets 及少数插件
PS="$SITE/PySide6"
if [[ -d "$PS" ]]; then
  rm -rf "$PS/qml" "$PS/translations" "$PS/include" "$PS/typesystems" "$PS/metatypes" \
         "$PS/scripts" "$PS/glue" "$PS/doc" "$PS/support" 2>/dev/null || true
  find "$PS" -maxdepth 1 -type f \( -name '*.pyi' -o -name '*.exe' -o -name '*.lib' \) -delete
  for f in "$PS"/Qt*.dll "$PS"/Qt*.pyd; do
    [[ -e "$f" ]] || continue
    case "$(basename "$f")" in
      Qt6Core.dll|Qt6Gui.dll|Qt6Widgets.dll|QtCore.pyd|QtGui.pyd|QtWidgets.pyd) ;;
      *) rm -f "$f" ;;
    esac
  done
  for d in "$PS/plugins"/*; do
    [[ -d "$d" ]] || continue
    case "$(basename "$d")" in
      platforms|styles|imageformats|iconengines) ;;
      *) rm -rf "$d" ;;
    esac
  done
  rm -f "$PS/plugins/platforms/qdirect2d.dll" 2>/dev/null || true
  rm -f "$PS/plugins/imageformats"/q{pdf,svg,tiff,webp,icns,tga,wbmp,gif}.dll 2>/dev/null || true
  rm -f "$PS/plugins/iconengines"/*.dll 2>/dev/null || true
  du -sh "$PS" | awk '{print "   PySide6 精简后: "$1}'
fi

# ---------------------------------------------------------------- 3. 应用代码
log "3/6 收集应用代码（src / tools / prompts / 字形库 / ui）"
mkdir -p "$DIST/app/ui"
cp -r src tools prompts "$DIST/app/"
cp -r Answer "$DIST/app/"
cp -f config.example.json README.md LICENSE "$DIST/app/"
cp -f windows/pyside/*.py "$DIST/app/ui/"
cp -f windows/app.ico "$DIST/app/ui/app.ico"
rm -rf "$DIST/app/tools/__pycache__" "$DIST/app/src/__pycache__" "$DIST/app/ui/__pycache__"
find "$DIST/app" -name '*.pyc' -delete
for f in config.local.json config.json .env answer.json layout.json; do
  rm -f "$DIST/app/$f"
done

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
  fi
done

# ---------------------------------------------------------------- 5. 编译启动器 exe
log "5/6 交叉编译 FreeHomework.exe（启动器）"
OBJ="$CACHE/launcher_res.o"
x86_64-w64-mingw32-windres windows/FreeHomework.rc -O coff -o "$OBJ"
x86_64-w64-mingw32-g++ -std=c++17 -O2 -municode -mwindows \
  -DUNICODE -D_UNICODE \
  windows/launcher.cpp "$OBJ" -o "$DIST/FreeHomework.exe" \
  -static-libgcc -static-libstdc++ \
  -Wl,--no-insert-timestamp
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
3. 点「开始处理」。进度条和日志会实时更新；等待时状态旁有加载动画。
4. 跑完点「打开产物目录」：每次都会新建一个「日期_时分」文件夹，
   里面是 page-N.png（400DPI 成品页）、homework-filled.pdf、preview/。

界面说明
--------
· 界面切换、弹菜单都带回弹动画；系统开启「减少动态」时自动关掉动画与彩纸。
· 图片转换成功、脚本跑完后会放一把彩纸礼花（1600ms / 70° / 700px/s / 260px）。
· 右上角「字符偏移…」：弹出式菜单，给每个字符单独设 左右 / 上下 偏移量
  （滑块居中=0，负数=左/上，正数=右/下；输入框 + 滑块，右侧实时预览，周围带参照字）。
  改动自动保存到 %APPDATA%\FreeHomework\glyph_offsets.json，下次贴图时生效。
· 右上角「答题位置…」：兜底顺序（答题区 / 括号 / 横线 / 题号前），↑↓ 调整。
  每道题写在哪由模型生成答案时自己决定：提示词里约定按【行,列】坐标选位置（layout 会给出
  每题的可用位置清单：答题区框、括号（  ）、横线 ____、题号前）；模型没给坐标/坐标无效/标
  「位置待确认」时，才按这里的顺序兜底（兜底写题号左侧）。
· 右上角胶囊「界面 100%」点一下切换界面缩放（100→125→150→175→200%）。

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
3. 点「拆分并应用」。程序会按 alpha 找连通域 → 归组 → 裁 PNG（不二值化、不腐蚀），
   结构校验只判断"这块切得好不好"，不对字符做识别，没有字符白名单。
4. 拆出来的字形会显示在「拆出的字形」里，「剔除清单」会列出没通过的块（源图坐标 + 原因）。
   只有"一个都没切出来"或"复核不通过"才算失败；只切出 1~2 个也能用，界面会用黄字提示样本偏少。
5. 不满意点「恢复内置默认」即可回到自带字形。

★ 素材要求：字与字之间要留白。整行字贴在一起会被判成一个大块随后剔除，
  程序会明确报错并保留原字形，不会静默生成坏字。

目录说明
--------
FreeHomework.exe   启动器（拉起内嵌 Python 界面）
runtime\           内嵌 Python 3.11 + PySide6(Qt) + Pillow + PyMuPDF + numpy
app\               业务脚本 src/ tools/、提示词、内置手写字形库、界面 ui\
fonts\             界面字体（霞鹜文楷，OFL 许可）
out\               默认输出目录（可以在界面里改）

想跳过模型、复用已有答案
------------------------
勾选「跳过模型」，程序会直接用 PDF 同目录下的 answer.json，
适合已经跑过一次、只想重贴图的情况（0 次模型调用）。

只可自怡悦，不堪持赠君。
本项目开源，不卖货：https://github.com/alsunmengy/Free-Homework
TXT

mkdir -p "$DIST/out"
(cd "$ROOT/dist" && rm -f FreeHomework-Windows-x64.zip && zip -qr9 FreeHomework-Windows-x64.zip FreeHomework-Windows-x64)

log "完成"
echo "目录：$DIST"
echo "压缩：$ROOT/dist/FreeHomework-Windows-x64.zip  ($(du -h "$ROOT/dist/FreeHomework-Windows-x64.zip" | cut -f1))"
echo "整包大小：$(du -sh "$DIST" | cut -f1)"
