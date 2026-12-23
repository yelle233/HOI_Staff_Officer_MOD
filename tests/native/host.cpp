#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>

#include <cstdint>
#include <cstdio>
#include <cstring>

#include "core.h"

struct XINPUT_STATE_PROBE {
    DWORD dwPacketNumber;
    unsigned char rest[16];
};

extern "C" DWORD WINAPI XInputGetState(DWORD user, XINPUT_STATE_PROBE* state);

namespace {

volatile uintptr_t g_zero = 0;

void PrintModulePath(const wchar_t* name) {
    HMODULE m = GetModuleHandleW(name);
    wchar_t path[MAX_PATH] = {};
    if (m) GetModuleFileNameW(m, path, MAX_PATH);
    printf("module %ls: %ls\n", name, m ? path : L"(not loaded)");
}

LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    return msg == WM_DESTROY ? (PostQuitMessage(0), 0) : DefWindowProcW(hwnd, msg, wp, lp);
}

}  // namespace

int main(int argc, char** argv) {
    PrintModulePath(L"xinput1_3.dll");

    XINPUT_STATE_PROBE state = {};
    DWORD rc = XInputGetState(0, &state);
    printf("XInputGetState(0) = %lu (1167 = no controller; last error %lu)\n", (unsigned long)rc,
           (unsigned long)GetLastError());

    // Windows OpenSSH sessions have no desktop for a DXGI swap chain.
    if (argc == 2 && std::strcmp(argv[1], "--pipe-only") == 0) {
        puts("waiting for local pipe checks without DXGI");
        fflush(stdout);
        Sleep(8000);
        return 0;
    }

    DWORD code = 0;
    auto nullRead = [&] {
        volatile int v = *reinterpret_cast<volatile int*>(g_zero);
        (void)v;
    };
    bool readReturned = core::Guarded(nullRead, &code);
    printf("guard null read: returned=%d code=%#lx\n", readReturned ? 1 : 0, (unsigned long)code);

    code = 0;
    auto nullCall = [&] { reinterpret_cast<void (*)()>(g_zero)(); };
    bool callReturned = core::Guarded(nullCall, &code);
    printf("guard null call: returned=%d code=%#lx\n", callReturned ? 1 : 0, (unsigned long)code);

    core::ImageInit();
    for (size_t i = 0; i < core::PatternCount(); i++) {
        long long rva = core::FoundRva(core::PatternName(i));
        printf("scan %s: %s\n", core::PatternName(i), rva < 0 ? "null" : "found");
    }

    WNDCLASSEXW wc = {sizeof wc, CS_HREDRAW | CS_VREDRAW, WndProc, 0, 0, GetModuleHandleW(nullptr), nullptr,
                      nullptr, nullptr, nullptr, L"ai_advisor_host", nullptr};
    RegisterClassExW(&wc);
    HWND hwnd = CreateWindowW(wc.lpszClassName, L"ai_advisor_host", WS_OVERLAPPEDWINDOW, 0, 0, 640, 480, nullptr,
                              nullptr, wc.hInstance, nullptr);
    DXGI_SWAP_CHAIN_DESC sd = {};
    sd.BufferCount = 1;
    sd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    sd.OutputWindow = hwnd;
    sd.SampleDesc.Count = 1;
    sd.Windowed = TRUE;
    sd.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;
    IDXGISwapChain* sc = nullptr;
    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    HRESULT hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                                               D3D11_SDK_VERSION, &sd, &sc, &dev, nullptr, &ctx);
    if (FAILED(hr))
        hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, 0, nullptr, 0,
                                           D3D11_SDK_VERSION, &sd, &sc, &dev, nullptr, &ctx);
    if (FAILED(hr)) {
        printf("D3D11 failed: %#lx\n", (unsigned long)hr);
        return 1;
    }
    ShowWindow(hwnd, SW_SHOW);
    printf("presenting for 10 seconds\n");
    fflush(stdout);
    DWORD start = GetTickCount();
    unsigned long frames = 0;
    while (GetTickCount() - start < 10000) {
        MSG msg;
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        sc->Present(0, 0);
        frames++;
        Sleep(16);
    }
    printf("presented %lu frames\n", frames);
    sc->Release();
    ctx->Release();
    dev->Release();
    DestroyWindow(hwnd);
    return 0;
}
