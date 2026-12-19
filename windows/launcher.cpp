// FreeHomework.exe —— 绿色包启动器：拉起内嵌 Python 跑 app\ui\main.py
// （同目录 runtime\pythonw.exe；参数原样转发，例如 --screenshot / --page glyphs）
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <string>
#include <vector>

static std::wstring ExeDir() {
    wchar_t buf[32768];
    DWORD n = GetModuleFileNameW(nullptr, buf, 32768);
    std::wstring p(buf, n);
    size_t k = p.find_last_of(L"\\/");
    return k == std::wstring::npos ? L"." : p.substr(0, k);
}

static bool FileExists(const std::wstring& p) {
    return GetFileAttributesW(p.c_str()) != INVALID_FILE_ATTRIBUTES;
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, LPWSTR lpCmdLine, int) {
    const std::wstring dir = ExeDir();
    std::wstring py = dir + L"\\runtime\\pythonw.exe";
    if (!FileExists(py)) py = dir + L"\\runtime\\python.exe";
    const std::wstring script = dir + L"\\app\\ui\\main.py";
    if (!FileExists(py) || !FileExists(script)) {
        MessageBoxW(nullptr, L"包不完整：缺 runtime\\pythonw.exe 或 app\\ui\\main.py",
                    L"Free Homework", MB_ICONERROR | MB_OK);
        return 1;
    }
    std::wstring cmd = L"\"" + py + L"\" -u \"" + script + L"\"";
    if (lpCmdLine && *lpCmdLine) {
        cmd += L" ";
        cmd += lpCmdLine;
    }
    std::vector<wchar_t> buf(cmd.begin(), cmd.end());
    buf.push_back(L'\0');

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(py.c_str(), buf.data(), nullptr, nullptr, FALSE,
                             CREATE_NO_WINDOW, nullptr, dir.c_str(), &si, &pi);
    if (!ok) {
        MessageBoxW(nullptr, L"启动失败：无法运行 runtime\\pythonw.exe", L"Free Homework",
                    MB_ICONERROR | MB_OK);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
