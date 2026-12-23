#include <windows.h>

extern "C" void* ProxySlots[11];
extern "C" void* ProxyResolve(unsigned int index);

namespace {
const unsigned short kOrdinals[11] = {2, 3, 4, 5, 6, 7, 8, 100, 101, 102, 103};
const DWORD kNoController = 1167;
HMODULE g_real;

DWORD ProxyMissing() {
    SetLastError(kNoController);
    return kNoController;
}
}  // namespace

extern "C" void* ProxyResolve(unsigned int index) {
    if (!g_real) {
        wchar_t path[MAX_PATH];
        GetSystemDirectoryW(path, MAX_PATH);
        wcscat_s(path, L"\\xinput1_3.dll");
        g_real = LoadLibraryW(path);
    }
    void* fn = nullptr;
    if (g_real && index < 11) fn = (void*)GetProcAddress(g_real, MAKEINTRESOURCEA(kOrdinals[index]));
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

PROXY_STUB(0, XInputGetState, 0);
PROXY_STUB(1, XInputSetState, 8);
PROXY_STUB(2, XInputGetCapabilities, 16);
PROXY_STUB(3, XInputEnable, 24);
PROXY_STUB(4, XInputGetDSoundAudioDeviceGuids, 32);
PROXY_STUB(5, XInputGetBatteryInformation, 40);
PROXY_STUB(6, XInputGetKeystroke, 48);
PROXY_STUB(7, XInputUnnamed100, 56);
PROXY_STUB(8, XInputUnnamed101, 64);
PROXY_STUB(9, XInputUnnamed102, 72);
PROXY_STUB(10, XInputUnnamed103, 80);

__asm__(".data\n"
        ".globl ProxySlots\n"
        "ProxySlots:\n"
        "\t.quad ProxyThunk0, ProxyThunk1, ProxyThunk2, ProxyThunk3, ProxyThunk4, ProxyThunk5\n"
        "\t.quad ProxyThunk6, ProxyThunk7, ProxyThunk8, ProxyThunk9, ProxyThunk10\n"
        ".text\n");
