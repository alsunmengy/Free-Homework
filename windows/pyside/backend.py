"""界面与项目后端的桥：路径、配置、DPAPI 加密的 key、任务命令、字形库扫描、摘要解析。

业务逻辑一律放在 app/src、app/tools 里（gui_run.py / glyphs_gui.py / compose.py），
这里只做界面要用的适配，不重复实现任何算法。
"""
from __future__ import annotations

import base64
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_app_dir() -> str:
    for cand in (os.path.normpath(os.path.join(HERE, "..", "..")),
                 os.path.normpath(os.path.join(HERE, ".."))):
        if os.path.isdir(os.path.join(cand, "src")) and os.path.isdir(os.path.join(cand, "tools")):
            return cand
    return os.path.normpath(os.path.join(HERE, "..", ".."))


APP_DIR = _find_app_dir()
ROOT_DIR = os.path.dirname(APP_DIR)
TOOLS_DIR = os.path.join(APP_DIR, "tools")

# Windows 用 %APPDATA%\FreeHomework；其它平台（开发机）用 ~/.local/share/FreeHomework
def data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "FreeHomework")
    os.makedirs(d, exist_ok=True)
    return d


def python_exe() -> str:
    """打包后是 runtime\\python.exe；开发机上是当前解释器。"""
    cand = os.path.join(ROOT_DIR, "runtime", "python.exe")
    if os.path.isfile(cand):
        return cand
    candw = os.path.join(ROOT_DIR, "runtime", "pythonw.exe")
    if os.path.isfile(candw):
        return candw
    return sys.executable


def _base_dir() -> str:
    """打包后 = 绿色包根（Runtime 同级）；开发机上 = 仓库根。"""
    if os.path.isdir(os.path.join(ROOT_DIR, "runtime")):
        return ROOT_DIR
    return APP_DIR


def fonts_dir() -> str:
    d = os.path.join(_base_dir(), "fonts")
    if os.path.isdir(d):
        return d
    return "/usr/share/fonts/truetype/lxgw"   # 开发机（Linux）兜底


def glyph_user_root() -> str:
    return os.path.join(data_dir(), "glyphs")


def glyph_builtin_root() -> str:
    return os.path.join(APP_DIR, "Answer")


def glyph_summary_path() -> str:
    return os.path.join(data_dir(), "glyphs_last_run.txt")


def glyph_offsets_path() -> str:
    return os.path.join(data_dir(), "glyph_offsets.json")


def default_out_dir() -> str:
    return os.path.join(_base_dir(), "out")


# ------------------------------------------------------------------ 配置

def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def load_gui_config() -> dict:
    d = data_dir()
    cfg = _read_json(os.path.join(d, "gui.json"), {})
    if not isinstance(cfg, dict):
        cfg = {}
    llm = _read_json(os.path.join(d, "config.json"), {})
    if isinstance(llm, dict):
        if not cfg.get("base") and llm.get("base_url"):
            cfg["base"] = llm["base_url"]
        if not cfg.get("model") and llm.get("model"):
            cfg["model"] = llm["model"]
    return cfg


def save_gui_config(partial: dict) -> dict:
    d = data_dir()
    path = os.path.join(d, "gui.json")
    cfg = _read_json(path, {})
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.update(partial or {})
    _write_json(path, cfg)
    return cfg


def write_llm_config(base: str, model: str) -> str:
    """写后端读的 config.json（同原 C++ 的 SaveConfig；不含 key）。"""
    d = data_dir()
    prompt = os.path.join(APP_DIR, "prompts", "answer_prompt.md")
    body = {
        "provider": "openai-compatible",
        "base_url": base or "",
        "model": model or "",
        "api_key_env": "HOMEWORK_LLM_API_KEY",
        "prompt_template": prompt,
        "temperature": 0,
        "timeout_s": 600,
        "dpi": 400,
        "extra_headers": {},
    }
    path = os.path.join(d, "config.json")
    _write_json(path, body)
    return path


# ------------------------------------------------------------------ key：DPAPI（Windows）

def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if protect:
        ok = fn(ctypes.byref(blob_in), "FreeHomework API key", None, None, None,
                0x01, ctypes.byref(blob_out))   # CRYPTPROTECT_UI_FORBIDDEN
    else:
        ok = fn(ctypes.byref(blob_in), None, None, None, None,
                0x01, ctypes.byref(blob_out))
    if not ok:
        return b""
    try:
        out = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)
    return out


def save_key(key: str) -> bool:
    """同原 C++：Windows 用 DPAPI 加密写 %APPDATA%\\FreeHomework\\key.bin。"""
    if not key:
        return False
    path = os.path.join(data_dir(), "key.bin")
    try:
        raw = key.encode("utf-16-le")
        if sys.platform == "win32":
            blob = _dpapi(raw, True)
            if not blob:
                return False
        else:
            # 开发机（Linux）没有 DPAPI：只是本地混淆，不进仓库、不进产物
            blob = b"DEV1" + base64.b64encode(raw)
        with open(path, "wb") as f:
            f.write(blob)
        return True
    except Exception:
        return False


def load_key() -> str:
    path = os.path.join(data_dir(), "key.bin")
    try:
        if not os.path.isfile(path):
            return ""
        with open(path, "rb") as f:
            blob = f.read()
        if not blob:
            return ""
        if sys.platform == "win32":
            raw = _dpapi(blob, False)
        else:
            raw = base64.b64decode(blob[4:]) if blob[:4] == b"DEV1" else b""
        return raw.decode("utf-16-le") if raw else ""
    except Exception:
        return ""


# ------------------------------------------------------------------ 字形库（读盘）

def char_from_dir(name: str):
    """同 src/glyphs.py：A~Z 原样；x<4位hex> 解码；兼容单字符目录名。"""
    if len(name) == 1 and "A" <= name <= "Z":
        return name
    if len(name) == 5 and name[0] == "x":
        try:
            return chr(int(name[1:], 16))
        except ValueError:
            return None
    if len(name) == 1:
        return name
    return None


def dir_name_for(ch: str) -> str:
    if len(ch) == 1 and "A" <= ch <= "Z":
        return ch
    return "x%04X" % ord(ch)


def _png_files_in(d: str, ch: str) -> list[str]:
    """只认 <字符>_<数字>.png（同 src/glyphs.py），排除 _contact.png / meta.png 等合并大图。"""
    import re
    pat = re.compile(r"^%s_(\d+)\.png$" % re.escape(ch))
    try:
        names = os.listdir(d)
    except OSError:
        return []
    found = []
    for n in names:
        m = pat.match(n)
        if m and os.path.isfile(os.path.join(d, n)):
            found.append((int(m.group(1)), os.path.join(d, n)))
    found.sort(key=lambda t: t[0])
    return [p for _, p in found]


def scan_glyph_chars() -> list[dict]:
    """列出字形库：用户目录覆盖内置同名目录 → [{ch, images: [abs paths]}]。"""
    builtin = {}
    user = {}
    for root, out in ((glyph_user_root(), user), (glyph_builtin_root(), builtin)):
        try:
            for name in sorted(os.listdir(root)):
                d = os.path.join(root, name)
                if not os.path.isdir(d):
                    continue
                ch = char_from_dir(name)
                if ch is None:
                    continue
                imgs = _png_files_in(d, ch)
                if imgs:
                    out[ch] = imgs
        except OSError:
            pass
    merged = dict(builtin)
    merged.update(user)
    return [{"ch": ch, "images": merged[ch]} for ch in sorted(merged.keys())]


def glyph_file_path(letter: str, filename: str) -> str:
    u = os.path.join(glyph_user_root(), dir_name_for(letter), filename)
    if os.path.isfile(u):
        return u
    return os.path.join(glyph_builtin_root(), dir_name_for(letter), filename)


# ------------------------------------------------------------------ 字形摘要文件

def parse_glyph_summary(path: str | None = None) -> dict:
    path = path or glyph_summary_path()
    out = {"verdict": "", "message": "", "warns": [], "nonconform": [],
           "active": [], "sums": [], "items": [], "rej": []}
    try:
        with open(path, encoding="utf-8") as f:
            body = f.read()
    except OSError:
        return out

    for raw in body.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        f = line.split("|")
        tag = f[0]
        if tag == "VERDICT" and len(f) >= 2:
            out["verdict"] = f[1]
        elif tag == "MESSAGE" and len(f) >= 2:
            out["message"] = f[1]
        elif tag == "WARN" and len(f) >= 2:
            out["warns"].append(f[1])
        elif tag == "NONCONFORM" and len(f) >= 3:
            out["nonconform"].append({"name": f[1], "why": f[2]})
        elif tag == "ACTIVE" and len(f) >= 4:
            out["active"].append({"ch": f[1], "count": f[2], "builtin": f[3]})
        elif tag == "SUM" and len(f) >= 8:
            out["sums"].append(
                "%s：通过 %s，剔除 %s（连通域 %s → 归组 %s → 拆分 %s）" %
                (f[1], f[2], f[3], f[4], f[5], f[6]))
        elif tag == "ITEM" and len(f) >= 6:
            letter, fn = f[1], f[2]
            out["items"].append({"letter": letter, "file": fn,
                                 "path": glyph_file_path(letter, fn),
                                 "w": f[3], "h": f[4], "bars": f[5]})
        elif tag == "REJ" and len(f) >= 4:
            out["rej"].append({"letter": f[1], "bbox": f[2], "reason": f[3]})
    return out


# ------------------------------------------------------------------ 命令构造

DEFAULT_ANCHOR_PRIORITY = ["answer_area", "brackets", "underline", "number_before"]


def run_cmd(pdf: str, out_root: str, seed: str = "", skip_llm: bool = False,
            config_path: str = "", anchor_priority: list[str] | None = None) -> list[str]:
    """主流程命令（同原 C++ 的 StartRun 拼法）。"""
    cmd = [python_exe(), "-u", os.path.join(TOOLS_DIR, "gui_run.py"),
           "--pdf", pdf, "--out-root", out_root]
    if config_path:
        cmd += ["--config", config_path]
    if seed:
        cmd += ["--seed", seed]
    if skip_llm:
        ans = os.path.join(os.path.dirname(pdf), "answer.json")
        cmd += ["--skip-llm", "--answers", ans]
    if anchor_priority:
        cmd += ["--anchor-priority", ",".join(str(x) for x in anchor_priority)]
    return cmd


def glyph_cmd(srcs: list[str], letter: str = "", restore: bool = False) -> list[str]:
    cmd = [python_exe(), "-u", os.path.join(TOOLS_DIR, "glyphs_gui.py"),
           "--summary", glyph_summary_path()]
    if restore:
        cmd += ["--restore"]
    else:
        for s in srcs:
            cmd += ["--src", s]
        if letter:
            cmd += ["--letter", letter]
    return cmd


def glyph_status_cmd() -> list[str]:
    return [python_exe(), "-u", os.path.join(TOOLS_DIR, "glyphs_gui.py"),
            "--summary", glyph_summary_path(), "--status"]
