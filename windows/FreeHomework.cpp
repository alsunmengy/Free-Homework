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
#include <map>
#include <algorithm>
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
// --- 渲染/取证开关（DrawText 在文件前部，这些要先行声明）---
static int g_pxMode = -1;                     // -1 = 用默认；0..3 = PixelOffsetMode 实测档位
static int g_snapText = -1;                   // -1 = 默认；0/1 = 文字矩形原点是否对齐整像素
static wstring g_dumpLayoutPath;              // --dump-layout 目标文件（空 = 不记录）
static vector<wstring> g_dumpItems;            // 已绘制的文字项（矩形 + 实测尺寸）
static bool g_lastClamped = false;             // 截图尺寸是否被夹到"最小可用尺寸"

static const Color kOk(255, 120, 220, 160);
static const Color kBad(255, 240, 120, 120);

static const int RADIUS_CARD = 16;
static const int RADIUS_FIELD = 10;

// 两套排版度量（单位仍是 96dpi 逻辑像素，绘制时再 PX()）。
// 为什么要有两套：4K@250% 的逻辑工作区有 1536×864，1080p@250% 只有 768×432。
// 只有一套 28px 边距 + 340px 右栏的版式，后者的空间根本装不下 —— 于是要么压字要么超屏。
// 紧凑版把边距/栏宽/字号基准整体收一档（字号仍按 DPI 真实创建，不是位图缩放，所以不糊）。
struct Metrics {
    int pad, gap, rightW;
    int cardAh, cardCh;          // 卡 A / 卡 C 固定高度
    int fieldH;                  // 输入框高
    int innerPad;                // 卡片内边距
    int btnBig, btnMid, btnSmall;
    double fH1, fH2, fBody, fSmall, fBtn, fMono, fMonoSm;
    int rowGap;                  // 同一张卡里"行与行"的间距
    int lblGap;                  // 标签与它下面输入框的间距
    int needW, needH;            // 完整显示所需的最小客户区（由下面的 MakeMetrics 算出）
};

// 实测出来的"一行标签"的实际像素高（由 MeasureTextMetrics() 在 LoadFonts 之后填）。
// 排版一律用它算行高，不写死 18/22 这种"看着大概够"的数字。
static int g_lblH = 0;
static int g_bodyH = 0;
// 每行"标签"的 y（Layout 算出来，Paint 直接用，保证两边不会各算一套）
// 输入框内文字的水平内缩（逻辑像素）。标签也用它 —— 两者必须同源，
// 否则"标签比框内文字偏左 12px"这种错位在每一行都存在（真机截图实测到）。
static const int FIELD_INSET = 12;
static int g_rowA[3] = {0, 0, 0};
static int g_rowC[3] = {0, 0, 0};
// 标签矩形（值在 R 定义之后声明）

static Metrics M{};
static bool g_uiCompact = false;

// GDI+ 的 Font 不暴露族名，重建"缩水版"时要知道用哪个族，所以建字号时登记一次。
static std::map<Font*, wstring> g_fontFamilyOf;
static const wchar_t* g_sansName = L"Microsoft YaHei";
static const wchar_t* g_monoName = L"Consolas";

static Metrics MakeMetrics(bool compact) {
    Metrics m{};
    if (!compact) {
        m.pad = 28; m.gap = 20; m.rightW = 360; m.rowGap = 28; m.lblGap = 8;
        // 只作为 needH 的估算；真正绘制高度由 Layout 按实测行高算（g_cardAhPx/g_cardChPx），
        // 但两边用同一套公式，估错也不会错位。
        m.cardAh = 306; m.cardCh = 298;
        m.fieldH = 38; m.innerPad = 20;
        m.btnBig = 44; m.btnMid = 38; m.btnSmall = 34;
        // 字号整体上调一档：之前 13/12 在 34px 框里只剩 1/3 高度，看着"框大字小"。
        m.fH1 = 28; m.fH2 = 17; m.fBody = 15; m.fSmall = 13; m.fBtn = 15;
        m.fMono = 14; m.fMonoSm = 12;
    } else {
        m.pad = 20; m.gap = 14; m.rightW = 320; m.rowGap = 20; m.lblGap = 6;
        m.cardAh = 274; m.cardCh = 266;
        m.fieldH = 34; m.innerPad = 15;
        m.btnBig = 38; m.btnMid = 33; m.btnSmall = 30;
        m.fH1 = 24; m.fH2 = 16; m.fBody = 14; m.fSmall = 12; m.fBtn = 14;
        m.fMono = 13; m.fMonoSm = 11;
    }
    // 右栏需要的高度 = 标题 44 + 卡C + gap + 卡D（控件合计 + 状态行）
    const int cardDNeed = 44 + m.btnBig + 10 + m.btnMid + 10 + m.btnSmall + 10 + m.btnSmall + 12 + 24 + 30;
    const int rightH = 92 + m.cardCh + m.gap + cardDNeed;
    const int leftH = 92 + m.cardAh + m.gap + 190;        // 卡 B 至少 190
    m.needH = m.pad * 2 + (rightH > leftH ? rightH : leftH);
    const int leftMinW = compact ? 400 : 460;              // 左栏再窄就放不下路径
    m.needW = m.pad * 2 + leftMinW + m.gap + m.rightW;
    return m;
}

// ---------------------------------------------------------------- 小工具

// 所有几何一律用**物理像素**整数：不再有"逻辑像素 + 缩放变换"这一层，
// 这样文字/边框/圆角都按当前 DPI 的真实像素直接出，不会被位图缩放糊掉。
struct R {
    int x = 0, y = 0, w = 0, h = 0;
    bool hit(int px, int py) const { return px >= x && py >= y && px < x + w && py < y + h; }
};

static R MakeR(int x, int y, int w, int h) { R r; r.x = x; r.y = y; r.w = w; r.h = h; return r; }

// 卡 A / 卡 C 每行标签的矩形（Layout 算出来，Paint 直接用；两边不各算一套就不会错位）
static R g_lblA[3];
static R g_lblC[3];
// 卡片高度由"实测行高"推出来（不再写死），Layout 算、Paint 用，两边同一份
static int g_cardAhPx = 0, g_cardChPx = 0;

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

// 按实测度量画字（防重叠的核心）：
//   1) 先量一次：宽高都装得下 → 直接用原字号画（绝大多数情况，清晰度最高）；
//   2) 装不下 → 换同一字族、字号 ×0.94 / ×0.88 / ×0.82 的"缩水版"再量，能装下就画；
//      这些字体也是按当前 DPI 真实光栅化的，不是位图放大，所以不会糊；
//   3) 全都不行 → 用 EllipsisCharacter 截断，绝不越过 r 的边界去压别的控件。
// 缩小字体按 (font, 档位) 缓存，不会每帧新建对象。
static std::map<std::pair<Font*, int>, Font*>* g_smallFonts = nullptr;

static Font* ShrunkFont(Font* base, int step) {
    if (!g_smallFonts) g_smallFonts = new std::map<std::pair<Font*, int>, Font*>();
    auto key = std::make_pair(base, step);
    auto it = g_smallFonts->find(key);
    if (it != g_smallFonts->end()) return it->second;
    // GDI+ 的 Font 不暴露字体族名，所以注册字体时把名字记下来（g_sansName / g_monoName）；
    // 用指针身份判断该用哪个族，比"看字号"可靠。
    wstring fam = g_sansName;
    auto fit = g_fontFamilyOf.find(base);
    if (fit != g_fontFamilyOf.end()) fam = fit->second;
    static const double k[4] = {1.0, 0.94, 0.88, 0.82};
    Font* f = new Font(fam.c_str(), (REAL)(base->GetSize() * k[step]), base->GetStyle(), base->GetUnit());
    (*g_smallFonts)[key] = f;
    return f;
}

// role：只在 --dump-layout 里用，给"标签(1) / 输入框内文字(2)"分类，
// 好让脚本能直接核对"标签左边界 == 框内文字左边界"。
static void DrawText(Graphics& g, const wstring& s, Font& f, const Color& c, const R& r,
                     StringAlignment al = StringAlignmentNear, StringAlignment ln = StringAlignmentCenter,
                     bool ellipsis = true, int role = 0) {
    if (s.empty()) return;
    SolidBrush b(c);
    StringFormat fmt;
    fmt.SetAlignment(al);
    fmt.SetLineAlignment(ln);
    if (!ellipsis) fmt.SetFormatFlags(StringFormatFlagsNoWrap);

    RectF m;
    g.MeasureString(s.c_str(), (INT)s.size(), &f, PointF(0, 0), &fmt, &m);
    Font* use = &f;
    if (!(m.Width <= (REAL)r.w && m.Height <= (REAL)r.h)) {
        for (int step = 1; step <= 3; ++step) {
            Font* sm = ShrunkFont(&f, step);
            if (!sm) break;
            g.MeasureString(s.c_str(), (INT)s.size(), sm, PointF(0, 0), &fmt, &m);
            if (m.Width <= (REAL)r.w && m.Height <= (REAL)r.h) { use = sm; break; }
            use = sm;                       // 记录下来：全都不行时用最小那档 + 省略号
        }
        if (ellipsis) fmt.SetTrimming(StringTrimmingEllipsisCharacter);
    }
    RectF rr((REAL)r.x, (REAL)r.y, (REAL)r.w, (REAL)r.h);
    const bool snap = (g_snapText < 0) ? true : (g_snapText != 0);
    if (snap) {
        // 文字原点必须落在整像素上：竖直居中对齐会算出 x.5，半像素偏移会让每个笔画摊成两列灰。
        rr.X = (REAL)std::floor(rr.X + 0.5);
        rr.Y = (REAL)std::floor(rr.Y + 0.5);
    }
    g.DrawString(s.c_str(), (INT)s.size(), use, rr, &fmt, &b);

    // --dump-layout：把每一项的矩形与实测文字尺寸记下来，供脚本核对"有没有挤出框/压到别人"。
    // 只记数字，不参与绘制；不开这个开关时零开销。
    if (!g_dumpLayoutPath.empty()) {
        int trunc = (m.Width > (REAL)r.w || m.Height > (REAL)r.h) ? 1 : 0;
        wstring snip = s.substr(0, 40);
        for (auto& ch : snip) if (ch == L'|' || ch == L'\r' || ch == L'\n') ch = L' ';
        g_dumpItems.push_back(std::to_wstring((int)r.x) + L"|" + std::to_wstring((int)r.y) + L"|" +
                              std::to_wstring((int)r.w) + L"|" + std::to_wstring((int)r.h) + L"|" +
                              std::to_wstring((int)use->GetSize()) + L"|" +
                              std::to_wstring((int)m.Width) + L"|" + std::to_wstring((int)m.Height) + L"|" +
                              std::to_wstring(trunc) + L"|" + std::to_wstring((int)al) + L"|" +
                              std::to_wstring((int)ln) + L"|" + snip + L"|" + std::to_wstring(role));
    }
}

// 一行文字需要多高（按真实字体度量），用来把卡片高度算准，不靠"目测 22px 够不够"
static int TextHeight(Graphics& g, Font& f) {
    RectF m;
    StringFormat fmt;
    fmt.SetFormatFlags(StringFormatFlagsNoWrap);
    g.MeasureString(L"\u4e2dAg|", 4, &f, PointF(0, 0), &fmt, &m);
    return (int)ceilf(m.Height);
}

// 等宽小标签：手动加字距，模仿 ui-moments 的 eyebrow 排版
static void DrawEyebrow(Graphics& g, const wstring& s, Font& f, const Color& c, float x, float y,
                        float spacing = 1.6f, int role = 0) {
    SolidBrush b(c);
    StringFormat fmt;
    fmt.SetAlignment(StringAlignmentNear);
    fmt.SetLineAlignment(StringAlignmentNear);
    float cx = x;
    float maxW = 0, maxH = 0;
    for (wchar_t ch : s) {
        wstring one(1, ch);
        RectF m;
        g.MeasureString(one.c_str(), 1, &f, PointF(0, 0), &m);
        RectF dr(cx, y, m.Width + 4, m.Height + 4);
        g.DrawString(one.c_str(), 1, &f, dr, &fmt, &b);
        cx += m.Width + spacing;
        if (m.Width + 4 > maxW) maxW = m.Width + 4;
        if (m.Height > maxH) maxH = m.Height;
    }
    // 标签也要进 --dump-layout：否则"标签与输入框内的文字左边界是否齐"没法用脚本验。
    if (!g_dumpLayoutPath.empty()) {
        const float totalW = (cx - spacing) - x;
        wstring snip = s.substr(0, 40);
        for (auto& ch : snip) if (ch == L'|' || ch == L'\r' || ch == L'\n') ch = L' ';
        g_dumpItems.push_back(std::to_wstring((int)x) + L"|" + std::to_wstring((int)y) + L"|" +
                              std::to_wstring((int)totalW) + L"|" + std::to_wstring((int)maxH) + L"|" +
                              std::to_wstring((int)f.GetSize()) + L"|" +
                              std::to_wstring((int)totalW) + L"|" + std::to_wstring((int)maxH) + L"|0|0|0|" + snip +
                              L"|" + std::to_wstring(role));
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

enum FieldId { F_PDF = 1, F_OUT, F_SEED, F_BASE, F_MODEL, F_KEY, F_GCHAR, F_NONE = 0 };
enum BtnId {
    B_PICK_PDF = 101, B_PICK_OUT, B_EYE, B_START, B_OPEN, B_STOP, B_SKIP,
    // 手写体页
    B_GO_GLYPHS, B_G_PICK, B_G_CUT, B_G_RESTORE, B_G_BACK, B_G_REFRESH,
    B_ZOOM
};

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

// ---------------------------------------------------------------- 手写体页状态
static int g_page = 0;                       // 0=主界面 1=手写体/字形素材
static vector<wstring> g_gsrc;               // 本次选中的素材图
static vector<wstring> g_gnonconf;           // 不合 (字).png 规则的文件清单
static vector<wstring> g_gwarns;              // 拆字成功但值得提示（样本偏少等）

static vector<wstring> g_gitems;             // "L|file|w|h|bars"
static vector<wstring> g_grejs;              // "L|bbox|reason"
static vector<wstring> g_gsums;              // "L|accepted|rejected|..."
static wstring g_gverdict, g_gmsg, g_gactive;
static int g_gscroll = 0;      // 剔除清单滚动
static int g_gpscroll = 0;     // 字形预览滚动（按行）
static R g_preview_rect, g_rej_rect, g_gchips_rect;
static std::map<wstring, Bitmap*>* g_thumbs = nullptr;
static HANDLE g_gproc = nullptr;
static std::thread* g_greader = nullptr;
static std::atomic<bool> g_gbusy(false);

#define WM_APP_GLINE (WM_APP + 6)
#define WM_APP_GDONE (WM_APP + 7)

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

static bool write_text_file(const wstring& path, const wstring& text) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    std::string u8 = WtoU8(text);
    DWORD wrote = 0;
    BOOL ok = WriteFile(h, u8.data(), (DWORD)u8.size(), &wrote, nullptr);
    CloseHandle(h);
    return ok != 0;
}

static void WriteFileUtf8(const wstring& path, const std::string& bytes) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD wrote = 0;
    WriteFile(h, bytes.data(), (DWORD)bytes.size(), &wrote, nullptr);
    CloseHandle(h);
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

static void CycleZoom();                       // 界面缩放：几何与字号一起变
static void LoadZoomFromDisk();
static void SaveZoomToDisk();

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
// 用户界面缩放（1.0 = 100%）。几何与字号**共用同一个倍数**，所以不会出现
// "框放大了字没动"这种脱钩；想整体放大界面就改这个数，两者一起走。
static double g_zoom = 1.0;

static inline double UiScale() { return (g_dpi / 96.0) * g_zoom; }
// 窗口被拖得很宽时，内容区不跟着无限变宽（否则就是"框越来越宽、字还是那么大"）。
// 超过上限就居中留白，字与框的比例保持住。
static int g_contentX = 0;

// 逻辑 → 物理像素（四舍五入，保证边框落在整像素上不发虚）
static inline int PX(double logical) { return (int)lround(logical * UiScale()); }

// 字形页 G1 卡内部纵向位置：Layout 摆按钮/输入框，Paint 画标签与源图框，两边必须用同一组函数。
static inline int GlyphSrcY(const R& c) { return c.y + PX(58); }
static inline int GlyphBtnY(const R& c) { return GlyphSrcY(c) + PX(M.fieldH) + PX(14); }
static inline int GlyphLabY(const R& c) { return GlyphBtnY(c) + PX(M.fieldH) + PX(28); }
static inline int GlyphChrY(const R& c) { return GlyphLabY(c) + g_lblH + PX(6); }
static inline int GlyphCardH() {
    return PX(58) + PX(M.fieldH) + PX(14) + PX(M.fieldH) + PX(28) + g_lblH + PX(6)
           + PX(M.fieldH) + PX(18);
}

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
    AddField(F_GCHAR, L"留空就用文件名", false);
    for (auto& f : g_fields) f.rect = MakeR(0, 0, 0, 0);
    if (Field* f = FindField(F_OUT)) { f->text = g_outdir; f->caret = (int)f->text.size(); }
    if (Field* f = FindField(F_BASE)) f->text = L"";
    if (Field* f = FindField(F_MODEL)) f->text = L"";
}

// 用真实的字体对象量出一行文字的实际像素高（GDI+ MeasureString，按当前 DPI 的真实字号）。
// 排版里所有"行高"都用这个值推，不靠目测。
static void MeasureTextMetrics() {
    HDC dc = GetDC(nullptr);
    Graphics g(dc);
    g.SetTextRenderingHint(TextRenderingHintClearTypeGridFit);
    auto measure = [&](Font* f) -> int {
        if (!f) return 0;
        StringFormat fmt;
        fmt.SetFormatFlags(StringFormatFlagsNoWrap);
        RectF m;
        // 用最高和最矮的字混排，取一个真实的行高（含下伸部）
        g.MeasureString(L"\u4e2dAg\u91d1gy", 6, f, PointF(0, 0), &fmt, &m);
        return (int)ceilf(m.Height);
    };
    g_lblH = measure(f_mono_sm);
    g_bodyH = measure(f_body);
    ReleaseDC(nullptr, dc);
}

// 卡高按"实测行高 + 明确间距"算：3 行控件，每行 = 标签高 + lblGap + 控件高，行间 rowGap
static void CardHeights() {
    const int titleH = PX(44);              // 卡标题 + eyebrow 那一行
    const int rowUnit = g_lblH + PX(M.lblGap) + PX(M.fieldH);
    M.cardAh = titleH + 3 * rowUnit + 2 * PX(M.rowGap) + PX(16);
    M.cardCh = M.cardAh;
}

static void LoadFonts();   // 前向声明：Layout 里换版式时要重建字体

static void Layout() {
    // 全部先按逻辑单位算，最后一次性 PX() 换成物理像素
    const int W = g_W, H = g_H;
    // 窗口尺寸变了但 DPI 没变时，也可能需要换版式（例如用户把窗口拖得很小）
    {
        const double s = UiScale();
        const bool wantCompact = (W < (int)(MakeMetrics(false).needW * s + 0.5)) ||
                                 (H < (int)(MakeMetrics(false).needH * s + 0.5));
        if (wantCompact != g_uiCompact) {
            g_uiCompact = wantCompact;
            M = MakeMetrics(wantCompact);
            LoadFonts();
        }
    }

    // 两页共用：右上角缩放胶囊
    if (Button* zb = FindButton(B_ZOOM))
        zb->rect = MakeR(W - PX(M.pad) - PX(200), PX(M.pad) + PX(2), PX(200), PX(30));

    if (g_page == 1) {
        g_contentX = 0;
        const int pad = PX(M.pad), gap = PX(M.gap);
        const int top = pad + PX(92);
        const int g1h = GlyphCardH();
        R card1 = MakeR(pad, top, W - pad * 2, g1h);
        const int yBtn = GlyphBtnY(card1), yChr = GlyphChrY(card1);
        // 卡 G1：源图 + 字符 + 按钮（y 全部由 Glyph*Y() 算，Paint 用同一组）
        if (Button* b = FindButton(B_G_PICK)) b->rect = MakeR(pad + PX(20), yBtn, PX(120), PX(M.fieldH));
        if (Button* b = FindButton(B_G_CUT)) b->rect = MakeR(pad + PX(156), yBtn, PX(128), PX(M.fieldH));
        if (Button* b = FindButton(B_G_RESTORE)) b->rect = MakeR(pad + PX(296), yBtn, PX(136), PX(M.fieldH));
        if (Button* b = FindButton(B_G_REFRESH)) b->rect = MakeR(pad + PX(444), yBtn, PX(96), PX(M.fieldH));
        if (Button* b = FindButton(B_G_BACK)) b->rect = MakeR(W - pad - PX(120), top + PX(14), PX(100), PX(M.btnSmall));
        // 字符名输入框（留空就用文件名）
        if (Field* f = FindField(F_GCHAR)) f->rect = MakeR(pad + PX(56) + PX(FIELD_INSET), yChr, PX(180), PX(M.fieldH));
        const int halfW = (W - pad * 2 - gap) / 2;
        const int g2top = top + g1h + gap;
        const int g2h = H - pad - g2top;
        g_preview_rect = MakeR(pad, g2top, halfW, g2h > PX(160) ? g2h : PX(160));
        g_rej_rect = MakeR(pad + halfW + gap, g2top, halfW, g_preview_rect.h);
        return;
    }

    const int pad = PX(M.pad), gap = PX(M.gap), rightW = PX(M.rightW);
    // 内容区最大宽度：超宽窗口居中留白，避免左卡被拉成一条又宽又空的长条
    int contentW = W;
    const int maxContent = PX(1440);
    if (contentW > maxContent) contentW = maxContent;
    g_contentX = (W - contentW) / 2;
    const int leftW = contentW - pad * 2 - rightW - gap;
    const int x0 = g_contentX + pad, x1 = x0 + leftW + gap;
    const int top = pad + PX(92);

    const int fieldH = PX(M.fieldH), btnW = PX(82), innerPad = PX(M.innerPad);

    // ---- 行位置与卡片高度：全部由实测行高(g_lblH) + 常量间距推出来 ----
    // 以前是"标签 y 写死 30/115/196 + 卡片高写死 250"，实测行高一变就压到卡片标题、
    // 或者第三行贴到卡片底边（--dump-layout 能直接看到重叠）。
    const int headH = PX(46);                                  // 卡片标题占位（标题 14~36 + 留白）
    const int rowBlock = g_lblH + PX(M.lblGap) + fieldH;        // 一行 = 标签 + 间距 + 输入框
    const int rowStep = rowBlock + PX(M.rowGap);
    g_cardAhPx = headH + 3 * rowBlock + 2 * PX(M.rowGap) + PX(18);
    g_cardChPx = headH + 3 * rowBlock + 2 * PX(M.rowGap) + PX(10);
    const int cardA_h = g_cardAhPx;      // 必须用刚算出来的值：上一帧的 g_cardAhPx 首帧是 0，
                                         // 卡 B 会因此跑到卡 A 上面去（--dump-layout 抓到过重叠）
    for (int i = 0; i < 3; ++i) {
        g_rowA[i] = top + headH + i * rowStep;
        g_rowC[i] = top + headH + i * rowStep;
    }

    // ---- 左卡 A：输入 ----
    {
        const int cx = x0 + innerPad, cw = leftW - innerPad * 2;
        auto fy = [&](int lblY) { return lblY + g_lblH + PX(M.lblGap); };
        // 标签矩形与输入框内文字**同一个左边界**（cx + FIELD_INSET），y 用同一套实测行位置
        for (int i = 0; i < 3; ++i)
            g_lblA[i] = MakeR(cx + PX(FIELD_INSET), g_rowA[i], cw - PX(FIELD_INSET), g_lblH);
        if (Field* f = FindField(F_PDF)) f->rect = MakeR(cx, fy(g_rowA[0]), cw - btnW - PX(10), fieldH);
        if (Button* b = FindButton(B_PICK_PDF)) b->rect = MakeR(cx + cw - btnW, fy(g_rowA[0]), btnW, fieldH);
        if (Field* f = FindField(F_OUT)) f->rect = MakeR(cx, fy(g_rowA[1]), cw - btnW - PX(10), fieldH);
        if (Button* b = FindButton(B_PICK_OUT)) b->rect = MakeR(cx + cw - btnW, fy(g_rowA[1]), btnW, fieldH);
        if (Field* f = FindField(F_SEED)) f->rect = MakeR(cx, fy(g_rowA[2]), cw, fieldH);
    }

    // ---- 左卡 B：进度 ----
    {
        const int cx = x0 + innerPad, cw = leftW - innerPad * 2;
        const int bTop = top + cardA_h + gap;   // cardA_h 已是实测高度
        const int logTop = bTop + PX(14) + g_lblH + PX(6) + g_bodyH + PX(10) + PX(6) + PX(18);
        const int logH = (H - pad) - logTop - PX(18);
        g_log_rect = MakeR(cx, logTop, cw, logH > PX(60) ? logH : PX(60));
    }

    // ---- 右卡 C：API ----
    {
        const int cx = x1 + innerPad, cw = rightW - innerPad * 2;
        auto fy = [&](int lblY) { return lblY + g_lblH + PX(M.lblGap); };
        for (int i = 0; i < 3; ++i)
            g_lblC[i] = MakeR(cx + PX(FIELD_INSET), g_rowC[i], cw - PX(FIELD_INSET), g_lblH);
        if (Field* f = FindField(F_BASE)) f->rect = MakeR(cx, fy(g_rowC[0]), cw, fieldH);
        if (Field* f = FindField(F_MODEL)) f->rect = MakeR(cx, fy(g_rowC[1]), cw, fieldH);
        if (Field* f = FindField(F_KEY)) f->rect = MakeR(cx, fy(g_rowC[2]), cw, fieldH);
        if (Button* b = FindButton(B_EYE))
            b->rect = MakeR(cx + cw - PX(52), fy(g_rowC[2]) + PX(5), PX(44), fieldH - PX(10));
    }

    // ---- 右卡 D：运行 ----
    {
        const int cx = x1 + innerPad, cw = rightW - innerPad * 2;
        int y = top + PX(M.cardCh) + gap + PX(44);
        if (Button* b = FindButton(B_START)) b->rect = MakeR(cx, y, cw, PX(M.btnBig));
        y += PX(M.btnBig) + PX(10);
        if (Button* b = FindButton(B_OPEN)) b->rect = MakeR(cx, y, cw, PX(M.btnMid));
        y += PX(M.btnMid) + PX(10);
        if (Button* b = FindButton(B_STOP)) b->rect = MakeR(cx, y, cw, PX(M.btnSmall));
        y += PX(M.btnSmall) + PX(10);
        if (Button* b = FindButton(B_GO_GLYPHS)) b->rect = MakeR(cx, y, cw, PX(M.btnSmall));
        y += PX(M.btnSmall) + PX(12);
        if (Button* b = FindButton(B_SKIP)) b->rect = MakeR(cx, y, cw, PX(24));
    }
}

// ---------------------------------------------------------------- 绘制

// 输入框标签：左边界与框内文字同源，垂直方向在给定矩形里居中（矩形由 Layout 按实测行高算）
static void DrawFieldLabel(Graphics& g, const wstring& s, const R& r) {
    if (!f_mono_sm || r.w <= 0) return;
    const int th = TextHeight(g, *f_mono_sm);
    DrawEyebrow(g, s, *f_mono_sm, kInk3, (float)r.x, (float)(r.y + (r.h - th) / 2), (float)PX(1.0), 1);
}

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
    // PixelOffsetMode 决定边缘落在像素中心还是像素边界上，是"发虚/锐利"的直接开关；
    // 用 --pxmode 在真机上逐档实测后再定默认值（不靠猜）。
    if (g_pxMode == 0) g.SetPixelOffsetMode(PixelOffsetModeHalf);
    else if (g_pxMode == 1) g.SetPixelOffsetMode(PixelOffsetModeNone);
    else if (g_pxMode == 2) g.SetPixelOffsetMode(PixelOffsetModeHighQuality);
    else if (g_pxMode == 3) g.SetPixelOffsetMode(PixelOffsetModeHalf);
    else g.SetPixelOffsetMode(PixelOffsetModeHalf);
    g.SetCompositingQuality(CompositingQualityHighSpeed);
    // 目标是 32bppRGB 不透明画布，ClearType 才能真正生效（PARGB 位图上会被 GDI+ 禁掉）
    g.SetTextRenderingHint(TextRenderingHintClearTypeGridFit);

    const int W = physW, H = physH;
    const int pad = PX(M.pad), gap = PX(M.gap), rightW = PX(M.rightW);

    // 背景：极轻的竖向渐变 + 顶部一圈微光
    {
        LinearGradientBrush bg(PointF(0, 0), PointF(0, (REAL)H), Color(255, 15, 15, 17), kBg0);
        g.FillRectangle(&bg, 0, 0, W, H);
        LinearGradientBrush glow(PointF(0, 0), PointF(0, (REAL)PX(200)), Color(255, 24, 24, 28), Color(255, 0, 0, 0));
        g.FillRectangle(&glow, 0, 0, W, PX(200));
    }

    if (!f_h1) return;

    if (g_page == 1) {
        extern void DrawGlyphPage(Graphics& g, int W, int H);
        DrawGlyphPage(g, W, H);
        return;
    }

    // ---- 页眉 ----
    const int hy = pad;
    const int lx = pad + g_contentX;          // 内容区左边（超宽窗口时居中）
    DrawEyebrow(g, L"FREE HOMEWORK · WINDOWS GUI", *f_mono_sm, kInk3, (float)lx, (float)(hy + PX(2)), (float)PX(1.6));
    DrawText(g, L"作业自动作答", *f_h1, kInk, MakeR(lx - 1, hy + PX(16), PX(460), PX(38)),
             StringAlignmentNear, StringAlignmentNear, false);
    DrawText(g, L"选一份有文本层的 PDF，脚本贴手写答案；模型只在写答案时调用一次。", *f_body, kInk3,
             MakeR(lx, hy + PX(56), PX(620), TextHeight(g, *f_body)), StringAlignmentNear, StringAlignmentNear, false);

    // 右上角胶囊：显示"界面缩放"，点一下就整体放大/缩小（几何与字号用同一个倍数）。
    {
        wchar_t chipBuf[128];
        _snwprintf(chipBuf, 128, L"界面 %d%% · v1.0.5", (int)(g_zoom * 100.0 + 0.5));
        wstring chip = chipBuf;
        R cr = MakeR(W - g_contentX - pad - PX(200), hy + PX(2), PX(200), PX(30));
        if (Button* zb = FindButton(B_ZOOM)) { cr = zb->rect; zb->hover = zb->hover; }
        FillRound(g, cr, cr.h / 2.0f, Color(255, 22, 22, 26));
        StrokeRound(g, cr, cr.h / 2.0f, kLine, 1.0f);
        DrawText(g, chip, *f_small, kInk2, cr, StringAlignmentCenter, StringAlignmentCenter, false);
    }

    int contentW = W;
    const int maxContent = PX(1440);
    if (contentW > maxContent) contentW = maxContent;
    const int leftW = contentW - pad * 2 - rightW - gap;
    const int x0 = g_contentX + pad, x1 = x0 + leftW + gap;
    const int top = pad + PX(92);
    const int innerPad = PX(M.innerPad);

    // ---- 卡 A ----
    R cardA = MakeR(x0, top, leftW, g_cardAhPx > 0 ? g_cardAhPx : PX(M.cardAh));
    CardBack(g, cardA);
    DrawCardTitle(g, cardA, L"01", L"输入");

    DrawFieldLabel(g, L"试卷 PDF", g_lblA[0]);
    if (Field* f = FindField(F_PDF)) {
        R fr = f->rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f->focused ? kLine2 : kLine, 1.0f);
        if (f_mono) {
            wstring shown = f->text.empty() ? f->placeholder : f->text;
            DrawText(g, shown, *f_mono, f->text.empty() ? Color(255, 96, 96, 102) : kInk2,
                     MakeR(fr.x + PX(FIELD_INSET), fr.y, fr.w - PX(FIELD_INSET * 2), fr.h),
                     StringAlignmentNear, StringAlignmentCenter, true, 2);
        }
    }
    if (Button* b = FindButton(B_PICK_PDF)) {
        if (b->hover) FillRound(g, b->rect, b->rect.h / 2.0f, kSurface2);
        StrokeRound(g, b->rect, b->rect.h / 2.0f, kLine2, 1.0f);
        DrawText(g, b->label, *f_btn, kInk, b->rect, StringAlignmentCenter, StringAlignmentCenter, false);
    }

    DrawFieldLabel(g, L"输出目录", g_lblA[1]);
    if (Field* f = FindField(F_OUT)) {
        R fr = f->rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f->focused ? kLine2 : kLine, 1.0f);
        wstring shown = f->text.empty() ? f->placeholder : f->text;
        DrawText(g, shown, *f_mono, f->text.empty() ? Color(255, 96, 96, 102) : kInk2,
                 MakeR(fr.x + PX(FIELD_INSET), fr.y, fr.w - PX(FIELD_INSET * 2), fr.h),
                     StringAlignmentNear, StringAlignmentCenter, true, 2);
    }
    if (Button* b = FindButton(B_PICK_OUT)) {
        if (b->hover) FillRound(g, b->rect, b->rect.h / 2.0f, kSurface2);
        StrokeRound(g, b->rect, b->rect.h / 2.0f, kLine2, 1.0f);
        DrawText(g, b->label, *f_btn, kInk, b->rect, StringAlignmentCenter, StringAlignmentCenter, false);
    }

    DrawFieldLabel(g, L"随机种子 seed", g_lblA[2]);
    if (Field* f = FindField(F_SEED)) {
        R fr = f->rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f->focused ? kLine2 : kLine, 1.0f);
        wstring shown = f->text.empty() ? f->placeholder : f->text;
        DrawText(g, shown, *f_mono, f->text.empty() ? Color(255, 96, 96, 102) : kInk2,
                 MakeR(fr.x + PX(FIELD_INSET), fr.y, fr.w - PX(FIELD_INSET * 2), fr.h),
                     StringAlignmentNear, StringAlignmentCenter, true, 2);
    }

    // ---- 卡 B ----
    const int bTop = top + cardA.h + gap;
    R cardB = MakeR(x0, bTop, leftW, H - pad - bTop);
    if (cardB.h > PX(M.fieldH * 2)) {
        CardBack(g, cardB);
        DrawCardTitle(g, cardB, L"02", L"进度与日志");
        {
            const int line1 = cardB.y + PX(14);
            const int line2 = line1 + g_lblH + PX(6);
            const int barY = line2 + g_bodyH + PX(10);
            wstring cnt = std::to_wstring(g_step) + L" / " + std::to_wstring(g_steps);
            DrawText(g, cnt, *f_mono, kInk3, MakeR(cardB.x + cardB.w - PX(100), line1, PX(80), g_lblH),
                     StringAlignmentFar, StringAlignmentCenter, false);
            DrawText(g, g_step_text, *f_body, g_running ? kInk : kInk3,
                     MakeR(cardB.x + innerPad, line2, cardB.w - PX(120), g_bodyH),
                     StringAlignmentNear, StringAlignmentNear);
            DrawProgressBar(g, MakeR(cardB.x + innerPad, barY, cardB.w - innerPad * 2, PX(6)),
                            g_pct / 100.0);
        }
        DrawLog(g);
    }

    // ---- 卡 C ----
    R cardC = MakeR(x1, top, rightW, g_cardChPx > 0 ? g_cardChPx : PX(M.cardCh));
    CardBack(g, cardC);
    DrawCardTitle(g, cardC, L"03", L"API 设置");
    DrawFieldLabel(g, L"服务地址 base_url", g_lblC[0]);
    DrawFieldLabel(g, L"模型 model", g_lblC[1]);
    DrawFieldLabel(g, L"API KEY", g_lblC[2]);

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
                 MakeR(fr.x + PX(FIELD_INSET), fr.y, fr.w - PX(FIELD_INSET * 2) - rightPad, fr.h),
                     StringAlignmentNear, StringAlignmentCenter, true, 2);

        if (f.focused && g_caret_on && !g_running) {
            Font* ff = (f.id == F_KEY && !f.password) ? f_mono : f_body;
            int cx = fr.x + PX(FIELD_INSET);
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
        // 提示放在 key 输入框**下面**（不是按卡片底对齐：紧凑版卡片矮，按底对齐会压到输入框上）。
        // 行距与行数按剩余高度算，放不下就少画一行，绝不越界。
        const Color kHint(255, 110, 110, 118);
        if (Field* kf = FindField(F_KEY)) {
            const int lh = PX(g_uiCompact ? 13 : 16);
            int hy = kf->rect.y + kf->rect.h + PX(g_uiCompact ? 6 : 8);
            const int bottom = cardC.y + cardC.h - PX(6);
            const wchar_t* hint[3] = {
                L"key 只存本机 %APPDATA%\\FreeHomework\\key.bin",
                L"（DPAPI 加密）不编译进 exe、不写进仓库，",
                L"也不进任何产物。",
            };
            for (int i = 0; i < 3; ++i) {
                if (hy + lh > bottom) break;
                DrawText(g, hint[i], *f_mono_sm, kHint,
                         MakeR(cardC.x + innerPad, hy, cardC.w - innerPad * 2, lh),
                         StringAlignmentNear, StringAlignmentCenter);
                hy += lh;
            }
        }
    }

    // ---- 卡 D ----
    const int dTop = top + PX(M.cardCh) + gap;
    R cardD = MakeR(x1, dTop, rightW, H - pad - dTop);
    if (cardD.h > PX(M.fieldH * 2)) {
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
        ghost(B_GO_GLYPHS);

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


// 命令行参数引用（含空格/引号时加引号并转义）
static wstring QuoteArg(const wstring& s) {
    if (s.find_first_of(L" \t\"") == wstring::npos) return s;
    wstring o = L"\"";
    for (wchar_t ch : s) { if (ch == L'"') o += L'\\'; o += ch; }
    o += L"\"";
    return o;
}

// ---------------------------------------------------------------- 手写体 / 字形素材页
static wstring GlyphUserRoot() {
    wstring base = EnvStr(L"APPDATA");
    if (base.empty()) base = g_appdir;
    return Join(base, L"FreeHomework");
}
static wstring GlyphSummaryPath() { return Join(GlyphUserRoot(), L"glyphs_last_run.txt"); }
static wstring GlyphUserDir() { return Join(GlyphUserRoot(), L"glyphs"); }

static vector<wstring> Split(const wstring& s, wchar_t sep) {
    vector<wstring> out;
    size_t a = 0;
    while (true) {
        size_t b = s.find(sep, a);
        if (b == wstring::npos) { out.push_back(s.substr(a)); break; }
        out.push_back(s.substr(a, b - a));
        a = b + 1;
    }
    return out;
}

static void LoadGlyphSummary() {
    g_gitems.clear(); g_grejs.clear(); g_gsums.clear(); g_gnonconf.clear(); g_gwarns.clear();
    g_gverdict.clear(); g_gmsg.clear(); g_gactive.clear();
    if (g_thumbs) {
        for (auto& kv : *g_thumbs) delete kv.second;
        g_thumbs->clear();
    } else {
        g_thumbs = new std::map<wstring, Bitmap*>();
    }
    wstring body = ReadFileW(GlyphSummaryPath());
    if (body.empty()) return;
    for (const wstring& raw : Split(body, L'\n')) {
        wstring line = raw;
        while (!line.empty() && (line.back() == L'\r' || line.back() == L' ')) line.pop_back();
        if (line.empty()) continue;
        vector<wstring> f = Split(line, L'|');
        if (f.empty()) continue;
        if (f[0] == L"VERDICT" && f.size() >= 2) g_gverdict = f[1];
        else if (f[0] == L"MESSAGE" && f.size() >= 2) g_gmsg = f[1];
        else if (f[0] == L"ACTIVE" && f.size() >= 3) g_gactive += (g_gactive.empty() ? L"" : L"、") + f[1] + L"×" + f[2];
        else if (f[0] == L"SUM" && f.size() >= 7)
            g_gsums.push_back(f[1] + L"：通过 " + f[2] + L"，剔除 " + f[3] +
                              L"（连通域 " + f[4] + L" → 归组 " + f[5] + L" → 拆分 " + f[6] + L"）");
        else if (f[0] == L"ITEM" && f.size() >= 6) g_gitems.push_back(line);
        else if (f[0] == L"REJ" && f.size() >= 4) g_grejs.push_back(f[1] + L"|" + f[2] + L"|" + f[3]);
        else if (f[0] == L"NONCONFORM" && f.size() >= 3) g_gnonconf.push_back(f[1] + L"  —— " + f[2]);
        else if (f[0] == L"WARN" && f.size() >= 2) g_gwarns.push_back(f[1]);
    }
}

static Bitmap* Thumb(const wstring& path) {
    if (!g_thumbs) g_thumbs = new std::map<wstring, Bitmap*>();
    auto it = g_thumbs->find(path);
    if (it != g_thumbs->end()) return it->second;
    Bitmap* bmp = nullptr;
    if (FileExists(path)) {
        bmp = new Bitmap(path.c_str(), FALSE);
        if (bmp->GetLastStatus() != Ok) { delete bmp; bmp = nullptr; }
    }
    (*g_thumbs)[path] = bmp;
    return bmp;
}

static wstring GlyphFilePath(const wstring& letter, const wstring& file) {
    wstring u = Join(Join(GlyphUserDir(), letter), file);
    if (FileExists(u)) return u;
    return Join(Join(AppPath(L"app\\Answer"), letter), file);
}

void DrawGlyphPage(Graphics& g, int W, int H) {
    const int pad = PX(M.pad);
    const int top = pad + PX(92);
    const int g1h = GlyphCardH();

    DrawEyebrow(g, L"GLYPH SHEET · 手写体", *f_mono_sm, kInk3, (float)pad, (float)pad, (float)PX(1.6));
    DrawText(g, L"手写体 / 字形素材", *f_h1, kInk, MakeR(pad - 1, pad + PX(28), PX(520), PX(38)),
             StringAlignmentNear, StringAlignmentNear, false);
    DrawText(g, L"字符身份只取自文件名：E.png / 7.png / 拆.png 都行；逐块像素校验，不合格会列出。",
             *f_body, kInk3, MakeR(pad, pad + PX(70), PX(760), TextHeight(g, *f_body)),
             StringAlignmentNear, StringAlignmentNear, false);

    R card1 = MakeR(pad, top, W - pad * 2, g1h);
    CardBack(g, card1);
    DrawCardTitle(g, card1, L"G1", L"素材与字母");

    {
        R fr = MakeR(card1.x + PX(20), GlyphSrcY(card1), card1.w - PX(40), PX(M.fieldH));
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), kLine, 1.0f);
        wstring shown;
        if (g_gsrc.empty()) shown = L"还没有选素材图（选 1 张或多张 .png，文件名必须是 (字).png，例如 (拆).png）";
        else {
            shown = std::to_wstring(g_gsrc.size()) + L" 张：";
            for (size_t i = 0; i < g_gsrc.size() && i < 3; ++i) {
                size_t k = g_gsrc[i].find_last_of(L"\\/");
                shown += (i ? L"、" : L"") + (k == wstring::npos ? g_gsrc[i] : g_gsrc[i].substr(k + 1));
            }
            if (g_gsrc.size() > 3) shown += L" …";
        }
        DrawText(g, shown, *f_mono, g_gsrc.empty() ? Color(255, 96, 96, 102) : kInk2,
                 MakeR(fr.x + PX(FIELD_INSET), fr.y, fr.w - PX(FIELD_INSET * 2), fr.h),
                     StringAlignmentNear, StringAlignmentCenter, true, 2);
    }

    auto btn = [&](BtnId id, bool primary) {
        Button* b = FindButton(id);
        if (!b) return;
        if (primary) {
            FillRound(g, b->rect, b->rect.h / 2.0f, b->disabled ? Color(255, 60, 60, 64)
                                                                : (b->hover ? Color(255, 255, 255, 255) : kAccent));
            DrawText(g, b->label, *f_btn, b->disabled ? Color(255, 130, 130, 135) : kAccentInk, b->rect,
                     StringAlignmentCenter, StringAlignmentCenter, false);
        } else {
            if (b->hover && !b->disabled) FillRound(g, b->rect, b->rect.h / 2.0f, kSurface2);
            StrokeRound(g, b->rect, b->rect.h / 2.0f, b->disabled ? kLine : kLine2, 1.0f);
            DrawText(g, b->label, *f_small, b->disabled ? Color(255, 110, 110, 116) : kInk, b->rect,
                     StringAlignmentCenter, StringAlignmentCenter, false);
        }
    };
    DrawEyebrow(g, L"SOURCE PNG", *f_mono_sm, kInk3,
                (float)(card1.x + PX(20) + PX(FIELD_INSET)), (float)GlyphSrcY(card1) - PX(18), (float)PX(1.0));
    btn(B_G_PICK, false);
    btn(B_G_CUT, true);
    btn(B_G_RESTORE, false);
    btn(B_G_REFRESH, false);
    btn(B_G_BACK, false);

    // 字符名输入框：任意单字符都能填（不再有 A~F 这种固定枚举）
    DrawEyebrow(g, L"字符", *f_mono_sm, kInk3,
                (float)(card1.x + PX(20) + PX(FIELD_INSET)), (float)GlyphLabY(card1), (float)PX(1.0));
    if (Field* f = FindField(F_GCHAR)) {
        R fr = f->rect;
        FillRound(g, fr, (float)PX(RADIUS_FIELD), kField);
        StrokeRound(g, fr, (float)PX(RADIUS_FIELD), f->focused ? kLine2 : kLine, 1.0f);
        wstring shown = f->text.empty() ? f->placeholder : f->text;
        DrawText(g, shown, *f_body, f->text.empty() ? Color(255, 96, 96, 102) : kInk,
                 MakeR(fr.x + PX(10), fr.y, fr.w - PX(20), fr.h));
        if (f->focused && g_caret_on) {
            int cx = fr.x + PX(10) + (int)(f->text.empty() ? 0 : PX(M.fMono));
            Pen pen(kInk, 1.4f);
            g.DrawLine(&pen, (REAL)cx, (REAL)(fr.y + PX(8)), (REAL)cx, (REAL)(fr.y + fr.h - PX(8)));
        }
    }
    DrawText(g, L"填了就用它，留空就用文件名", *f_mono_sm, Color(255, 110, 110, 118),
             MakeR(card1.x + PX(246), GlyphLabY(card1) - PX(2), card1.w - PX(280), PX(18)),
             StringAlignmentNear, StringAlignmentCenter);

    {
        const R& r = g_preview_rect;
        CardBack(g, r);
        DrawCardTitle(g, r, L"G2", L"拆出的字形");
        // 列数必须由卡片实际宽度决定：写死 6 列在紧凑版（窄卡）上会横向溢出，压到右边 G3 的文字。
        const int cw = PX(74), ch = PX(92);
        const int cols = std::max(1, (r.w - PX(36)) / cw);
        int x0 = r.x + PX(18), y0 = r.y + PX(44);
        int maxRows = (r.h - PX(70)) / ch;
        if (maxRows < 1) maxRows = 1;
        const int perPage = maxRows * cols;
        int startItem = g_gpscroll * cols;
        if (startItem > (int)g_gitems.size()) startItem = (int)g_gitems.size();
        {
            wstring cnt = std::to_wstring(g_gitems.size() ? startItem + 1 : 0) + L"-" +
                          std::to_wstring(std::min((int)g_gitems.size(), startItem + perPage)) +
                          L" / " + std::to_wstring(g_gitems.size());
            DrawText(g, cnt, *f_mono_sm, kInk3, MakeR(r.x + r.w - PX(120), r.y + PX(16), PX(100), PX(20)),
                     StringAlignmentFar, StringAlignmentCenter, false);
        }
        int shown = 0;
        for (size_t ii = startItem; ii < g_gitems.size(); ++ii) {
            size_t i = ii;
            vector<wstring> f = Split(g_gitems[i], L'|');
            if (f.size() < 6) continue;
            if ((shown / cols) >= maxRows) break;
            int cx = x0 + (shown % cols) * cw;
            int cy = y0 + (shown / cols) * ch;
            Bitmap* bm = Thumb(GlyphFilePath(f[1], f[2]));
            R cell = MakeR(cx, cy, cw - PX(6), ch - PX(18));
            if (bm) {
                float sc = std::min((float)(cell.w - PX(8)) / bm->GetWidth(),
                                    (float)(cell.h - PX(8)) / bm->GetHeight());
                int dw = (int)(bm->GetWidth() * sc), dh = (int)(bm->GetHeight() * sc);
                g.DrawImage(bm, RectF((REAL)(cell.x + (cell.w - dw) / 2), (REAL)(cell.y + (cell.h - dh) / 2),
                                      (REAL)dw, (REAL)dh));
            }
            DrawText(g, f[2], *f_mono_sm, Color(255, 120, 120, 128),
                     MakeR(cx, cell.y + cell.h, cw - PX(6), PX(14)), StringAlignmentCenter, StringAlignmentCenter);
            ++shown;
        }
        if (g_gitems.empty()) {
            DrawText(g, L"拆完的字形会按字母排在这里（缩略图就是真正会被贴上去的 PNG）", *f_mono_sm,
                     Color(255, 100, 100, 108), MakeR(r.x + PX(18), r.y + PX(48), r.w - PX(36), PX(20)),
                     StringAlignmentNear, StringAlignmentNear);
        }
    }

    {
        const R& r = g_rej_rect;
        CardBack(g, r);
        DrawCardTitle(g, r, L"G3", L"剔除清单（源图坐标 + 原因）");
        const int lineH = PX(16);
        int maxLines = (r.h - PX(70)) / lineH;
        const int nc = (int)g_gnonconf.size();
        const int nw = (int)g_gwarns.size();
        int total = (int)g_grejs.size() + (int)g_gsums.size() + nc + (nc ? 1 : 0) + nw;
        int startIdx = 0;
        if (total > maxLines && g_gscroll > 0) startIdx = std::min(total - maxLines, g_gscroll);
        int y = r.y + PX(46), idx = 0;
        if (nc) {
            if (idx++ >= startIdx && (idx - startIdx) <= maxLines) {
                DrawText(g, L"不合 (字).png 规则的文件（已跳过）：", *f_mono_sm, Color(255, 230, 190, 120),
                         MakeR(r.x + PX(18), y, r.w - PX(36), lineH), StringAlignmentNear, StringAlignmentNear);
                y += lineH;
            }
            for (const wstring& s : g_gnonconf) {
                if (idx++ < startIdx) continue;
                if ((idx - startIdx) > maxLines) break;
                DrawText(g, s, *f_mono_sm, Color(255, 230, 190, 120),
                         MakeR(r.x + PX(18), y, r.w - PX(36), lineH), StringAlignmentNear, StringAlignmentNear);
                y += lineH;
            }
        }
        for (const wstring& s : g_gwarns) {
            if (idx++ < startIdx) continue;
            if ((idx - startIdx) > maxLines) break;
            DrawText(g, L"⚠ " + s, *f_mono_sm, Color(255, 226, 186, 108),
                     MakeR(r.x + PX(18), y, r.w - PX(36), lineH), StringAlignmentNear, StringAlignmentNear);
            y += lineH;
        }
        for (const wstring& s : g_gsums) {
            if (idx++ < startIdx) continue;
            if ((idx - startIdx) > maxLines) break;
            DrawText(g, s, *f_mono_sm, kInk2, MakeR(r.x + PX(18), y, r.w - PX(36), lineH),
                     StringAlignmentNear, StringAlignmentNear);
            y += lineH;
        }
        for (const wstring& s : g_grejs) {
            if (idx++ < startIdx) continue;
            if ((idx - startIdx) > maxLines) break;
            vector<wstring> f = Split(s, L'|');
            wstring txt = (f.size() >= 3 ? f[0] + L"  [" + f[1] + L"]  " + f[2] : s);
            DrawText(g, txt, *f_mono_sm, kBad, MakeR(r.x + PX(18), y, r.w - PX(36), lineH),
                     StringAlignmentNear, StringAlignmentNear);
            y += lineH;
        }
        if (total == 0) {
            DrawText(g, L"没有被剔除的块", *f_mono_sm, Color(255, 100, 100, 108),
                     MakeR(r.x + PX(18), r.y + PX(46), r.w - PX(36), PX(16)),
                     StringAlignmentNear, StringAlignmentNear);
        }
    }

    {
        int sy = H - pad - PX(22);
        Color c = kInk2;
        if (g_gverdict == L"OK") c = kOk;
        else if (g_gverdict == L"PART") c = Color(255, 226, 186, 108);
        else if (g_gverdict == L"FAIL" || g_gverdict == L"ERR") c = kBad;
        SolidBrush dot(g_gbusy ? Color(255, 240, 240, 240) : c);
        g.FillEllipse(&dot, (REAL)pad, (REAL)(sy + PX(7)), (REAL)PX(6), (REAL)PX(6));
        wstring s = g_gbusy ? wstring(L"正在拆字…") : (g_gmsg.empty() ? wstring(L"就绪") : g_gmsg);
        DrawText(g, s, *f_mono_sm, g_gbusy ? kInk : c,
                 MakeR(pad + PX(12), sy, W - pad * 2 - PX(280), PX(20)),
                 StringAlignmentNear, StringAlignmentCenter);
        if (!g_gactive.empty()) {
            DrawText(g, L"当前生效：" + g_gactive, *f_mono_sm, kInk3,
                     MakeR(W - pad - PX(260), sy, PX(260), PX(20)),
                     StringAlignmentFar, StringAlignmentCenter);
        }
    }
}

static void GlyphReader(HANDLE pipe) {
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
                if (!w.empty()) PostMessageW(g_hwnd, WM_APP_GLINE, 0, (LPARAM)new wstring(w));
            } else {
                buf.push_back(c);
            }
        }
    }
    CloseHandle(pipe);
}

static void PickGlyphSources() {
    const int BUF = 64 * 1024;
    vector<wchar_t> buf(BUF, L'\0');
    OPENFILENAMEW ofn{};
    ofn.lStructSize = sizeof(ofn);
    ofn.hwndOwner = g_hwnd;
    ofn.lpstrFilter = L"PNG 图片（需透明通道）\0*.png\0所有文件\0*.*\0";
    ofn.lpstrFile = buf.data();
    ofn.nMaxFile = BUF;
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_ALLOWMULTISELECT | OFN_EXPLORER;
    ofn.lpstrTitle = L"选择手写体素材（可多选）";
    if (!GetOpenFileNameW(&ofn)) return;

    wstring dir = buf.data();
    wchar_t* p = buf.data() + dir.size() + 1;
    g_gsrc.clear();
    if (*p == L'\0') {
        g_gsrc.push_back(dir);
    } else {
        while (*p) {
            wstring name = p;
            g_gsrc.push_back(Join(dir, name));
            p += name.size() + 1;
        }
    }
    SetStatus(L"已选 " + std::to_wstring(g_gsrc.size()) + L" 张素材图");
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

static void RunGlyphJob(bool restore) {
    if (g_gbusy) return;
    if (!restore && g_gsrc.empty()) {
        g_gmsg = L"先选素材图"; g_gverdict = L"ERR";
        InvalidateRect(g_hwnd, nullptr, FALSE); return;
    }
    wstring py = AppPath(L"runtime\\python.exe");
    wstring script = AppPath(L"app\\tools\\glyphs_gui.py");
    if (!FileExists(py) || !FileExists(script)) {
        g_gmsg = L"包不完整：缺 runtime\\python.exe 或 app\\tools\\glyphs_gui.py";
        g_gverdict = L"ERR";
        InvalidateRect(g_hwnd, nullptr, FALSE); return;
    }
    wstring cmd = QuoteArg(py) + L" -u " + QuoteArg(script) + L" --summary " + QuoteArg(GlyphSummaryPath());
    if (restore) {
        cmd += L" --restore";
    } else {
        for (const wstring& s : g_gsrc) cmd += L" --src " + QuoteArg(s);
        // 界面填了字符名 → 对本次选中的所有图都用这个字符（覆盖文件名规则）
        if (Field* f = FindField(F_GCHAR)) {
            if (!f->text.empty()) cmd += L" --letter " + QuoteArg(f->text);
        }
    }

    std::wstring envblock;
    {
        LPWCH env = GetEnvironmentStringsW();
        for (LPWCH p = env; *p; p += wcslen(p) + 1) {
            wstring kv(p);
            if (kv.rfind(L"PYTHONHOME=", 0) == 0 || kv.rfind(L"PYTHONPATH=", 0) == 0) continue;
            envblock += kv; envblock.push_back(L'\0');
        }
        FreeEnvironmentStringsW(env);
        envblock += L"PYTHONUTF8=1"; envblock.push_back(L'\0');
        envblock += L"PYTHONIOENCODING=utf-8"; envblock.push_back(L'\0');
        envblock.push_back(L'\0');
    }

    SECURITY_ATTRIBUTES sa{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
    HANDLE rd = nullptr, wr = nullptr;
    if (!CreatePipe(&rd, &wr, &sa, 0)) { g_gmsg = L"创建管道失败"; g_gverdict = L"ERR"; return; }
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    si.hStdOutput = wr; si.hStdError = wr; si.hStdInput = nullptr;
    PROCESS_INFORMATION pi{};
    vector<wchar_t> cl(cmd.begin(), cmd.end());
    cl.push_back(L'\0');
    BOOL ok = CreateProcessW(nullptr, cl.data(), nullptr, nullptr, TRUE,
                             CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                             (LPVOID)envblock.c_str(), g_appdir.c_str(), &si, &pi);
    CloseHandle(wr);
    if (!ok) { CloseHandle(rd); g_gmsg = L"启动 Python 失败"; g_gverdict = L"ERR"; return; }

    g_gproc = pi.hProcess;
    CloseHandle(pi.hThread);
    g_gbusy = true;
    g_gverdict.clear();
    g_gmsg = restore ? wstring(L"正在恢复内置默认字形…") : wstring(L"正在拆字…");
    if (g_greader) { g_greader->detach(); delete g_greader; }
    g_greader = new std::thread(GlyphReader, rd);
    SetTimer(g_hwnd, 3, 150, nullptr);
    InvalidateRect(g_hwnd, nullptr, FALSE);
}

static void PollGlyphJob() {
    if (!g_gbusy || !g_gproc) return;
    if (WaitForSingleObject(g_gproc, 0) != WAIT_OBJECT_0) return;
    DWORD code = 0;
    GetExitCodeProcess(g_gproc, &code);
    CloseHandle(g_gproc);
    g_gproc = nullptr;
    if (g_greader) { g_greader->join(); delete g_greader; g_greader = nullptr; }
    g_gbusy = false;
    KillTimer(g_hwnd, 3);
    LoadGlyphSummary();
    if (g_gverdict.empty()) {
        g_gverdict = (code == 0) ? L"OK" : L"ERR";
        if (g_gmsg.empty()) g_gmsg = L"完成（退出码 " + std::to_wstring(code) + L"）";
    }
    if (code != 0 && g_gverdict == L"OK") g_gverdict = L"ERR";
    if (code == 1 && g_gverdict == L"OK") g_gverdict = L"PART";
    g_gscroll = 0;
    g_gpscroll = 0;
    InvalidateRect(g_hwnd, nullptr, FALSE);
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
                case B_GO_GLYPHS:
                    g_page = 1;
                    LoadGlyphSummary();
                    Layout();
                    break;
                case B_G_BACK:
                    g_page = 0;
                    Layout();
                    break;
                case B_G_PICK:
                    PickGlyphSources();
                    break;
                case B_G_CUT:
                    RunGlyphJob(false);
                    break;
                case B_G_RESTORE:
                    RunGlyphJob(true);
                    break;
                case B_G_REFRESH:
                    LoadGlyphSummary();
                    break;
                default:
                    break;
                case B_SKIP:
                    g_skip_llm = !g_skip_llm;
                    SetStatus(g_skip_llm ? L"将复用 PDF 同目录的 answer.json，不调模型" : L"就绪");
                    break;
                case B_ZOOM:
                    CycleZoom();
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
    g_sansName = sans;
    g_monoName = mono;

    // 关键：字号 = 逻辑字号 × 当前 DPI / 96，直接得到物理像素高，
    // 不做任何后置缩放 —— 这是"清晰"的根本。
    const double s = UiScale();          // 与 PX() 同一个数：几何和字号不可能脱钩
    // 字号必须落到**整像素**：ClearTypeGridFit 在非整数像素尺寸下会启用亚像素定位，
    // 字形边缘被摊到 2~3 像素上，看起来就是"糊"。
    auto px = [&](double logical) { return (float)std::max(8.0, std::round(logical * s)); };

    delete f_h1; delete f_h2; delete f_body; delete f_small; delete f_mono; delete f_mono_sm; delete f_btn;
    f_h1 = new Font(sans, px(M.fH1), FontStyleRegular, UnitPixel);
    f_h2 = new Font(sans, px(M.fH2), FontStyleRegular, UnitPixel);
    f_body = new Font(sans, px(M.fBody), FontStyleRegular, UnitPixel);
    f_small = new Font(sans, px(M.fSmall), FontStyleRegular, UnitPixel);
    f_btn = new Font(sans, px(M.fBtn), FontStyleRegular, UnitPixel);
    f_mono = new Font(mono, px(M.fMono), FontStyleRegular, UnitPixel);
    f_mono_sm = new Font(mono, px(M.fMonoSm), FontStyleRegular, UnitPixel);

    // 登记族名（缩水字体重建时用）
    g_fontFamilyOf.clear();
    for (Font* fp : {f_h1, f_h2, f_body, f_small, f_btn}) g_fontFamilyOf[fp] = sans;
    for (Font* fp : {f_mono, f_mono_sm}) g_fontFamilyOf[fp] = mono;
    if (g_smallFonts) {
        for (auto& kv : *g_smallFonts) delete kv.second;
        g_smallFonts->clear();
    }
    MeasureTextMetrics();
    CardHeights();
}

// ---------------------------------------------------------------- 窗口过程

// 解析 "1920x1080" 这种尺寸串。
// 不用 wcstol/swscanf_s：真机上它们会静默给出 0（跨 MSVCRT/UCRT 行为不一致），
// 这里逐字符手算，只认 ASCII 数字，完全不依赖 locale 和 CRT 实现。
static int ParseInt(const wstring& s) {
    int v = 0; bool neg = false; size_t i = 0;
    while (i < s.size() && s[i] == L' ') ++i;
    if (i < s.size() && s[i] == L'-') { neg = true; ++i; }
    for (; i < s.size() && s[i] >= L'0' && s[i] <= L'9'; ++i) v = v * 10 + (s[i] - L'0');
    return neg ? -v : v;
}

static bool ParseSize(const wchar_t* s, int* outW, int* outH) {
    if (!s) return false;
    long vals[2] = {0, 0};
    int got = 0;
    bool inNum = false;
    for (const wchar_t* p = s; *p && got < 2; ++p) {
        if (*p >= L'0' && *p <= L'9') {
            vals[got] = vals[got] * 10 + (*p - L'0');
            if (vals[got] > 100000) return false;
            inNum = true;
        } else if (inNum) {
            ++got;
            inNum = false;
        }
    }
    if (inNum && got < 2) ++got;
    if (got < 2 || vals[0] <= 0 || vals[1] <= 0) return false;
    *outW = (int)vals[0];
    *outH = (int)vals[1];
    return true;
}

static RECT rc_tmp{};
static int g_reqW = 0, g_reqH = 0;
static bool g_dpiForced = false;   // --dpi 覆盖时不跟随监视器   // --size / --screen 指定的目标客户区（0=自动）

// 给定"屏幕可用工作区"，算出窗口客户区初始尺寸。
// 这条公式就是真实运行时用的那条：设计尺寸按 DPI 放大 → 夹到工作区 → 保底最小尺寸。
// 选版式：能装下标准版就用标准版，否则退紧凑版；两个都装不下就保持紧凑并允许超出屏幕
// （宁可窗口比屏幕大、能拖动看全，也不把卡片压到互相重叠或裁字）。
static void SelectMetrics(int availW, int availH) {
    const double s = UiScale();
    Metrics stay = MakeMetrics(false);
    if (availW <= 0 || availH <= 0) {                  // 没有屏幕信息：用标准版
        g_uiCompact = false;
        M = stay;
        return;
    }
    if (availW >= (int)(stay.needW * s + 0.5) && availH >= (int)(stay.needH * s + 0.5)) {
        g_uiCompact = false;
        M = stay;
    } else {
        g_uiCompact = true;
        M = MakeMetrics(true);
    }
}

static void ComputeInitialSize(int availW, int availH, int* outW, int* outH) {
    SelectMetrics(availW, availH);
    const double s = UiScale();
    int w = PX(M.needW), h = PX(M.needH);
    // 只在不牺牲最小可读尺寸的前提下留边距
    const int maxW = availW - PX(32), maxH = availH - PX(64);
    if (maxW > w) w = maxW;                  // 空间富余就铺满（4K@100% 一屏看全）
    if (maxH > h) h = maxH;
    (void)s;
    *outW = w;
    *outH = h;
}

// ---------------------------------------------------------------- 界面缩放
// 为什么要这个：DPI 只会跟着显示器走，用户想把界面放大时没有别的开关。
// 这里让几何(PX)和字号(LoadFonts 的 px)共用 UiScale()，点一下整体等比放大。
static double ParseDoubleW(const wstring& s) {
    double v = 0.0, frac = 1.0;
    bool dot = false;
    for (wchar_t c : s) {
        if (c >= L'0' && c <= L'9') {
            if (!dot) v = v * 10 + (c - L'0');
            else { frac *= 10.0; v += (c - L'0') / frac; }
        } else if (c == L'.') {
            dot = true;
        } else if (c == L' ') {
            continue;
        } else {
            break;
        }
    }
    return v;
}

static void SaveZoomToDisk() {
    EnsureDir(g_datadir);
    wchar_t buf[64];
    _snwprintf(buf, 64, L"{ \"ui_zoom\": %.2f }\n", g_zoom);
    WriteFileW(Join(g_datadir, L"ui.json"), WtoU8(buf));
}

static void LoadZoomFromDisk() {
    wstring body = ReadFileW(Join(g_datadir, L"ui.json"));
    if (body.empty()) return;
    wstring z = JsonGet(body, L"ui_zoom");
    if (z.empty()) return;
    const double v = ParseDoubleW(z);
    if (v >= 0.75 && v <= 3.0) g_zoom = v;
}

// 换缩放后：重建字体 → 重算窗口尺寸（needW/needH 随缩放变）→ 重排 → 重画
static void ApplyZoom() {
    LoadFonts();
    if (g_hwnd) {
        RECT r{0, 0, PX(M.needW), PX(M.needH)};
        AdjustWindowRectEx(&r, WS_OVERLAPPEDWINDOW, FALSE, 0);
        int ww = r.right - r.left, wh = r.bottom - r.top;
        RECT cur{};
        GetWindowRect(g_hwnd, &cur);
        if (ww < (cur.right - cur.left)) ww = cur.right - cur.left;   // 只放大不缩小，别把窗口弹小
        if (wh < (cur.bottom - cur.top)) wh = cur.bottom - cur.top;
        SetWindowPos(g_hwnd, nullptr, 0, 0, ww, wh, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
        GetClientRect(g_hwnd, &cur);
        g_W = cur.right; g_H = cur.bottom;
    }
    Layout();
    if (g_hwnd) InvalidateRect(g_hwnd, nullptr, FALSE);
}

// 给定缩放，连"紧凑版最小窗口"都放不进工作区吗？（放不进就别让人点，免得窗口比屏幕还大）
static bool ZoomFitsScreen(double zoom) {
    if (!g_hwnd) return true;
    MONITORINFO mi{};
    mi.cbSize = sizeof(mi);
    HMONITOR mon = MonitorFromWindow(g_hwnd, MONITOR_DEFAULTTONEAREST);
    if (!GetMonitorInfoW(mon, &mi)) return true;
    const double keep = g_zoom;
    g_zoom = zoom;
    const Metrics cm = MakeMetrics(true);
    const int w = PX(cm.needW), h = PX(cm.needH);
    g_zoom = keep;
    return w <= (mi.rcWork.right - mi.rcWork.left) && h <= (mi.rcWork.bottom - mi.rcWork.top);
}

static void CycleZoom() {
    static const double steps[] = {1.0, 1.25, 1.5, 1.75, 2.0};
    int idx = 0;
    for (int i = 0; i < 5; ++i) if (g_zoom >= steps[i] - 0.001) idx = i;
    double next = steps[(idx + 1) % 5];
    if (!ZoomFitsScreen(next) && next > g_zoom) {
        SetStatus(L"这块屏幕放不下更大的界面了（再大就超出屏幕），保持当前缩放", true);
        return;
    }
    g_zoom = next;
    SaveZoomToDisk();
    ApplyZoom();
    wchar_t msg[96];
    _snwprintf(msg, 96, L"界面缩放 %d%%（字号与控件一起变）", (int)(g_zoom * 100.0 + 0.5));
    SetStatus(msg);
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
            if (wp == 3) { PollGlyphJob(); return 0; }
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
            const Metrics cm = MakeMetrics(true);       // 下限按紧凑版算
            RECT r{0, 0, PX(cm.needW), PX(cm.needH)};
            AdjustWindowRectEx(&r, WS_OVERLAPPEDWINDOW, FALSE, 0);
            mmi->ptMinTrackSize.x = r.right - r.left;
            mmi->ptMinTrackSize.y = r.bottom - r.top;
            return 0;
        }
        case WM_DPICHANGED: {
            // 拖到另一块不同 DPI 的显示器：重建字体、重排布局、按系统建议尺寸调整窗口
            g_dpi = HIWORD(wp);
            if (g_dpi < 96) g_dpi = 96;
            {
                // 换了显示器（DPI 变了），新版式所需的物理像素也变了，重新选一次
                MONITORINFO mi{};
                mi.cbSize = sizeof(mi);
                HMONITOR mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
                if (GetMonitorInfoW(mon, &mi))
                    SelectMetrics(mi.rcWork.right - mi.rcWork.left, mi.rcWork.bottom - mi.rcWork.top);
            }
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
            if (g_page == 1) {
                POINT pt{GET_X_LPARAM(lp), GET_Y_LPARAM(lp)};
                ScreenToClient(hwnd, &pt);
                const int step = (delta > 0 ? 1 : -1);
                if (g_preview_rect.hit(pt.x, pt.y)) {
                    g_gpscroll = std::max(0, g_gpscroll - step);
                } else {
                    g_gscroll = std::max(0, g_gscroll - step * 3);
                }
                InvalidateRect(hwnd, nullptr, FALSE);
                return 0;
            }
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
        case WM_APP_GLINE: {
            auto* s = (wstring*)lp;
            if (s) { AppendLog(*s); delete s; }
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

    if (!g_dumpLayoutPath.empty()) {
        std::string body;
        for (const wstring& line : g_dumpItems) {
            body += WtoU8(L"T|" + line);
            body += "\n";
        }
        body += WtoU8(L"META|client=" + std::to_wstring(g_W) + L"x" + std::to_wstring(g_H) +
                      L"|dpi=" + std::to_wstring(g_dpi) +
                      L"|compact=" + std::to_wstring((int)g_uiCompact) +
                      L"|items=" + std::to_wstring(g_dumpItems.size()));
        body += "\n";
        WriteFileUtf8(g_dumpLayoutPath, body);
    }

    Gdiplus::Bitmap out(dib, nullptr);
    CLSID png;
    bool ok = GetEncoderClsid(L"image/png", &png) >= 0 && out.Save(path.c_str(), &png, nullptr) == Ok;

    DeleteObject(dib);
    DeleteDC(mem);
    ReleaseDC(nullptr, screen);
    return ok;
}

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE, LPWSTR lpCmdLine, int) {
    M = MakeMetrics(false);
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
    LoadZoomFromDisk();          // 上次点的界面缩放（存 ui.json）先读回来，再建字体
    LoadFonts();
    InitModels();

    g_buttons.push_back({B_PICK_PDF, L"选择…", {}, false, false, false, false, false});
    g_buttons.push_back({B_PICK_OUT, L"更改…", {}, false, false, false, false, false});
    g_buttons.push_back({B_EYE, L"显示", {}, false, false, true, false, false});
    g_buttons.push_back({B_START, L"开始处理", {}, true, false, false, false, false});
    g_buttons.push_back({B_OPEN, L"打开产物目录", {}, false, false, false, false, false});
    g_buttons.push_back({B_STOP, L"停止", {}, false, true, false, false, false});
    g_buttons.push_back({B_SKIP, L"跳过模型，复用 PDF 同目录的 answer.json", {}, false, false, false, false, false});
    // 手写体页
    g_buttons.push_back({B_GO_GLYPHS, L"手写体 / 字形素材…", {}, false, false, false, false, false});
    g_buttons.push_back({B_G_PICK, L"选择图片…", {}, false, false, false, false, false});
    g_buttons.push_back({B_G_CUT, L"拆分并应用", {}, true, false, false, false, false});
    g_buttons.push_back({B_G_RESTORE, L"恢复内置默认", {}, false, false, false, false, false});
    g_buttons.push_back({B_G_REFRESH, L"刷新", {}, false, false, false, false, false});
    g_buttons.push_back({B_G_BACK, L"← 返回", {}, false, false, false, false, false});
    // 右上角胶囊：点一下循环 100→125→150→175→200→100，整个界面（含字号）一起放大
    g_buttons.push_back({B_ZOOM, L"", {}, false, false, false, false, false});


    LoadConfig();
    LoadGlyphSummary();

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
        {
            size_t kz = cmd.find(L"--zoom ");
            if (kz != wstring::npos) {
                wstring rest = cmd.substr(kz + 7);
                double z = ParseDoubleW(rest);
                if (z >= 0.75 && z <= 3.0) { g_zoom = z; }
            }
        }
        size_t k = cmd.find(L"--dpi ");
        if (k != wstring::npos) {
            int d = _wtoi(cmd.c_str() + k + 6);
            if (d >= 96 && d <= 480) { g_dpi = d; g_dpiForced = true; LoadFonts(); }
        }
        k = cmd.find(L"--size ");
        if (k != wstring::npos) {
            int cw = 0, chh = 0;
            if (ParseSize(cmd.c_str() + k + 7, &cw, &chh) && cw > 200 && chh > 200) {
                g_reqW = cw;
                g_reqH = chh;
            }
        }
        // --fill-longpath：截图/演示时往"输出目录"塞一条超长路径，用来验证长文本不压字
        if (wcsstr(cmd.c_str(), L"--fill-longpath")) {
            wstring longp = L"C:\\Users\\someone-with-a-really-long-name\\Documents\\作业\\2026-2027学年\\"
                            L"高三上学期\\期末考试复习资料\\数学（理科）\\第3次模拟考试\\输出成品目录\\v1";
            if (Field* f = FindField(F_OUT)) { f->text = longp; f->caret = (int)f->text.size(); }
            if (Field* f = FindField(F_PDF)) {
                f->text = L"D:\\扫描件\\试卷\\2026届高三第一次模拟考试-数学(理科)-含答案解析-最终版.pdf";
                f->caret = (int)f->text.size();
            }
        }
        // --page glyphs：截图/启动时直接进手写体页
        if (wcsstr(cmd.c_str(), L"--page glyphs")) g_page = 1;
        // --screen WxH：假装屏幕工作区这么大（多分辨率取证用，走的是同一套尺寸公式）
        k = cmd.find(L"--screen ");
        if (k != wstring::npos) {
            int sw = 0, sh = 0;
            if (ParseSize(cmd.c_str() + k + 9, &sw, &sh) && sw > 200 && sh > 200) {
                ComputeInitialSize(sw, sh, &g_reqW, &g_reqH);   // 同一套尺寸公式，只是屏幕换成假的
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
    // --dump-args <文件>：把"解析完成后"的真实取值写盘（排障用；正常使用不触发）
    {
        wstring cmd2 = lpCmdLine ? lpCmdLine : L"";
        size_t dk = cmd2.find(L"--dump-args ");
        if (dk != wstring::npos) {
            wstring rest = cmd2.substr(dk + 12);
            while (!rest.empty() && rest.front() == L' ') rest.erase(rest.begin());
            wstring fp = rest;
            if (!fp.empty() && fp.front() == L'"') {
                size_t q = fp.find(L'"', 1);
                fp = (q == wstring::npos) ? fp.substr(1) : fp.substr(1, q - 1);
            } else {
                size_t sp = fp.find(L' ');
                if (sp != wstring::npos) fp = fp.substr(0, sp);
            }
            int pw2 = 0, ph2 = 0;
            size_t sk2 = cmd2.find(L"--screen ");
            bool parsed = (sk2 != wstring::npos) && ParseSize(cmd2.c_str() + sk2 + 9, &pw2, &ph2);
            wstring out2 = L"cmdline=[" + cmd2 + L"]\r\n";
            out2 += L"g_dpi=" + std::to_wstring(g_dpi) + L"\r\n";
            out2 += L"found_screen=" + wstring(sk2 != wstring::npos ? L"1" : L"0") + L"\r\n";
            out2 += L"parse_ok=" + wstring(parsed ? L"1" : L"0") + L"\r\n";
            out2 += L"parsed=" + std::to_wstring(pw2) + L"x" + std::to_wstring(ph2) + L"\r\n";
            out2 += L"req_after=" + std::to_wstring(g_reqW) + L"x" + std::to_wstring(g_reqH) + L"\r\n";
            out2 += L"compact=" + std::to_wstring((int)g_uiCompact) + L"\r\n";
            out2 += L"needW=" + std::to_wstring(M.needW) + L" needH=" + std::to_wstring(M.needH) + L"\r\n";
            if (g_hwnd) {
                out2 += L"monitor_dpi=" + std::to_wstring(DpiForMonitorOfWindow(g_hwnd)) + L"\r\n";
                out2 += L"window_dpi=" + std::to_wstring(DpiForWindow(g_hwnd)) + L"\r\n";
            }
            out2 += L"client=" + std::to_wstring(g_W) + L"x" + std::to_wstring(g_H) + L"\r\n";
            out2 += L"lbl_h=" + std::to_wstring(g_lblH) + L" body_h=" + std::to_wstring(g_bodyH) + L"\r\n";
            if (f_h1) out2 += L"font_h1_px=" + std::to_wstring((int)f_h1->GetSize()) + L"\r\n";
            out2 += L"ui_zoom=" + std::to_wstring((int)(g_zoom * 100.0 + 0.5)) + L"%\r\n";
            out2 += L"ui_scale=" + std::to_wstring((int)(UiScale() * 1000.0 + 0.5)) + L"/1000\r\n";
            out2 += L"field_h_px=" + std::to_wstring(PX(M.fieldH)) + L"\r\n";
            if (f_body) out2 += L"font_body_px=" + std::to_wstring((int)f_body->GetSize()) + L"\r\n";
            if (f_mono_sm) out2 += L"font_mono_sm_px=" + std::to_wstring((int)f_mono_sm->GetSize()) + L"\r\n";
            write_text_file(fp, out2);
        }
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
        {
            size_t pm = cmd.find(L"--pxmode ");
            if (pm != wstring::npos) g_pxMode = ParseInt(cmd.substr(pm + 8));
            size_t sn = cmd.find(L"--snap ");
            if (sn != wstring::npos) g_snapText = ParseInt(cmd.substr(sn + 7));
        }
        {
            size_t dl = cmd.find(L"--dump-layout ");
            if (dl != wstring::npos) {
                wstring rest2 = cmd.substr(dl + 13);
                while (!rest2.empty() && rest2.front() == L' ') rest2.erase(rest2.begin());
                wstring pth;
                if (!rest2.empty() && rest2.front() == L'"') {
                    size_t q = rest2.find(L'"', 1);
                    pth = (q == wstring::npos) ? rest2.substr(1) : rest2.substr(1, q - 1);
                } else {
                    size_t sp = rest2.find(L' ');
                    pth = (sp == wstring::npos) ? rest2 : rest2.substr(0, sp);
                }
                while (!pth.empty() && (pth.back() == L'\r' || pth.back() == L'\n')) pth.pop_back();
                g_dumpLayoutPath = pth;
            }
        }
        size_t k = cmd.find(L"--screenshot ");
        if (k != wstring::npos) {
            wstring rest = cmd.substr(k + 13);
            while (!rest.empty() && rest.front() == L' ') rest.erase(rest.begin());
            wstring path;
            if (!rest.empty() && rest.front() == L'"') {
                size_t q = rest.find(L'"', 1);
                path = (q == wstring::npos) ? rest.substr(1) : rest.substr(1, q - 1);
            } else {
                size_t sp = rest.find(L' ');       // 到第一个空格为止，剩下的算别的参数
                path = (sp == wstring::npos) ? rest : rest.substr(0, sp);
            }
            while (!path.empty() && (path.back() == L'\r' || path.back() == L'\n')) path.pop_back();
            // 截图模式下客户区以"目标尺寸"为准，而不是窗口实际尺寸：
            // 真机上屏幕比窗口小时系统会把窗口夹到屏幕内，靠窗口尺寸取证会失真。
            bool clamped = false;
            if (g_reqW > 0 && g_reqH > 0) {
                g_W = g_reqW;
                g_H = g_reqH;
            }
            {
                // 和 WM_GETMINMAXINFO 同一条下限：真实窗口拖不到比紧凑版更小，
                // 所以截图也不能画一个"真实不存在"的更小尺寸（那会算出负数矩形）。
                const Metrics cm = MakeMetrics(true);
                if (g_W < PX(cm.needW)) { g_W = PX(cm.needW); clamped = true; }
                if (g_H < PX(cm.needH)) { g_H = PX(cm.needH); clamped = true; }
            }
            Layout();
            g_lastClamped = clamped;
            bool ok = RenderToPng(path);
            // 把实际出图尺寸写进同目录的 .txt，避免"图多大"靠猜
            {
                wstring info = path + L".txt";
                HANDLE h = CreateFileW(info.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                                       FILE_ATTRIBUTE_NORMAL, nullptr);
                if (h != INVALID_HANDLE_VALUE) {
                    char buf[256];
                    int n = _snprintf_s(buf, sizeof(buf), _TRUNCATE,
                                        "client=%dx%d dpi=%d scale=%d%% ok=%d clamped=%d zoom=%d%%\r\n",
                                        g_W, g_H, g_dpi, (int)(UiScale() * 100.0 + 0.5), (int)ok,
                                        (int)g_lastClamped, (int)(g_zoom * 100.0 + 0.5));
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