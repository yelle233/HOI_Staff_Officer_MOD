// Starts the packaged Python GUI. It never searches PATH and never runs a shell.
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <strsafe.h>

namespace {

const wchar_t kTitle[] = L"随军参谋";

void Fail(const wchar_t* text) {
    MessageBoxW(nullptr, text, kTitle, MB_OK | MB_ICONERROR);
}

bool ReleaseRoot(wchar_t* root, DWORD size) {
    DWORD length = GetModuleFileNameW(nullptr, root, size);
    if (length == 0 || length >= size) return false;
    for (DWORD i = length; i > 0; --i) {
        if (root[i - 1] == L'\\') {
            root[i - 1] = L'\0';
            return true;
        }
    }
    return false;
}

}  // namespace

int WINAPI wWinMain(HINSTANCE, HINSTANCE, LPWSTR, int) {
    wchar_t root[MAX_PATH * 4];
    if (!ReleaseRoot(root, sizeof(root) / sizeof(root[0]))) {
        Fail(L"无法确定随军参谋所在的文件夹，请重新解压完整的发行包。");
        return 1;
    }

    wchar_t python[MAX_PATH * 4];
    if (FAILED(StringCchPrintfW(python, sizeof(python) / sizeof(python[0]), L"%s\\python\\pythonw.exe", root))) {
        Fail(L"随军参谋的路径过长，请移动到较短的文件夹。");
        return 1;
    }
    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES) {
        Fail(L"找不到 python\\pythonw.exe。请完整解压发行包后再打开随军参谋。");
        return 1;
    }

    // The command line is a fixed quoted absolute path plus fixed arguments.
    wchar_t command[MAX_PATH * 4 + 64];
    if (FAILED(StringCchPrintfW(command, sizeof(command) / sizeof(command[0]),
                                L"\"%s\" -I -B -m advisor --desktop", python))) {
        Fail(L"随军参谋的路径过长，请移动到较短的文件夹。");
        return 1;
    }

    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process{};
    BOOL started = CreateProcessW(python, command, nullptr, nullptr, FALSE,
                                  CREATE_NO_WINDOW, nullptr, root, &startup, &process);
    if (!started) {
        Fail(L"无法启动随军参谋，请完整解压后重试，或运行 python\\python.exe -m advisor --check。");
        return 1;
    }

    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(process.hProcess, &code);
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    if (code != 0) {
        Fail(L"随军参谋异常退出。请完整解压后重试，或运行 python\\python.exe -m advisor --check。");
    }
    return static_cast<int>(code);
}
