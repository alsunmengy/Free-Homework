// FreeHomework.exe —— 原生 Win32 + GDI+ 自绘 GUI
//
// 视觉参考 guanmo-ai/ui-moments：近黑底、纯黑白灰、1px 头发丝描边、胶囊按钮、
// 16px 圆角卡片、等宽小标签、克制的留白。所有像素都是自己画的，没有框架。
//
// 职责边界：
//   本程序只管界面 + 进程管理；所有业务逻辑在 runtime\python.exe app\tools\gui_run.py。
//   API key 从界面输入后：DPAPI 加密存到 %APPDATA%\FreeHomework\key.bin，
//   运行时**只通过子进程环境变量**交给 Python，不落明文、不进产物、不进 exe。
//
// 构建：x86_64-w64-mingw32-g++ -municode -mwindows ... （见 tools/build_windows.sh）

#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WINVER 0x0601
#define _WIN32_WINNT 0x0601

#include <windows.h>
#include <windowsx.h>
#include <shellapi.h>
#include <shlobj.h>
#include <commdlg.h>
#include <wincrypt.h>
#include <gdiplus.h>

#include <string>
#include <vector>
#include <thread>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <cstring>
#include <cwchar>

using namespace Gdiplus;
using std::wstring;
using std::vector;

// ---------------------------------------------------------------- 颜色 / 尺寸常量

static const Color kBg0(255, 11, 11, 12);        // #0b0b0c
static const Color kBg1(255, 17, 17, 19);        // #111113
static const Color kSurface(255, 22, 22, 26);    // #16161a
static const Color kSurface2(255, 34, 34, 37);   // #222225
static const Color kInk(255, 250, 250, 250);     // #fafafa
static const Color kInk2(255, 200, 200, 205);    // #c8c8cd
static const Color kInk3(255, 150, 150, 157);    // #96969d
static const Color kLine(255, 33, 33, 37);       // rgba(250,250,250,.09) over #0b0b0c
static const Color kLine2(255, 58, 58, 63);      // rgba(250,250,250,.20)
static const Color kField(255, 16, 16, 18);
static const Color kLogBg(255, 14, 14, 16);
static const Color kAccent(255, 250, 250, 250);
static const Color kAccentInk(255, 11, 11, 12);
static const Color kOk(255, 120, 220, 160);
static const Color kBad(255, 240, 120, 120);

static const int PAD = 28;
static const int GAP = 20;
static const int RADIUS_CARD = 16;
static const int RADIUS_FIELD = 10;
static const int RIGHT_W = 340;

// ---------------------------------------------------------------- 小工具

// 所有几何一律用**物理像素**整数：不再有"逻辑像素 + 缩放变换"这一层，
// 这样文字/边框/圆角都按当前 DPI 的真实像素直接出，不会被位图缩放糊掉。
struct R {
    int x = 0, y = 0, w = 0, h = 0;
    bool hit(int px, int py) const { return px >= x && py >= y && px < x + w && py < y + h; }
};

static R MakeR(int x, int y, int w, int h) { R r; r.x = x; r.y = y; r.w = w; r.h = h; return r; }

static void RoundedRectPath(GraphicsPath& p, const R& r, float rad) {
    float d = rad * 2;
    if (d > r.w) d = r.w;
    if (d > r.h) d = r.h;
    p.AddArc((REAL)r.x, (REAL)r.y, (REAL)d, (REAL)d, 180.0f, 90.0f);
    p.AddArc((REAL)(r.x + r.w) - d, (REAL)r.y, (REAL)d, (REAL)d, 270.0f, 90.0f);
    p.AddArc((REAL)(r.x + r.w) - d, (REAL)(r.y + r.h) - d, (REAL)d, (REAL)d, 0.0f, 90.0f);
    p.AddArc((REAL)r.x, (REAL)(r.y + r.h) - d, (REAL)d, (REAL)d, 90.0f, 90.0f);
    p.CloseFigure();
}

static void FillRound(Graphics& g, const R& r, float rad, const Color& c) {
    GraphicsPath p;
    RoundedRectPath(p, r, rad);
    SolidBrush b(c);
    g.FillPath(&b, &p);
}

static void StrokeRound(Graphics& g, const R& r, float rad, const Color& c, float w = 1.0f) {
    GraphicsPath p;
    RoundedRectPath(p, r, rad);
    Pen pen(c, w);
    g.DrawPath(&pen, &p);
}

static void FillRoundGrad(Graphics& g, const R& r, float rad, const Color& top, const Color& bottom) {
    GraphicsPath p;
    RoundedRectPath(p, r, rad);
    LinearGradientBrush b(PointF(r.x, r.y), PointF(r.x, r.y + (r.h > 1 ? r.h : 1)), top, bottom);
    g.FillPath(&b, &p);
}

static void DrawText(Graphics& g, const wstring& s, Font& f, const Color& c, const R& r,
                     StringAlignment al = StringAlignmentNear, StringAlignment ln = StringAlignmentCenter,
                     bool ellipsis = true) {
    if (s.empty()) return;
    SolidBrush b(c);
    StringFormat fmt;
    fmt.SetAlignment(al);
    fmt.SetLineAlignment(ln);
    if (ellipsis) fmt.SetTrimming(StringTrimmingEllipsisCharacter);
    else fmt.SetFormatFlags(StringFormatFlagsNoWrap);
    RectF rr(r.x, r.y, r.w, r.h);
    g.DrawString(s.c_str(), (INT)s.size(), &f, rr, &fmt, &b);
}

// 等宽小标签：手动加字距，模仿 ui-moments 的 eyebrow 排版
static void DrawEyebrow(Graphics& g, const wstring& s, Font& f, const Color& c, float x, float y, float spacing = 1.6f) {
    SolidBrush b(c);
    StringFormat fmt;
    fmt.SetAlignment(StringAlignmentNear);
    fmt.SetLineAlignment(StringAlignmentNear);
    float cx = x;
    for (wchar_t ch : s) {
        wstring one(1, ch);
        RectF m;
        g.MeasureString(one.c_str(), 1, &f, PointF(0, 0), &m);
        RectF dr(cx, y, m.Width + 4, m.Height + 4);
        g.DrawString(one.c_str(), 1, &f, dr, &fmt, &b);
        cx += m.Width + spacing;
    }
}

// ---------------------------------------------------------------- UTF-8 / UTF-16

static wstring U8toW(const std::string& s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    wstring w(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &w[0], n);
    return w;
}

static std::string WtoU8(const wstring& w) {
    if (w.empty()) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    std::string s(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), &s[0], n, nullptr, nullptr);
    return s;
}

// ---------------------------------------------------------------- 全局状态

enum FieldId { F_PDF = 1, F_OUT, F_SEED, F_BASE, F_MODEL, F_KEY, F_NONE = 0 };
enum BtnId { B_PICK_PDF = 101, B_PICK_OUT, B_EYE, B_START, B_OPEN, B_STOP, B_SKIP };

struct Field {
    FieldId id = F_NONE;
    wstring text;
    int caret = 0;
    bool password = false;
    bool revealed = false;
    bool focused = false;
    wstring placeholder;
    R rect;
    size_t maxlen = 512;
};

struct Button {
    BtnId id = B_START;
    wstring label;
    R rect;
    bool primary = false;
    bool disabled = false;
    bool tiny = false;
    bool hover = false;
    bool pressed = false;
};

static HWND g_hwnd = nullptr;
static Font* f_h1 = nullptr;      // 26px
static Font* f_h2 = nullptr;      // 15px
static Font* f_body = nullptr;    // 13px
static Font* f_small = nullptr;   // 12px
static Font* f_mono = nullptr;    // 12px 等宽
static Font* f_mono_sm = nullptr; // 11px 等宽
static Font* f_btn = nullptr;     // 13px
static PrivateFontCollection g_pfc;
static bool g_custom_fonts = false;

static bool g_skip_llm = false;
static R g_log_rect;

static vector<Field> g_fields;
static vector<Button> g_buttons;

static wstring g_appdir;          // exe 所在目录
static wstring g_outdir;          // 输出根目录（默认 appdir\out）
static wstring g_datadir;         // %APPDATA%\FreeHomework
static wstring g_status = L"就绪";
static bool g_status_bad = false;

static int g_step = 0, g_steps = 5;
static wstring g_step_text = L"等待开始";
static int g_pct = 0;
static vector<wstring> g_log;
static int g_log_scroll = 0;       // 0 = 贴底
static wstring g_run_dir;          // 本次产物目录

static HANDLE g_proc = nullptr;
static std::thread* g_reader = nullptr;
static std::atomic<bool> g_running(false);
static std::atomic<bool> g_kill(false);

static bool g_caret_on = true;

#define WM_APP_LINE (WM_APP + 1)
#define WM_APP_EXIT (WM_APP + 2)
#define WM_APP_STEP (WM_APP + 3)
#define WM_APP_PCT  (WM_APP + 4)
#define WM_APP_DONE (WM_APP + 5)

// ---------------------------------------------------------------- 配置读写

static wstring EnvStr(const wchar_t* name) {
    wchar_t buf[32768];
    DWORD n = GetEnvironmentVariableW(name, buf, 32768);
    return (n > 0 && n < 32768) ? wstring(buf, n) : wstring();
}

static wstring AppPath(const wstring& rel) { return g_appdir + L"\\" + rel; }

static bool FileExists(const wstring& p) { return GetFileAttributesW(p.c_str()) != INVALID_FILE_ATTRIBUTES; }

static wstring Join(const wstring& dir, const wstring& name) {
    if (dir.empty()) return name;
    wchar_t last = dir[dir.size() - 1];
    return (last == L'\\' || last == L'/') ? dir + name : dir + L"\\" + name;
}

static void EnsureDir(const wstring& d) {
    if (!FileExists(d)) CreateDirectoryW(d.c_str(), nullptr);
}

// 极简 JSON 取值（只读我们自己写出去的那个文件）
static wstring JsonGet(const wstring& body, const wstring& key) {
    wstring pat = L"\"" + key + L"\"";
    size_t k = body.find(pat);
    if (k == wstring::npos) return L"";
    size_t c = body.find(L':', k + pat.size());
    if (c == wstring::npos) return L"";
    size_t q1 = body.find(L'"', c + 1);
    if (q1 == wstring::npos) return L"";
    wstring out;
    for (size_t i = q1 + 1; i < body.size(); ++i) {
        wchar_t ch = body[i];
        if (ch == L'\\' && i + 1 < body.size()) {
            wchar_t nx = body[++i];
            if (nx == L'n') out += L'\n';
            else if (nx == L't') out += L'\t';
            else out += nx;
        } else if (ch == L'"') {
            break;
        } else {
            out += ch;
        }
    }
    return out;
}

static wstring JsonEsc(const wstring& s) {
    wstring o;
    for (wchar_t ch : s) {
        switch (ch) {
            case L'"': o += L"\\\""; break;
            case L'\\': o += L"\\\\"; break;
            case L'\n': o += L"\\n"; break;
            case L'\r': break;
            case L'\t': o += L"\\t"; break;
            default: o += ch;
        }
    }
    return o;
}

static wstring ReadFileW(const wstring& p) {
    HANDLE h = CreateFileW(p.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return L"";
    DWORD sz = GetFileSize(h, nullptr);
    std::string buf(sz, '\0');
    DWORD got = 0;
    if (sz) ReadFile(h, &buf[0], sz, &got, nullptr);
    CloseHandle(h);
    buf.resize(got);
    return U8toW(buf);
}

static bool WriteFileW(const wstring& p, const std::string& data) {
    HANDLE h = CreateFileW(p.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    DWORD wrote = 0;
    BOOL ok = WriteFile(h, data.data(), (DWORD)data.size(), &wrote, nullptr);
    CloseHandle(h);
    return ok && wrote == data.size();
}

// ---- DPAPI：key 在本机加密保存，换个用户/换台机器解不开 ----

static bool SaveKey(const wstring& key) {
    if (key.empty()) return false;
    DATA_BLOB in{(DWORD)(key.size() * sizeof(wchar_t)), (BYTE*)key.c_str()};
    DATA_BLOB out{0, nullptr};
    if (!CryptProtectData(&in, L"FreeHomework API key", nullptr, nullptr, nullptr,
                          CRYPTPROTECT_UI_FORBIDDEN, &out))
        return false;
    std::string bin((char*)out.pbData, out.cbData);
    LocalFree(out.pbData);
    EnsureDir(g_datadir);
    return WriteFileW(Join(g_datadir, L"key.bin"), bin);
}

static wstring LoadKey() {
    HANDLE h = CreateFileW(Join(g_datadir, L"key.bin").c_str(), GENERIC_READ, FILE_SHARE_READ,
                           nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return L"";
    DWORD sz = GetFileSize(h, nullptr);
    std::string bin(sz, '\0');
    DWORD got = 0;
    if (sz) ReadFile(h, &bin[0], sz, &got, nullptr);
    CloseHandle(h);
    bin.resize(got);
    DATA_BLOB in{got, (BYTE*)bin.data()};
    DATA_BLOB out{0, nullptr};
    if (!CryptUnprotectData(&in, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &out))
        return L"";
    wstring key((wchar_t*)out.pbData, out.cbData / sizeof(wchar_t));
    LocalFree(out.pbData);
    return key;
}

static Field* FindField(FieldId id) {
    for (auto& f : g_fields) if (f.id == id) return &f;
    return nullptr;
}

static Button* FindButton(BtnId id) {
    for (auto& b : g_buttons) if (b.id == id) return &b;
    return nullptr;
}

static void SaveConfig() {
    Field* base = FindField(F_BASE);
    Field* model = FindField(F_MODEL);
    wstring prompt = AppPath(L"app\\prompts\\answer_prompt.md");
    wstring body =
        L"{\n"
        L"  \"provider\": \"openai-compatible\",\n"
        L"  \"base_url\": \"" + JsonEsc(base ? base->text : L"") + L"\",\n"
        L"  \"model\": \"" + JsonEsc(model ? model->text : L"") + L"\",\n"
        L"  \"api_key_env\": \"HOMEWORK_LLM_API_KEY\",\n"
        L"  \"prompt_template\": \"" + JsonEsc(prompt) + L"\",\n"
        L"  \"temperature\": 0,\n"
        L"  \"timeout_s\": 600,\n"
        L"  \"dpi\": 400,\n"
        L"  \"extra_headers\": {}\n"
        L"}\n";
    EnsureDir(g_datadir);
    WriteFileW(Join(g_datadir, L"config.json"), WtoU8(body));
}

static void LoadConfig() {
    wstring body = ReadFileW(Join(g_datadir, L"config.json"));
    wstring base = JsonGet(body, L"base_url");
    wstring model = JsonGet(body, L"model");
    if (Field* f = FindField(F_BASE)) { if (!base.empty()) f->text = base; f->caret = (int)f->text.size(); }
    if (Field* f = FindField(F_MODEL)) { if (!model.empty()) f->text = model; f->caret = (int)f->text.size(); }
    wstring key = LoadKey();
    if (Field* f = FindField(F_KEY)) { f->text = key; f->caret = (int)key.size(); }
}

// ---------------------------------------------------------------- 布局

// 设计基准（96 DPI 下的逻辑像素）；运行时一律经 PX() 换算成当前 DPI 的物理像素
static const int DESIGN_W = 1180, DESIGN_H = 800;
static int g_W = 1180, g_H = 800;   // 客户区物理像素
static int g_dpi = 96;              // 当前显示器有效 DPI（96 = 100%，192 = 200%）

// 逻辑 → 物理像素（四舍五入，保证边框落在整像素上不发虚）
static inline int PX(double logical) { return (int)lround(logical * g_dpi / 96.0); }

static void AddField(FieldId id, const wstring& ph, bool pw) {
    Field f;
    f.id = id;
    f.placeholder = ph;
    f.password = pw;
    g_fields.push_back(f);
}

static void InitModels() {
    AddField(F_PDF, L"选择或拖入试卷 .pdf", false);
    AddField(F_OUT, L"输出根目录（默认：程序目录\\out）", false);
    AddField(F_SEED, L"随机种子（留空 = 每次不同；填整数可复现）", false);
    AddField(F_BASE, L"https://api.example.com/v1", false);
    AddField(F_MODEL, L"模型名，例如 gpt-4o-mini", false);
    AddField(F_KEY, L"sk-...", true);
    for (auto& f : g_fields) f.rect = MakeR(0, 0, 0, 0);
    if (Field* f = FindField(F_OUT)) { f->text = g_outdir; f->caret = (int)f->text.size(); }
    if (Field* f = FindField(F_BASE)) f->text = L"";
    if (Field* f = FindField(F_MODEL)) f->text = L"";
}

static void Layout() {
    // 全部先按逻辑单位算，最后一次性 PX() 换成物理像素
    const int W = g_W, H = g_H;
    const int pad = PX(PAD), gap = PX(GAP), rightW = PX(RIGHT_W);
    const int leftW = W - pad * 2 - rightW - gap;
    const int x0 = pad, x1 = pad + leftW + gap;
    const int top = pad + PX(92);

    const int fieldH = PX(34), btnW = PX(82), innerPad = PX(20);
    const int cardA_h = PX(230);

    // ---- 左卡 A：输入 ----
    {
        const int cx = x0 + innerPad, cw = leftW - innerPad * 2;
        int y = top + PX(44);
        if (Field* f = FindField(F_PDF)) f->rect = MakeR(cx, y, cw - fieldH - PX(10), fieldH);
        if (Button* b = FindButton(B_PICK_PDF)) b->rect = MakeR(cx + cw - btnW, y, btnW, fieldH);
        y += fieldH + PX(26);
        if (Field* f = FindField(F_OUT)) f->rect = MakeR(cx, y, cw - fieldH - PX(10), fieldH);
        if (Button* b = FindButton(B_PICK_OUT)) b->rect = MakeR(cx + cw - btnW, y, btnW, fieldH);
        y += fieldH + PX(26);
        if (Field* f = FindField(F_SEED)) f->rect = MakeR(cx, y, cw, fieldH);
    }

    // ---- 左卡 B：进度 ----
    {
        const int cx = x0 + innerPad, cw = leftW - innerPad * 2;
        const int bTop = top + cardA_h + gap;
        const int logTop = bTop + PX(92);
        const int logH = (H - pad) - logTop - PX(18);
        g_log_rect = MakeR(cx, logTop, cw, logH > PX(60) ? logH : PX(60));
    }

    // ---- 右卡 C：API ----
    {
        const int cx = x1 + innerPad, cw = rightW - innerPad * 2;
        int y = top + PX(44);
        if (Field* f = FindField(F_BASE)) { f->rect = MakeR(cx, y, cw, fieldH); y += fieldH + PX(22); }
        if (Field* f = FindField(F_MODEL)) { f->rect = MakeR(cx, y, cw, fieldH); y += fieldH + PX(22); }
        if (Field* f = FindField(F_KEY)) { f->rect = MakeR(cx, y, cw, fieldH); }
        if (Button* b = FindButton(B_EYE)) b->rect = MakeR(cx + cw - PX(52), y + PX(7), PX(44), PX(20));
    }

    // ---- 右卡 D：运行 ----
    {
        const int cx = x1 + innerPad, cw = rightW - innerPad * 2;
        int y = top + PX(322) + gap + PX(44);
        if (Button* b = FindButton(B_START)) b->rect = MakeR(cx, y, cw, PX(40));
        y += PX(40) + PX(10);
        if (Button* b = FindButton(B_OPEN)) b->rect = MakeR(cx, y, cw, PX(36));
        y += PX(36) + PX(10);
        if (Button* b = FindButton(B_STOP)) b->rect = MakeR(cx, y, cw, PX(32));
        y += PX(32) + PX(12);
        if (Button* b = FindButton(B_SKIP)) b->rect = MakeR(cx, y, cw, PX(24));
    }
}

// ---------------------------------------------------------------- 绘制

static void CardBack(Graphics& g, const R& r) {
    FillRoundGrad(g, r, (float)PX(RADIUS_CARD), Color(255, 26, 26, 30), Color(255, 18, 18, 21));
    StrokeRound(g, r, (float)PX(RADIUS_CARD), kLine, 1.0f);
}

static void DrawCardTitle(Graphics& g, const R& card, const wstring& idx, const wstring& title) {
    if (f_mono_sm && f_h2) {
        const int in = PX(20);
        DrawEyebrow(g, idx, *f_mono_sm, kInk3, (float)(card.x + in), (float)(card.y + PX(18)), (float)PX(1.2));
        DrawText(g, title, *f_h2, kInk, MakeR(card.x + in + PX(26), card.y + PX(14), card.w - PX(60), PX(22)));
    }
}

static void DrawProgressBar(Graphics& g, const R& r, double pct) {
    FillRound(g, r, r.h / 2.0f, Color(255, 42, 42, 48));
    StrokeRound(g, r, r.h / 2.0f, Color(255, 40, 40, 44), 1.0f);
    double w = r.w * (pct < 0 ? 0 : (pct > 1 ? 1 : pct));
    if (w > 1) FillRound(g, MakeR(r.x, r.y, (int)w, r.h), r.h / 2.0f, kAccent);
}

static void DrawLog(Graphics& g) {
    const R& r = g_log_rect;
    if (r.w <= 0 || r.h <= 0) return;
    FillRound(g, r, (float)PX(12), kLogBg);
    StrokeRound(g, r, (float)PX(12), kLine, 1.0f);
    if (!f_mono_sm) return;

    const int in = PX(12), padY = PX(10);
    const int lineH = PX(17);
    const int maxLines = (r.h - padY * 2) / (lineH > 0 ? lineH : 1);
    if (maxLines < 1) return;

    const int total = (int)g_log.size();
    int end = total - g_log_scroll;
    if (end > total) end = total;
    int start = end - maxLines;
    if (start < 0) start = 0;

    GraphicsState st = g.Save();
    g.SetClip(RectF((REAL)(r.x + in), (REAL)(r.y + padY), (REAL)(r.w - in * 2), (REAL)(r.h - padY * 2)));
    int y = r.y + padY;
    for (int i = start; i < end; ++i) {
        Color c = kInk3;
        const wstring& s = g_log[i];
        if (s.rfind(L"==", 0) == 0) c = kInk2;
        else if (s.rfind(L"[失败]", 0) == 0 || s.rfind(L"[错误]", 0) == 0 || s.find(L"Traceback") != wstring::npos) c = kBad;
        else if (s.rfind(L"[贴]", 0) != wstring::npos) c = Color(255, 130, 130, 138);
        DrawText(g, s, *f_mono_sm, c, MakeR(r.x + in, y, r.w - in * 2, lineH), StringAlignmentNear, StringAlignmentNear);
        y += lineH;
    }
    g.Restore(st);

    if (g_log.empty()) {
        DrawText(g, L"日志会显示在这里", *f_mono_sm, Color(255, 90, 90, 96),
                 MakeR(r.x + in, r.y + padY, r.w - in * 2, lineH), StringAlignmentNear, StringAlignmentNear);
    }
}

// 画一屏界面到 hdc（hdc 尺寸必须等于 g_W × g_H 物理像素）。
// 注意：**没有任何 ScaleTransform**，字体在 LoadFonts() 里就按当前 DPI 造好实际像素大小，
// 因此文字是"按目标尺寸直接光栅化"，不是低分辨率放大。
static void Paint(HDC hdc, int physW, int physH) {
    Graphics g(hdc);
    g.SetSmoothingMode(SmoothingModeAntiAlias);
    g.SetPixelOffsetMode(PixelOffsetModeHalf);
    g.SetCompositingQuality(CompositingQualityHighSpeed);
    // 目标是 32bppRGB 不透明画布，ClearType 才能真正生效（PARGB 位图上会被 GDI+ 禁掉）
    g.SetTextRenderingHint(TextRenderingHintClearTypeGridFit);

    const int W = physW, H = physH;
    const int pad = PX(PAD), gap = PX(GAP), rightW = PX(RIGHT_W);

    // 背景：极轻的竖向渐变 + 顶部一圈微光
    {
        LinearGradientBrush bg(PointF(0, 0), PointF(0, (REAL)H), Color(255, 15, 15, 17), kBg0);
        g.FillRectangle(&bg, 0, 0, W, H);
        LinearGradientBrush glow(PointF(0, 0), PointF(0, (REAL)PX(200)), Color(255, 24, 24, 28), Color(255, 0, 0, 0));
        g.FillRectangle(&glow, 0, 0, W, PX(200));
    }

    if (!f_h1) return;

    // ---- 页眉 ----
    const int hy = pad;
    DrawEyebrow(g, L"FREE HOMEWORK · WINDOWS GUI", *f_mono_sm, kInk3, (float)pad, (float)(hy + PX(2)), (float)PX(1.6));
    DrawText(g, L"作业自动作答", *f_h1, kInk, MakeR(pad - 1, hy + PX(16), PX(460), PX(38)),
             StringAlignmentNear, StringAlignmentNear, false);
    DrawText(g, L"选一份有文本层的 PDF，脚本贴手写答案；模型只在写答案时调用一次。", *f_body, kInk3,
             MakeR(pad, hy + PX(56), PX(620), PX(22)), StringAlignmentNear, StringAlignmentNear, false);

    // 右上角：版本胶囊 + 当前 DPI（方便用户与排障确认）
    {
        wchar_t chipBuf[128];
        _snwprintf(chipBuf, 128, L"v1.0.1 · x64 · %d%% (%d dpi)", (int)(g_dpi * 100.0 / 96.0 + 0.5), g_dpi);
        wstring chip = chipBuf;
        RectF m;
        g.MeasureString(chip.c_str(), (INT)chip.size(), f_small, PointF(0, 0), &m);
        const int cw = (int)m.Width + PX(26), chh = PX(26);
        R cr = MakeR(W - pad - cw, hy + PX(4), cw, chh);
        FillRound(g, cr, chh / 2.0f, Color(255, 22, 22, 26));
        StrokeRound(g, cr, chh / 2.0f, kLine, 1.0f);
        DrawText(g, chip, *f_small, kInk2, cr, StringAlignmentCenter, StringAlignmentCenter, false);
    }

    const int leftW = W - pad * 2 - rightW - gap;
    const int x0 = pad, x1 = pad + leftW + gap;
    const int top = pad + PX(92);
    const int innerPad = PX(20);

    auto label = [&](const wstring& s, int x, int y) {
        DrawEyebrow(g, s, *f_mono_sm, kInk3, (float)x, (float)y, (float)PX(1.0));
    };

    // ---- 卡 A ----
    R cardA = MakeR(x0, top, leftW, PX(230));
    CardBack(g, cardA);
    DrawCardTitle(g, cardA, L"01", L"输入");

    label(L"试卷 PDF", cardA.x + innerPad, cardA.y + PX(30));
    if (Field* f = FindField(F_PDF)) {
        R fr = f->rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f->focused ? kLine2 : kLine, 1.0f);
        if (f_mono) {
            wstring shown = f->text.empty() ? f->placeholder : f->text;
            DrawText(g, shown, *f_mono, f->text.empty() ? Color(255, 96, 96, 102) : kInk2,
                     MakeR(fr.x + PX(12), fr.y, fr.w - PX(24), fr.h));
        }
    }
    if (Button* b = FindButton(B_PICK_PDF)) {
        if (b->hover) FillRound(g, b->rect, b->rect.h / 2.0f, kSurface2);
        StrokeRound(g, b->rect, b->rect.h / 2.0f, kLine2, 1.0f);
        DrawText(g, b->label, *f_btn, kInk, b->rect, StringAlignmentCenter, StringAlignmentCenter, false);
    }

    label(L"输出目录", cardA.x + innerPad, cardA.y + PX(115));
    if (Field* f = FindField(F_OUT)) {
        R fr = f->rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f->focused ? kLine2 : kLine, 1.0f);
        wstring shown = f->text.empty() ? f->placeholder : f->text;
        DrawText(g, shown, *f_mono, f->text.empty() ? Color(255, 96, 96, 102) : kInk2,
                 MakeR(fr.x + PX(12), fr.y, fr.w - PX(24), fr.h));
    }
    if (Button* b = FindButton(B_PICK_OUT)) {
        if (b->hover) FillRound(g, b->rect, b->rect.h / 2.0f, kSurface2);
        StrokeRound(g, b->rect, b->rect.h / 2.0f, kLine2, 1.0f);
        DrawText(g, b->label, *f_btn, kInk, b->rect, StringAlignmentCenter, StringAlignmentCenter, false);
    }

    label(L"随机种子 seed", cardA.x + innerPad, cardA.y + PX(196));
    if (Field* f = FindField(F_SEED)) {
        R fr = f->rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f->focused ? kLine2 : kLine, 1.0f);
        wstring shown = f->text.empty() ? f->placeholder : f->text;
        DrawText(g, shown, *f_mono, f->text.empty() ? Color(255, 96, 96, 102) : kInk2,
                 MakeR(fr.x + PX(12), fr.y, fr.w - PX(24), fr.h));
    }

    // ---- 卡 B ----
    const int bTop = top + PX(230) + gap;
    R cardB = MakeR(x0, bTop, leftW, H - pad - bTop);
    if (cardB.h > PX(120)) {
        CardBack(g, cardB);
        DrawCardTitle(g, cardB, L"02", L"进度与日志");
        {
            wstring cnt = std::to_wstring(g_step) + L" / " + std::to_wstring(g_steps);
            DrawText(g, cnt, *f_mono, kInk3, MakeR(cardB.x + cardB.w - PX(100), cardB.y + PX(16), PX(80), PX(20)),
                     StringAlignmentFar, StringAlignmentCenter, false);
            DrawText(g, g_step_text, *f_body, g_running ? kInk : kInk3,
                     MakeR(cardB.x + innerPad, cardB.y + PX(42), cardB.w - PX(120), PX(22)),
                     StringAlignmentNear, StringAlignmentNear);
            DrawProgressBar(g, MakeR(cardB.x + innerPad, cardB.y + PX(68), cardB.w - innerPad * 2, PX(6)),
                            g_pct / 100.0);
        }
        DrawLog(g);
    }

    // ---- 卡 C ----
    R cardC = MakeR(x1, top, rightW, PX(322));
    CardBack(g, cardC);
    DrawCardTitle(g, cardC, L"03", L"API 设置");
    label(L"服务地址 base_url", cardC.x + innerPad, cardC.y + PX(30));
    label(L"模型 model", cardC.x + innerPad, cardC.y + PX(86));
    label(L"API KEY", cardC.x + innerPad, cardC.y + PX(142));

    for (auto& f : g_fields) {
        if (f.id != F_BASE && f.id != F_MODEL && f.id != F_KEY) continue;
        R fr = f.rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f.focused ? kLine2 : kLine, 1.0f);

        wstring shown;
        if (f.text.empty()) {
            shown = f.placeholder;
        } else if (f.password && !f.revealed) {
            // 遮蔽：一个真实字符换一个圆点，长度按实际字数（不做固定长度掩盖）
            shown.assign(f.text.size() > 64 ? 64 : f.text.size(), L'\x2022');
        } else {
            shown = f.text;
        }
        const int rightPad = (f.id == F_KEY) ? PX(52) : 0;
        Color tc = f.text.empty() ? Color(255, 96, 96, 102) : kInk;
        DrawText(g, shown, (f.id == F_KEY && !f.password) ? *f_mono : *f_body, tc,
                 MakeR(fr.x + PX(12), fr.y, fr.w - PX(24) - rightPad, fr.h));

        if (f.focused && g_caret_on && !g_running) {
            Font* ff = (f.id == F_KEY && !f.password) ? f_mono : f_body;
            int cx = fr.x + PX(12);
            if (!shown.empty()) {
                RectF m;
                g.MeasureString(L"||||||||||", 10, ff, PointF(0, 0), &m);
                cx += (int)(m.Width / 10.0f * (float)shown.size());
                if (cx > fr.x + fr.w - PX(16)) cx = fr.x + fr.w - PX(16);
            }
            Pen pen(kInk, 1.4f);
            g.DrawLine(&pen, (REAL)cx, (REAL)(fr.y + PX(9)), (REAL)cx, (REAL)(fr.y + fr.h - PX(9)));
        }
    }

    if (Button* b = FindButton(B_EYE)) {
        if (b->hover) FillRound(g, b->rect, b->rect.h / 2.0f, kSurface2);
        Field* k = FindField(F_KEY);
        bool revealed = k && k->revealed;
        DrawText(g, revealed ? L"隐藏" : L"显示", *f_small, kInk3, b->rect,
                 StringAlignmentCenter, StringAlignmentCenter, false);
    }

    {
        DrawText(g, L"key 只存本机 %APPDATA%\\FreeHomework\\key.bin（DPAPI 加密）", *f_mono_sm,
                 Color(255, 110, 110, 118),
                 MakeR(cardC.x + innerPad, cardC.y + cardC.h - PX(62), cardC.w - innerPad * 2, PX(18)),
                 StringAlignmentNear, StringAlignmentCenter);
        DrawText(g, L"不编译进 exe、不写进仓库、不进任何产物。", *f_mono_sm, Color(255, 110, 110, 118),
                 MakeR(cardC.x + innerPad, cardC.y + cardC.h - PX(44), cardC.w - innerPad * 2, PX(18)),
                 StringAlignmentNear, StringAlignmentCenter);
    }

    // ---- 卡 D ----
    const int dTop = top + PX(322) + gap;
    R cardD = MakeR(x1, dTop, rightW, H - pad - dTop);
    if (cardD.h > PX(150)) {
        CardBack(g, cardD);
        DrawCardTitle(g, cardD, L"04", L"运行");

        if (Button* b = FindButton(B_START)) {
            Color bgc = b->disabled ? Color(255, 60, 60, 64) : (b->hover ? Color(255, 255, 255, 255) : kAccent);
            FillRound(g, b->rect, b->rect.h / 2.0f, bgc);
            DrawText(g, b->label, *f_btn, b->disabled ? Color(255, 130, 130, 135) : kAccentInk, b->rect,
                     StringAlignmentCenter, StringAlignmentCenter, false);
        }
        auto ghost = [&](BtnId id, bool danger = false) {
            Button* b = FindButton(id);
            if (!b) return;
            if (b->hover && !b->disabled) FillRound(g, b->rect, b->rect.h / 2.0f, kSurface2);
            StrokeRound(g, b->rect, b->rect.h / 2.0f, b->disabled ? kLine : kLine2, 1.0f);
            DrawText(g, b->label, *f_small, b->disabled ? Color(255, 110, 110, 116) : (danger ? kInk2 : kInk),
                     b->rect, StringAlignmentCenter, StringAlignmentCenter, false);
        };
        ghost(B_OPEN);
        ghost(B_STOP, true);

        if (Button* b = FindButton(B_SKIP)) {
            R box = MakeR(b->rect.x, b->rect.y + PX(4), PX(16), PX(16));
            bool on = g_skip_llm;
            FillRound(g, box, (float)PX(4), on ? kAccent : Color(255, 0, 0, 0));
            StrokeRound(g, box, (float)PX(4), on ? kAccent : kLine2, 1.0f);
            if (on) {
                Pen pen(kAccentInk, 1.8f);
                g.DrawLine(&pen, (REAL)(box.x + PX(4)), (REAL)(box.y + PX(8)),
                           (REAL)(box.x + PX(7)), (REAL)(box.y + PX(11)));
                g.DrawLine(&pen, (REAL)(box.x + PX(7)), (REAL)(box.y + PX(11)),
                           (REAL)(box.x + PX(12)), (REAL)(box.y + PX(5)));
            }
            DrawText(g, b->label, *f_small, kInk2,
                     MakeR(b->rect.x + PX(24), b->rect.y, b->rect.w - PX(24), PX(24)),
                     StringAlignmentNear, StringAlignmentCenter);
        }

        const int sy = cardD.y + cardD.h - PX(30);
        SolidBrush dot(g_status_bad ? kBad : (g_running ? Color(255, 240, 240, 240) : kOk));
        g.FillEllipse(&dot, (REAL)(cardD.x + innerPad), (REAL)(sy + PX(7)), (REAL)PX(6), (REAL)PX(6));
        DrawText(g, g_status, *f_mono_sm, g_status_bad ? kBad : kInk2,
                 MakeR(cardD.x + innerPad + PX(12), sy, cardD.w - PX(52), PX(20)),
                 StringAlignmentNear, StringAlignmentCenter);
    }
}

static void AppendLog(const wstring& line) {
    g_log.push_back(line);
    if (g_log.size() > 5000) g_log.erase(g_log.begin(), g_log.begin() + 1000);
    g_log_scroll = 0;
}

static void ReaderThread(HANDLE pipe) {
    std::string buf;
    char chunk[4096];
    DWORD got = 0;
    while (ReadFile(pipe, chunk, sizeof(chunk), &got, nullptr) && got > 0) {
        for (DWORD i = 0; i < got; ++i) {
            char c = chunk[i];
            if (c == '\n') {
                if (!buf.empty() && buf.back() == '\r') buf.pop_back();
                wstring w = U8toW(buf);
                buf.clear();
                if (w.empty()) continue;
                if (w.rfind(L"@@", 0) == 0) {
                    // @@STEP|i|n|text / @@PROGRESS|pct / @@DONE|dir / @@ERROR|msg / @@RUN_DIR|dir
                    if (w.rfind(L"@@STEP|", 0) == 0) {
                        auto* payload = new wstring(w.substr(7));
                        PostMessageW(g_hwnd, WM_APP_STEP, 0, (LPARAM)payload);
                        continue;
                    }
                    if (w.rfind(L"@@PROGRESS|", 0) == 0) {
                        int pct = _wtoi(w.c_str() + 11);
                        PostMessageW(g_hwnd, WM_APP_PCT, pct, 0);
                        continue;
                    }
                    if (w.rfind(L"@@DONE|", 0) == 0) {
                        auto* payload = new wstring(w.substr(7));
                        PostMessageW(g_hwnd, WM_APP_DONE, 1, (LPARAM)payload);
                        continue;
                    }
                    if (w.rfind(L"@@ERROR|", 0) == 0) {
                        auto* payload = new wstring(w.substr(8));
                        PostMessageW(g_hwnd, WM_APP_DONE, 0, (LPARAM)payload);
                        continue;
                    }
                    if (w.rfind(L"@@RUN_DIR|", 0) == 0) {
                        auto* payload = new wstring(w.substr(10));
                        PostMessageW(g_hwnd, WM_APP_LINE, 2, (LPARAM)payload);
                        continue;
                    }
                    continue;
                }
                auto* payload = new wstring(w);
                PostMessageW(g_hwnd, WM_APP_LINE, 1, (LPARAM)payload);
            } else {
                buf.push_back(c);
            }
        }
    }
    if (!buf.empty()) {
        auto* payload = new wstring(U8toW(buf));
        PostMessageW(g_hwnd, WM_APP_LINE, 1, (LPARAM)payload);
    }
    CloseHandle(pipe);
}

static void SetStatus(const wstring& s, bool bad = false) {
    g_status = s;
    g_status_bad = bad;
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

static wstring QuoteArg(const wstring& s) {
    if (s.find_first_of(L" \t\"") == wstring::npos) return s;
    wstring o = L"\"";
    for (wchar_t ch : s) { if (ch == L'"') o += L'\\'; o += ch; }
    o += L"\"";
    return o;
}


static void AddLogClear();

static void StartRun() {
    if (g_running) return;
    Field* pdf = FindField(F_PDF);
    if (!pdf || pdf->text.empty()) { SetStatus(L"先选一份 PDF", true); return; }
    if (!FileExists(pdf->text)) { SetStatus(L"这个 PDF 不存在", true); return; }
    if (!g_skip_llm) {
        Field* base = FindField(F_BASE);
        Field* model = FindField(F_MODEL);
        Field* key = FindField(F_KEY);
        if (!base || base->text.empty()) { SetStatus(L"没填 base_url", true); return; }
        if (!model || model->text.empty()) { SetStatus(L"没填 model", true); return; }
        if (!key || key->text.empty()) { SetStatus(L"没填 API key", true); return; }
        SaveConfig();
        if (!SaveKey(key->text)) SetStatus(L"key 保存失败（DPAPI），本次仍会用", true);
    } else {
        SaveConfig();
    }

    wstring outroot = g_outdir;
    if (Field* f = FindField(F_OUT)) if (!f->text.empty()) outroot = f->text;

    wstring py = AppPath(L"runtime\\python.exe");
    wstring script = AppPath(L"app\\tools\\gui_run.py");
    if (!FileExists(py)) { SetStatus(L"缺少 runtime\\python.exe，包不完整", true); return; }
    if (!FileExists(script)) { SetStatus(L"缺少 app\\tools\\gui_run.py，包不完整", true); return; }

    wstring cmd = QuoteArg(py) + L" -u " + QuoteArg(script) +
                  L" --pdf " + QuoteArg(pdf->text) +
                  L" --out-root " + QuoteArg(outroot) +
                  L" --config " + QuoteArg(Join(g_datadir, L"config.json"));
    if (Field* f = FindField(F_SEED)) {
        if (!f->text.empty()) cmd += L" --seed " + f->text;
    }
    if (g_skip_llm) {
        wstring ans = Join(pdf->text.substr(0, pdf->text.find_last_of(L"\\/")), L"answer.json");
        cmd += L" --skip-llm --answers " + QuoteArg(ans);
    }

    // 环境变量：key 只走内存 → 子进程环境块
    std::wstring envblock;
    {
        LPWCH env = GetEnvironmentStringsW();
        for (LPWCH p = env; *p; p += wcslen(p) + 1) {
            wstring kv(p);
            if (kv.rfind(L"HOMEWORK_LLM_API_KEY=", 0) == 0) continue;
            if (kv.rfind(L"PYTHONHOME=", 0) == 0) continue;
            if (kv.rfind(L"PYTHONPATH=", 0) == 0) continue;
            envblock += kv;
            envblock.push_back(L'\0');
        }
        FreeEnvironmentStringsW(env);
        Field* key = FindField(F_KEY);
        if (key && !key->text.empty()) {
            envblock += L"HOMEWORK_LLM_API_KEY=" + key->text;
            envblock.push_back(L'\0');
        }
        envblock += L"PYTHONUTF8=1";
        envblock.push_back(L'\0');
        envblock += L"PYTHONIOENCODING=utf-8";
        envblock.push_back(L'\0');
        envblock.push_back(L'\0');
    }

    SECURITY_ATTRIBUTES sa{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
    HANDLE rd = nullptr, wr = nullptr;
    if (!CreatePipe(&rd, &wr, &sa, 0)) { SetStatus(L"创建管道失败", true); return; }
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    si.hStdOutput = wr;
    si.hStdError = wr;
    si.hStdInput = nullptr;
    PROCESS_INFORMATION pi{};

    vector<wchar_t> cmdline(cmd.begin(), cmd.end());
    cmdline.push_back(L'\0');

    BOOL ok = CreateProcessW(nullptr, cmdline.data(), nullptr, nullptr, TRUE,
                             CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                             (LPVOID)envblock.c_str(), g_appdir.c_str(), &si, &pi);
    CloseHandle(wr);
    if (!envblock.empty()) SecureZeroMemory(&envblock[0], envblock.size() * sizeof(wchar_t));
    if (!ok) {
        CloseHandle(rd);
        SetStatus(L"启动 Python 失败（错误 " + std::to_wstring(GetLastError()) + L"）", true);
        return;
    }

    g_proc = pi.hProcess;
    CloseHandle(pi.hThread);
    g_running = true;
    g_kill = false;
    g_pct = 0;
    g_step = 0;
    g_step_text = L"启动中…";
    g_run_dir.clear();
    AddLogClear();
    g_reader = new std::thread(ReaderThread, rd);

    if (Button* b = FindButton(B_START)) b->disabled = true;
    if (Button* b = FindButton(B_STOP)) b->disabled = false;
    SetStatus(L"运行中…");
}

static void OnExitMessage(int code) {
    g_running = false;
    if (g_reader) { g_reader->join(); delete g_reader; g_reader = nullptr; }
    if (g_proc) { CloseHandle(g_proc); g_proc = nullptr; }
    if (Button* b = FindButton(B_START)) b->disabled = false;
    if (Button* b = FindButton(B_STOP)) b->disabled = true;
    if (code == 0) {
        g_pct = 100;
        g_step = g_steps;
        g_step_text = L"完成";
        SetStatus(L"完成，产物已生成");
    } else if (g_kill) {
        SetStatus(L"已停止", true);
        g_step_text = L"已停止";
    } else {
        SetStatus(L"失败，看日志最后几行", true);
        g_step_text = L"失败";
    }
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

// Windows 命令行参数引用：含空格/引号时加引号并转义
static void AddLogClear() {
    g_log.clear();
    g_log_scroll = 0;
}

static void StopRun() {
    if (!g_running || !g_proc) return;
    g_kill = true;
    TerminateProcess(g_proc, 9);
}

static void OpenOutDir() {
    wstring target = g_run_dir;
    if (target.empty()) {
        Field* f = FindField(F_OUT);
        target = (f && !f->text.empty()) ? f->text : g_outdir;
    }
    if (!FileExists(target)) EnsureDir(target);
    // 记一行日志：出问题时能确认到底把哪个目录交给了资源管理器
    {
        SYSTEMTIME st;
        GetLocalTime(&st);
        wchar_t line[1200];
        _snwprintf(line, 1200, L"%04d-%02d-%02d %02d:%02d:%02d  open %s\r\n",
                   st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond, target.c_str());
        HANDLE h = CreateFileW(Join(g_datadir, L"open.log").c_str(), FILE_APPEND_DATA, FILE_SHARE_READ,
                               nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (h != INVALID_HANDLE_VALUE) {
            std::string u8 = WtoU8(line);
            DWORD wrote = 0;
            WriteFile(h, u8.data(), (DWORD)u8.size(), &wrote, nullptr);
            CloseHandle(h);
        }
    }
    ShellExecuteW(nullptr, L"open", target.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
}

// ---------------------------------------------------------------- 交互

static void PickFile() {
    wchar_t buf[MAX_PATH * 4] = L"";
    OPENFILENAMEW ofn{};
    ofn.lStructSize = sizeof(ofn);
    ofn.hwndOwner = g_hwnd;
    ofn.lpstrFilter = L"PDF 文件\0*.pdf\0所有文件\0*.*\0";
    ofn.lpstrFile = buf;
    ofn.nMaxFile = MAX_PATH * 4;
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
    ofn.lpstrTitle = L"选择试卷 PDF";
    if (GetOpenFileNameW(&ofn)) {
        if (Field* f = FindField(F_PDF)) { f->text = buf; f->caret = (int)f->text.size(); }
        SetStatus(L"已选择 PDF");
    }
}

static void PickOutDir() {
    BROWSEINFOW bi{};
    bi.hwndOwner = g_hwnd;
    bi.lpszTitle = L"选择输出根目录";
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE;
    LPITEMIDLIST idl = SHBrowseForFolderW(&bi);
    if (!idl) return;
    wchar_t path[MAX_PATH] = L"";
    if (SHGetPathFromIDListW(idl, path)) {
        if (Field* f = FindField(F_OUT)) { f->text = path; f->caret = (int)f->text.size(); }
        SetStatus(L"输出目录已更新");
    }
    CoTaskMemFree(idl);
}

static void InsertClipboard(Field* f) {
    if (!OpenClipboard(g_hwnd)) return;
    HANDLE h = GetClipboardData(CF_UNICODETEXT);
    if (h) {
        auto* p = (wchar_t*)GlobalLock(h);
        if (p) {
            wstring add(p);
            GlobalUnlock(h);
            for (wchar_t& ch : add) if (ch == L'\r' || ch == L'\n') ch = L' ';
            f->text += add;
            f->caret = (int)f->text.size();
        }
    }
    CloseClipboard();
}

static void OnChar(wchar_t ch) {
    Field* f = nullptr;
    for (auto& x : g_fields) if (x.focused) f = &x;
    if (!f) return;
    if (ch == 8) { if (!f->text.empty()) { f->text.pop_back(); f->caret = (int)f->text.size(); } }
    else if (ch >= 32 && ch != 127) {
        if (f->text.size() < f->maxlen) { f->text.push_back(ch); f->caret = (int)f->text.size(); }
    }
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

static void FocusField(FieldId id) {
    for (auto& f : g_fields) f.focused = (f.id == id);
    g_caret_on = true;
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

static void HandleClick(int x, int y) {
    for (auto& b : g_buttons) {
        if (b.rect.hit(x, y)) {
            if (b.disabled) return;
            switch (b.id) {
                case B_PICK_PDF: PickFile(); break;
                case B_PICK_OUT: PickOutDir(); break;
                case B_EYE: {
                    Field* k = FindField(F_KEY);
                    if (k) k->revealed = !k->revealed;
                    break;
                }
                case B_START: StartRun(); break;
                case B_OPEN: OpenOutDir(); break;
                case B_STOP: StopRun(); break;
                case B_SKIP:
                    g_skip_llm = !g_skip_llm;
                    SetStatus(g_skip_llm ? L"将复用 PDF 同目录的 answer.json，不调模型" : L"就绪");
                    break;
            }
            InvalidateRect(g_hwnd, nullptr, FALSE);
            return;
        }
    }
    for (auto& f : g_fields) {
        if (f.rect.hit(x, y)) {
            FocusField(f.id);
            f.caret = (int)f.text.size();
            return;
        }
    }
    for (auto& f : g_fields) f.focused = false;
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

static void UpdateHover(int x, int y) {
    bool changed = false;
    for (auto& b : g_buttons) {
        bool h = b.rect.hit(x, y) && !b.disabled;
        if (h != b.hover) { b.hover = h; changed = true; }
    }
    if (changed) InvalidateRect(g_hwnd, nullptr, FALSE);
}

static void UpdateHoverCursor() {
    POINT p;
    GetCursorPos(&p);
    ScreenToClient(g_hwnd, &p);
    const int x = p.x, y = p.y;
    bool hand = false;
    for (auto& b : g_buttons) if (b.rect.hit(x, y) && !b.disabled) hand = true;
    for (auto& f : g_fields) if (f.rect.hit(x, y)) SetCursor(LoadCursorW(nullptr, IDC_IBEAM));
    if (hand) SetCursor(LoadCursorW(nullptr, IDC_HAND));
}

// ---------------------------------------------------------------- 字体

// 字体只用包内 fonts/ 里的文件，通过两种机制都挂上：
//   - AddFontResourceExW(FR_PRIVATE)：让 GDI / 系统对话框也能用，作用域仅本进程
//   - PrivateFontCollection::AddFontFile：GDI+ 走这一条（GDI+ 不认 FR_PRIVATE 注册结果）
// 两者都不写系统字体目录、不需要管理员权限、不依赖用户机器装没装霞鹜文楷。
static vector<wstring> g_fontFiles;

static bool RegisterPrivateFont(const wstring& path) {
    if (!FileExists(path)) return false;
    bool ok = AddFontResourceExW(path.c_str(), FR_PRIVATE | FR_NOT_ENUM, nullptr) > 0;
    if (g_pfc.AddFontFile(path.c_str()) == Ok) ok = true;
    if (ok) g_fontFiles.push_back(path);
    return ok;
}

static void LoadFonts() {
    static bool once = false;
    if (!once) {
        once = true;
        RegisterPrivateFont(AppPath(L"fonts\\LXGWWenKai-Regular.ttf"));
        RegisterPrivateFont(AppPath(L"fonts\\LXGWWenKaiMono-Regular.ttf"));
    }

    const wchar_t* sans = L"LXGW WenKai";
    const wchar_t* mono = L"LXGW WenKai Mono";
    {
        FontFamily fam(sans, &g_pfc);
        g_custom_fonts = fam.IsAvailable();
    }
    if (!g_custom_fonts) {
        // 包内字体缺失时的兜底：中文 Windows 一定有的雅黑，绝不会出豆腐块
        sans = L"Microsoft YaHei";
        mono = L"Consolas";
    } else {
        FontFamily mf(mono, &g_pfc);
        if (!mf.IsAvailable()) mono = sans;
    }

    // 关键：字号 = 逻辑字号 × 当前 DPI / 96，直接得到物理像素高，
    // 不做任何后置缩放 —— 这是"清晰"的根本。
    const double s = g_dpi / 96.0;
    auto px = [&](double logical) { return (float)(logical * s); };

    delete f_h1; delete f_h2; delete f_body; delete f_small; delete f_mono; delete f_mono_sm; delete f_btn;
    f_h1 = new Font(sans, px(26), FontStyleRegular, UnitPixel);
    f_h2 = new Font(sans, px(15), FontStyleRegular, UnitPixel);
    f_body = new Font(sans, px(13), FontStyleRegular, UnitPixel);
    f_small = new Font(sans, px(12), FontStyleRegular, UnitPixel);
    f_btn = new Font(sans, px(13), FontStyleRegular, UnitPixel);
    f_mono = new Font(mono, px(12), FontStyleRegular, UnitPixel);
    f_mono_sm = new Font(mono, px(11), FontStyleRegular, UnitPixel);
}

// ---------------------------------------------------------------- 窗口过程

static RECT rc_tmp{};
static int g_reqW = 0, g_reqH = 0;
static bool g_dpiForced = false;   // --dpi 覆盖时不跟随监视器   // --size / --screen 指定的目标客户区（0=自动）

// 给定"屏幕可用工作区"，算出窗口客户区初始尺寸。
// 这条公式就是真实运行时用的那条：设计尺寸按 DPI 放大 → 夹到工作区 → 保底最小尺寸。
static void ComputeInitialSize(int availW, int availH, int* outW, int* outH) {
    int w = PX(DESIGN_W), h = PX(DESIGN_H);
    const int maxW = availW - PX(40), maxH = availH - PX(80);
    if (maxW > 200 && w > maxW) w = maxW;
    if (maxH > 200 && h > maxH) h = maxH;
    if (w < PX(880)) w = PX(880);
    if (h < PX(620)) h = PX(620);
    if (availW > 200 && w > availW) w = availW;
    if (availH > 200 && h > availH) h = availH;
    *outW = w;
    *outH = h;
}

static LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
        case WM_CREATE: {
            g_hwnd = hwnd;
            DragAcceptFiles(hwnd, TRUE);
            SetTimer(hwnd, 1, 500, nullptr);   // 光标闪烁
            return 0;
        }
        case WM_TIMER: {
            g_caret_on = !g_caret_on;
            bool anyFocus = false;
            for (auto& f : g_fields) if (f.focused) anyFocus = true;
            if (anyFocus) InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_ERASEBKGND:
            return 1;
        case WM_PRINTCLIENT: {
            // 画到调用方给的 DC（PrintWindow / 截图工具靠它拿到完整画面）
            HDC dc = (HDC)wp;
            RECT cr;
            GetClientRect(hwnd, &cr);
            if (cr.right > 0 && cr.bottom > 0) Paint(dc, cr.right, cr.bottom);
            return 0;
        }
        case WM_PAINT: {
            PAINTSTRUCT ps;
            HDC hdc = BeginPaint(hwnd, &ps);
            RECT rc;
            GetClientRect(hwnd, &rc);
            // 用 32bpp DIB 做后台缓冲：CreateCompatibleBitmap 常拿到 24bpp，
            // GDI+ 在上面会**关掉 ClearType**（文字变灰变糊）——这是之前不锐利的元凶之一。
            {
                BITMAPINFO bi{};
                bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
                bi.bmiHeader.biWidth = rc.right;
                bi.bmiHeader.biHeight = -rc.bottom;   // 自顶向下
                bi.bmiHeader.biPlanes = 1;
                bi.bmiHeader.biBitCount = 32;
                bi.bmiHeader.biCompression = BI_RGB;

                void* bits = nullptr;
                HDC mem = CreateCompatibleDC(hdc);
                HBITMAP dib = CreateDIBSection(mem, &bi, DIB_RGB_COLORS, &bits, nullptr, 0);
                if (dib && bits) {
                    HBITMAP old = (HBITMAP)SelectObject(mem, dib);
                    Paint(mem, rc.right, rc.bottom);
                    BitBlt(hdc, 0, 0, rc.right, rc.bottom, mem, 0, 0, SRCCOPY);
                    SelectObject(mem, old);
                    DeleteObject(dib);
                } else {
                    Paint(hdc, rc.right, rc.bottom);   // 退化：直接画
                }
                DeleteDC(mem);
            }
            EndPaint(hwnd, &ps);
            return 0;
        }
        case WM_SIZE: {
            g_W = LOWORD(lp);
            g_H = HIWORD(lp);
            Layout();
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_GETMINMAXINFO: {
            auto* mmi = (MINMAXINFO*)lp;
            // 最小尺寸按当前 DPI 换算，避免用户把窗口拖到卡片互相压死
            RECT r{0, 0, PX(880), PX(620)};
            AdjustWindowRectEx(&r, WS_OVERLAPPEDWINDOW, FALSE, 0);
            mmi->ptMinTrackSize.x = r.right - r.left;
            mmi->ptMinTrackSize.y = r.bottom - r.top;
            return 0;
        }
        case WM_DPICHANGED: {
            // 拖到另一块不同 DPI 的显示器：重建字体、重排布局、按系统建议尺寸调整窗口
            g_dpi = HIWORD(wp);
            if (g_dpi < 96) g_dpi = 96;
            LoadFonts();
            auto* sug = (RECT*)lp;
            SetWindowPos(hwnd, nullptr, sug->left, sug->top,
                         sug->right - sug->left, sug->bottom - sug->top,
                         SWP_NOZORDER | SWP_NOACTIVATE);
            GetClientRect(hwnd, &rc_tmp);
            g_W = rc_tmp.right;
            g_H = rc_tmp.bottom;
            Layout();
            InvalidateRect(hwnd, nullptr, TRUE);
            return 0;
        }
        case WM_MOUSEMOVE:
            UpdateHover(GET_X_LPARAM(lp), GET_Y_LPARAM(lp));
            return 0;
        case WM_SETCURSOR:
            UpdateHoverCursor();
            return TRUE;
        case WM_LBUTTONUP:
            HandleClick(GET_X_LPARAM(lp), GET_Y_LPARAM(lp));
            return 0;
        case WM_CHAR:
            if (g_running) return 0;
            OnChar((wchar_t)wp);
            return 0;
        case WM_KEYDOWN: {
            if (wp == VK_RETURN) { if (!g_running) StartRun(); return 0; }
            if ((GetKeyState(VK_CONTROL) & 0x8000) && (wp == 'V')) {
                for (auto& f : g_fields) if (f.focused) InsertClipboard(&f);
                InvalidateRect(hwnd, nullptr, FALSE);
                return 0;
            }
            return 0;
        }
        case WM_MOUSEWHEEL: {
            int delta = GET_WHEEL_DELTA_WPARAM(wp);
            g_log_scroll += (delta > 0 ? 3 : -3);
            int maxScroll = (int)g_log.size();
            if (g_log_scroll < 0) g_log_scroll = 0;
            if (g_log_scroll > maxScroll) g_log_scroll = maxScroll;
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_DROPFILES: {
            HDROP hd = (HDROP)wp;
            wchar_t path[MAX_PATH * 4] = L"";
            if (DragQueryFileW(hd, 0, path, MAX_PATH * 4)) {
                wstring p(path);
                if (p.size() > 4 && _wcsicmp(p.c_str() + p.size() - 4, L".pdf") == 0) {
                    if (Field* f = FindField(F_PDF)) { f->text = p; f->caret = (int)p.size(); }
                    SetStatus(L"已拖入 PDF");
                } else {
                    SetStatus(L"只支持 .pdf", true);
                }
            }
            DragFinish(hd);
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_APP_LINE: {
            auto* s = (wstring*)lp;
            if (s) {
                if (wp == 2) g_run_dir = *s;
                else AppendLog(*s);
                delete s;
            }
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_APP_STEP: {
            auto* s = (wstring*)lp;
            if (s) {
                // "i|n|text"
                size_t p1 = s->find(L'|');
                size_t p2 = s->find(L'|', p1 + 1);
                if (p1 != wstring::npos && p2 != wstring::npos) {
                    g_step = _wtoi(s->substr(0, p1).c_str());
                    g_steps = _wtoi(s->substr(p1 + 1, p2 - p1 - 1).c_str());
                    g_step_text = s->substr(p2 + 1);
                }
                delete s;
            }
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_APP_PCT: {
            g_pct = (int)wp;
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_APP_DONE: {
            auto* s = (wstring*)lp;
            wstring msg = s ? *s : L"";
            delete s;
            int code = (int)wp;
            if (code == 0) {
                if (!msg.empty()) g_run_dir = msg;
                OnExitMessage(0);
            } else {
                if (!msg.empty()) AppendLog(L"[失败] " + msg);
                OnExitMessage(1);
            }
            return 0;
        }
        case WM_CLOSE: {
            if (g_running) {
                int r = MessageBoxW(hwnd, L"任务还在跑，强行关掉？", L"Free Homework", MB_YESNO | MB_ICONQUESTION);
                if (r != IDYES) return 0;
                StopRun();
            }
            if (g_reader) { g_reader->detach(); g_reader = nullptr; }
            DestroyWindow(hwnd);
            return 0;
        }
        case WM_DESTROY:
            KillTimer(hwnd, 1);
            PostQuitMessage(0);
            return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

// ---------------------------------------------------------------- 入口

static wstring ExeDir() {
    wchar_t buf[MAX_PATH * 2];
    GetModuleFileNameW(nullptr, buf, MAX_PATH * 2);
    wstring p(buf);
    size_t k = p.find_last_of(L"\\/");
    return k == wstring::npos ? L"." : p.substr(0, k);
}


// ---------------------------------------------------------------- DPI 感知
// 三级降级：Per-Monitor V2（Win10 1703+）→ Per-Monitor（Win8.1）→ System（Win7）。
// 全部用 GetProcAddress 动态取，避免老系统上导入失败直接起不来。
static void EnableDpiAwareness() {
    HMODULE user32 = GetModuleHandleW(L"user32.dll");
    if (user32) {
        typedef BOOL(WINAPI * PFN_SPDAC)(HANDLE);
        auto setCtx = (PFN_SPDAC)GetProcAddress(user32, "SetProcessDpiAwarenessContext");
        if (setCtx && setCtx((HANDLE)-4)) return;   // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    }
    HMODULE shcore = LoadLibraryW(L"shcore.dll");
    if (shcore) {
        typedef HRESULT(WINAPI * PFN_SPDA)(int);
        auto setAware = (PFN_SPDA)GetProcAddress(shcore, "SetProcessDpiAwareness");
        if (setAware && SUCCEEDED(setAware(2))) return;   // PROCESS_PER_MONITOR_DPI_AWARE
    }
    SetProcessDPIAware();
}

// 取某个窗口/点所在监视器的 DPI；老系统上回退成系统 DPI
static int DpiForWindow(HWND hwnd) {
    HMODULE user32 = GetModuleHandleW(L"user32.dll");
    if (user32) {
        typedef UINT(WINAPI * PFN_DFW)(HWND);
        auto fn = (PFN_DFW)GetProcAddress(user32, "GetDpiForWindow");
        if (fn) {
            UINT d = fn(hwnd);
            if (d >= 96) return (int)d;
        }
    }
    HDC dc = GetDC(nullptr);
    int d = GetDeviceCaps(dc, LOGPIXELSX);
    ReleaseDC(nullptr, dc);
    return d >= 96 ? d : 96;
}

static int DpiForMonitorOfWindow(HWND hwnd) {
    HMONITOR mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
    HMODULE shcore = LoadLibraryW(L"shcore.dll");
    if (shcore) {
        typedef HRESULT(WINAPI * PFN_GDFM)(HMONITOR, int, UINT*, UINT*);
        auto fn = (PFN_GDFM)GetProcAddress(shcore, "GetDpiForMonitor");
        if (fn) {
            UINT x = 96, y = 96;
            if (SUCCEEDED(fn(mon, 0 /* MDT_EFFECTIVE_DPI */, &x, &y)) && x >= 96) return (int)x;
        }
    }
    return DpiForWindow(hwnd);
}

// ---------------------------------------------------------------- 截图模式（--screenshot）
// 用途：在没有交互桌面的环境（例如通过 SSH 的 session 0）里拿到"真机真实渲染"的界面图。
// 做法：把界面画进内存位图，用 GDI+ 存成 PNG，然后退出。不影响正常双击运行。
static int GetEncoderClsid(const wchar_t* mime, CLSID* out) {
    UINT num = 0, size = 0;
    Gdiplus::GetImageEncodersSize(&num, &size);
    if (size == 0) return -1;
    std::vector<BYTE> buf(size);
    auto* codecs = (ImageCodecInfo*)buf.data();
    Gdiplus::GetImageEncoders(num, size, codecs);
    for (UINT i = 0; i < num; ++i) {
        if (wcscmp(codecs[i].MimeType, mime) == 0) { *out = codecs[i].Clsid; return (int)i; }
    }
    return -1;
}

static bool RenderToPng(const wstring& path) {
    int pw = g_W;
    int ph = g_H;
    if (pw <= 0 || ph <= 0) return false;
    HDC screen = GetDC(nullptr);
    HDC mem = CreateCompatibleDC(screen);
    BITMAPINFO bi{};
    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth = pw;
    bi.bmiHeader.biHeight = -ph;
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    bi.bmiHeader.biCompression = BI_RGB;
    void* bits = nullptr;
    HBITMAP dib = CreateDIBSection(mem, &bi, DIB_RGB_COLORS, &bits, nullptr, 0);
    if (!dib || !bits) { DeleteDC(mem); ReleaseDC(nullptr, screen); return false; }
    HBITMAP old = (HBITMAP)SelectObject(mem, dib);
    // 先铺成不透明底，再画（否则透明像素会让 ClearType 失效）
    memset(bits, 0, (size_t)pw * ph * 4);
    Paint(mem, pw, ph);
    SelectObject(mem, old);

    Gdiplus::Bitmap out(dib, nullptr);
    CLSID png;
    bool ok = GetEncoderClsid(L"image/png", &png) >= 0 && out.Save(path.c_str(), &png, nullptr) == Ok;

    DeleteObject(dib);
    DeleteDC(mem);
    ReleaseDC(nullptr, screen);
    return ok;
}

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE, LPWSTR lpCmdLine, int) {
    // 必须在任何窗口/字体创建之前声明 DPI 感知，否则系统会先给我们一张位图拉伸
    EnableDpiAwareness();

    GdiplusStartupInput gsi;
    ULONG_PTR token = 0;
    GdiplusStartup(&token, &gsi, nullptr);

    OleInitialize(nullptr);

    g_appdir = ExeDir();
    g_outdir = Join(g_appdir, L"out");
    g_datadir = Join(EnvStr(L"APPDATA").empty() ? g_appdir : EnvStr(L"APPDATA"), L"FreeHomework");
    EnsureDir(g_datadir);
    EnsureDir(g_outdir);

    {
        HDC screen = GetDC(nullptr);
        g_dpi = GetDeviceCaps(screen, LOGPIXELSX);
        ReleaseDC(nullptr, screen);
        if (g_dpi < 96) g_dpi = 96;
    }
    LoadFonts();
    InitModels();

    g_buttons.push_back({B_PICK_PDF, L"选择…", {}, false, false, false, false, false});
    g_buttons.push_back({B_PICK_OUT, L"更改…", {}, false, false, false, false, false});
    g_buttons.push_back({B_EYE, L"显示", {}, false, false, true, false, false});
    g_buttons.push_back({B_START, L"开始处理", {}, true, false, false, false, false});
    g_buttons.push_back({B_OPEN, L"打开产物目录", {}, false, false, false, false, false});
    g_buttons.push_back({B_STOP, L"停止", {}, false, true, false, false, false});
    g_buttons.push_back({B_SKIP, L"跳过模型，复用 PDF 同目录的 answer.json", {}, false, false, false, false, false});

    LoadConfig();

    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.style = CS_HREDRAW | CS_VREDRAW;
    wc.lpfnWndProc = WndProc;
    wc.hInstance = hInst;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.hIcon = LoadIconW(hInst, MAKEINTRESOURCEW(1));
    wc.hIconSm = wc.hIcon;
    wc.lpszClassName = L"FreeHomeworkWnd";
    wc.hbrBackground = nullptr;
    RegisterClassExW(&wc);

    // 命令行覆盖（给多分辨率取证 / 排障用）：--dpi 144 --size 2560x1440
    {
        wstring cmd = lpCmdLine ? lpCmdLine : L"";
        size_t k = cmd.find(L"--dpi ");
        if (k != wstring::npos) {
            int d = _wtoi(cmd.c_str() + k + 6);
            if (d >= 96 && d <= 480) { g_dpi = d; g_dpiForced = true; LoadFonts(); }
        }
        k = cmd.find(L"--size ");
        if (k != wstring::npos) {
            int cw = 0, chh = 0;
            if (swscanf_s(cmd.c_str() + k + 7, L"%dx%d", &cw, &chh) == 2 && cw > 200 && chh > 200) {
                g_reqW = cw;
                g_reqH = chh;
            }
        }
        // --screen WxH：假装屏幕工作区这么大（多分辨率取证用，走的是同一套尺寸公式）
        k = cmd.find(L"--screen ");
        if (k != wstring::npos) {
            int sw = 0, sh = 0;
            if (swscanf_s(cmd.c_str() + k + 9, L"%dx%d", &sw, &sh) == 2 && sw > 200 && sh > 200) {
                ComputeInitialSize(sw, sh, &g_reqW, &g_reqH);
            }
        }
    }

    // 初始尺寸：设计尺寸按当前 DPI 放大，再夹到监视器工作区内（4K@100% 也不会顶满屏）
    int winW = 0, winH = 0;
    if (g_reqW > 0 && g_reqH > 0) {
        winW = g_reqW;
        winH = g_reqH;
    } else {
        MONITORINFO mi{};
        mi.cbSize = sizeof(mi);
        HMONITOR mon = MonitorFromPoint(POINT{0, 0}, MONITOR_DEFAULTTOPRIMARY);
        if (!GetMonitorInfoW(mon, &mi)) { mi.rcWork = RECT{0, 0, 1920, 1080}; }
        ComputeInitialSize(mi.rcWork.right - mi.rcWork.left, mi.rcWork.bottom - mi.rcWork.top, &winW, &winH);
    }
    RECT rc{0, 0, winW, winH};
    AdjustWindowRectEx(&rc, WS_OVERLAPPEDWINDOW, FALSE, 0);

    HWND hwnd = CreateWindowExW(0, wc.lpszClassName, L"Free Homework · 作业自动作答",
                                WS_OVERLAPPEDWINDOW, CW_USEDEFAULT, CW_USEDEFAULT,
                                rc.right - rc.left, rc.bottom - rc.top, nullptr, nullptr, hInst, nullptr);
    if (!hwnd) return 1;

    // 上面用的是系统 DPI 做初估；窗口落到具体监视器后，用它自己的 DPI 校正一次。
    // （多显示器不同 DPI 时这一步才是"窗口一开始就清晰"的关键，不等用户拖动才触发 WM_DPICHANGED）
    if (!g_dpiForced) {
        const int mdpi = DpiForMonitorOfWindow(hwnd);
        if (mdpi != g_dpi) {
            g_dpi = mdpi;
            LoadFonts();
            if (g_reqW == 0 || g_reqH == 0) {
                MONITORINFO mi{};
                mi.cbSize = sizeof(mi);
                HMONITOR mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
                if (GetMonitorInfoW(mon, &mi)) {
                    int cw = 0, chh = 0;
                    ComputeInitialSize(mi.rcWork.right - mi.rcWork.left, mi.rcWork.bottom - mi.rcWork.top, &cw, &chh);
                    RECT wr{0, 0, cw, chh};
                    AdjustWindowRectEx(&wr, WS_OVERLAPPEDWINDOW, FALSE, 0);
                    SetWindowPos(hwnd, nullptr, 0, 0, wr.right - wr.left, wr.bottom - wr.top,
                                 SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
                }
            }
        }
    }

    // Win10 1809+ 深色标题栏
    {
        BOOL dark = TRUE;
        typedef HRESULT(WINAPI * PFN)(HWND, DWORD, LPCVOID, DWORD);
        HMODULE dwm = LoadLibraryW(L"dwmapi.dll");
        if (dwm) {
            auto fn = (PFN)GetProcAddress(dwm, "DwmSetWindowAttribute");
            if (fn) fn(hwnd, 20, &dark, sizeof(dark));   // DWMWA_USE_IMMERSIVE_DARK_MODE
        }
    }

    GetClientRect(hwnd, &rc);
    g_W = rc.right;
    g_H = rc.bottom;

    // --screenshot <路径>：只出图不显示窗口，给无交互桌面的环境取证用
    {
        wstring cmd = lpCmdLine ? lpCmdLine : L"";
        size_t k = cmd.find(L"--screenshot ");
        if (k != wstring::npos) {
            wstring path = cmd.substr(k + 13);
            while (!path.empty() && (path.front() == L'"' || path.front() == L' ')) path.erase(path.begin());
            while (!path.empty() && (path.back() == L'"' || path.back() == L' ' || path.back() == L'\r')) path.pop_back();
            Layout();
            bool ok = RenderToPng(path);
            // 把实际出图尺寸写进同目录的 .txt，避免"图多大"靠猜
            {
                wstring info = path + L".txt";
                HANDLE h = CreateFileW(info.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                                       FILE_ATTRIBUTE_NORMAL, nullptr);
                if (h != INVALID_HANDLE_VALUE) {
                    char buf[256];
                    int n = _snprintf_s(buf, sizeof(buf), _TRUNCATE,
                                        "client=%dx%d dpi=%d scale=%d%% ok=%d\r\n",
                                        g_W, g_H, g_dpi, (int)(g_dpi * 100.0 / 96.0 + 0.5), (int)ok);
                    DWORD wrote = 0;
                    if (n > 0) WriteFile(h, buf, (DWORD)n, &wrote, nullptr);
                    CloseHandle(h);
                }
            }
            GdiplusShutdown(token);
            return ok ? 0 : 3;
        }
    }
    Layout();
    ShowWindow(hwnd, SW_SHOW);
    UpdateWindow(hwnd);

    MSG m;
    while (GetMessageW(&m, nullptr, 0, 0) > 0) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }

    GdiplusShutdown(token);
    return 0;
}