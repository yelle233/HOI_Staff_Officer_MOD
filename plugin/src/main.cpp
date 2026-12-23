#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>

#include "MinHook.h"
#include "core.h"
#include "data.h"
#include "server.h"
#include "text.h"

namespace {

HINSTANCE g_self;
bool g_inputHooked;

using PresentFn = HRESULT(__stdcall*)(IDXGISwapChain*, UINT, UINT);
PresentFn o_present;

HRESULT __stdcall hk_present(IDXGISwapChain* sc, UINT sync, UINT flags) {
    static bool announced = false;
    DXGI_SWAP_CHAIN_DESC desc = {};
    sc->GetDesc(&desc);
    DWORD tid = GetCurrentThreadId();
    server::NoteFrame(tid, desc.OutputWindow);
    if (!announced) {
        announced = true;
        core::Log("first Present on thread %lu, window %p", (unsigned long)tid, (void*)desc.OutputWindow);
    }
    if (!g_inputHooked && desc.OutputWindow) {
        g_inputHooked = true;
        bool ok = text::HookInput(desc.OutputWindow, g_self);
        core::Log(ok ? "enter key hook on" : "enter key hook FAILED");
    }
    text::OnFrame();
    server::RunQueued();
    return o_present(sc, sync, flags);
}

// IDXGISwapChain::Present is vtable slot 8.
void* PresentAddress() {
    WNDCLASSEXW wc = {sizeof wc, CS_CLASSDC, DefWindowProcW, 0, 0, GetModuleHandleW(nullptr), nullptr,
                      nullptr, nullptr, nullptr, L"ai_advisor_dummy", nullptr};
    RegisterClassExW(&wc);
    HWND hwnd = CreateWindowW(wc.lpszClassName, L"", WS_OVERLAPPEDWINDOW, 0, 0, 100, 100, nullptr, nullptr,
                              wc.hInstance, nullptr);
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
    void* fn = nullptr;
    HRESULT hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                                               D3D11_SDK_VERSION, &sd, &sc, &dev, nullptr, &ctx);
    if (FAILED(hr))
        hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, 0, nullptr, 0,
                                           D3D11_SDK_VERSION, &sd, &sc, &dev, nullptr, &ctx);
    if (SUCCEEDED(hr)) fn = (*(void***)sc)[8];
    else core::Log("dummy D3D11 device failed: %#lx", (unsigned long)hr);
    if (sc) sc->Release();
    if (ctx) ctx->Release();
    if (dev) dev->Release();
    DestroyWindow(hwnd);
    UnregisterClassW(wc.lpszClassName, wc.hInstance);
    return fn;
}

DWORD WINAPI InitThread(void*) {
    core::Log("---- plugin loaded into pid %lu ----", (unsigned long)GetCurrentProcessId());
    wchar_t ime[64] = {};
    GetEnvironmentVariableW(L"SDL_IME_SHOW_UI", ime, 64);
    core::Log("SDL_IME_SHOW_UI=%ls", ime[0] ? ime : L"(unset)");
    if (!core::ImageInit() || !core::SupportedProcess()) {
        core::Log("unsupported game build; text and data disabled");
        server::Start();
        return 0;
    }

    if (MH_Initialize() != MH_OK) {
        core::Log("MinHook init failed");
        return 0;
    }
    text::Init();
    data::Init();

    void* present = PresentAddress();
    bool hooked = present && MH_CreateHook(present, reinterpret_cast<void*>(&hk_present), (void**)&o_present) == MH_OK &&
                  MH_EnableHook(present) == MH_OK;
    core::Log(hooked ? "Present hook on" : "Present hook FAILED");
    server::SetPresentHooked(hooked);
    server::Start();
    return 0;
}

}  // namespace

BOOL WINAPI DllMain(HINSTANCE self, DWORD reason, void*) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(self);
        g_self = self;
        core::LogInit(self);
        if (!GetEnvironmentVariableW(L"SDL_IME_SHOW_UI", nullptr, 0)) SetEnvironmentVariableW(L"SDL_IME_SHOW_UI", L"1");
        if (HANDLE h = CreateThread(nullptr, 0, InitThread, nullptr, 0, nullptr)) CloseHandle(h);
    }
    return TRUE;
}
