#include <windows.h>

extern "C" void* ProxySlots[17];
extern "C" void* ProxyResolve(unsigned int index);

namespace {
const char* const kExports[17] = {
    "GetFileVersionInfoA",     "GetFileVersionInfoByHandle", "GetFileVersionInfoExA",     "GetFileVersionInfoExW",
    "GetFileVersionInfoSizeA", "GetFileVersionInfoSizeExA",  "GetFileVersionInfoSizeExW", "GetFileVersionInfoSizeW",
    "GetFileVersionInfoW",     "VerFindFileA",               "VerFindFileW",              "VerInstallFileA",
    "VerInstallFileW",         "VerLanguageNameA",           "VerLanguageNameW",          "VerQueryValueA",
    "VerQueryValueW",
};
HMODULE g_real;
}  // namespace

namespace {
int ProxyMissing() {
    SetLastError(ERROR_PROC_NOT_FOUND);
    return 0;
}
}  // namespace

extern "C" void* ProxyResolve(unsigned int index) {
    if (!g_real) {
        wchar_t path[MAX_PATH];
        GetSystemDirectoryW(path, MAX_PATH);
        wcscat_s(path, L"\\version.dll");
        g_real = LoadLibraryW(path);
    }
    void* fn = g_real && index < 17 ? (void*)GetProcAddress(g_real, kExports[index]) : nullptr;
    if (!fn) fn = (void*)&ProxyMissing;
    ProxySlots[index] = fn;
    return fn;
}

#define PROXY_STUB(index, name, offset)                                                                  \
    __asm__(".text\n"                                                                                     \
            ".globl " #name "\n"                                                                          \
            #name ":\n"                                                                                   \
            "\tjmp *ProxySlots+" #offset "(%rip)\n"                                                       \
            "ProxyThunk" #index ":\n"                                                                     \
            "\tpush %rcx\n\tpush %rdx\n\tpush %r8\n\tpush %r9\n"                                          \
            "\tsub $40, %rsp\n"                                                                           \
            "\tmov $" #index ", %ecx\n"                                                                   \
            "\tcall ProxyResolve\n"                                                                       \
            "\tadd $40, %rsp\n"                                                                           \
            "\tpop %r9\n\tpop %r8\n\tpop %rdx\n\tpop %rcx\n"                                              \
            "\tjmp *%rax\n")

PROXY_STUB(0, GetFileVersionInfoA, 0);
PROXY_STUB(1, GetFileVersionInfoByHandle, 8);
PROXY_STUB(2, GetFileVersionInfoExA, 16);
PROXY_STUB(3, GetFileVersionInfoExW, 24);
PROXY_STUB(4, GetFileVersionInfoSizeA, 32);
PROXY_STUB(5, GetFileVersionInfoSizeExA, 40);
PROXY_STUB(6, GetFileVersionInfoSizeExW, 48);
PROXY_STUB(7, GetFileVersionInfoSizeW, 56);
PROXY_STUB(8, GetFileVersionInfoW, 64);
PROXY_STUB(9, VerFindFileA, 72);
PROXY_STUB(10, VerFindFileW, 80);
PROXY_STUB(11, VerInstallFileA, 88);
PROXY_STUB(12, VerInstallFileW, 96);
PROXY_STUB(13, VerLanguageNameA, 104);
PROXY_STUB(14, VerLanguageNameW, 112);
PROXY_STUB(15, VerQueryValueA, 120);
PROXY_STUB(16, VerQueryValueW, 128);

__asm__(".data\n"
        ".globl ProxySlots\n"
        "ProxySlots:\n"
        "\t.quad ProxyThunk0, ProxyThunk1, ProxyThunk2, ProxyThunk3, ProxyThunk4, ProxyThunk5\n"
        "\t.quad ProxyThunk6, ProxyThunk7, ProxyThunk8, ProxyThunk9, ProxyThunk10, ProxyThunk11\n"
        "\t.quad ProxyThunk12, ProxyThunk13, ProxyThunk14, ProxyThunk15, ProxyThunk16\n"
        ".text\n");
