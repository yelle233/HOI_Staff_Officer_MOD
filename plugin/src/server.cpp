#include "server.h"

#include <sddl.h>
#include <atomic>
#include <cstdio>
#include <memory>
#include <string>
#include <vector>

#include "core.h"
#include "data.h"
#include "text.h"

namespace server {
namespace {

const char* const kPipeName = "\\\\.\\pipe\\hoi4_ai_advisor";
const char* const kPluginVersion = "0.2.0";
const char* const kBoxName = "ai_advisor_input";
const size_t kMaxRequestBytes = 16 * 1024;
const int kMaxPerFrame = 8;
const DWORD kReplyTimeoutMs = 15000;
const char kSep = '\x1f';

struct Job {
    std::string request;
    std::string reply;
    HANDLE done = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    ~Job() { if (done) CloseHandle(done); }
};

core::PendingJobs<std::shared_ptr<Job>> g_queue;
volatile DWORD g_frameThread = 0;
volatile HWND g_hwnd = nullptr;
volatile bool g_presentHooked = false;
std::atomic<uint64_t> g_presentCount{0};

std::vector<std::string> Split(const std::string& s) {
    std::vector<std::string> out;
    size_t pos = 0;
    for (;;) {
        size_t next = s.find(kSep, pos);
        if (next == std::string::npos) {
            out.push_back(s.substr(pos));
            return out;
        }
        out.push_back(s.substr(pos, next - pos));
        pos = next + 1;
    }
}

std::string Ok(const std::string& content) { return std::string("OK") + kSep + content; }
std::string Err(const std::string& message) { return std::string("ERR") + kSep + message; }

std::string Utf8FromWide(const wchar_t* w) {
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    if (n <= 1) return std::string();
    std::string out(n - 1, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w, -1, &out[0], n, nullptr, nullptr);
    return out;
}

std::string JsonString(const std::string& s) {
    std::string out = "\"";
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') {
            out += '\\';
            out += (char)c;
        } else if (c < 0x20) {
            char buf[8];
            snprintf(buf, sizeof buf, "\\u%04x", c);
            out += buf;
        } else {
            out += (char)c;
        }
    }
    return out + "\"";
}

std::string JsonOrNull(const char* s) { return s ? JsonString(s) : std::string("null"); }

std::string StatusJson() {
    wchar_t exePath[MAX_PATH] = {};
    GetModuleFileNameW(nullptr, exePath, MAX_PATH);

    std::string j = "{";
    j += "\"version\": " + JsonOrNull(core::GameVersion());
    j += ", \"plugin\": " + JsonString(kPluginVersion);
    j += ", \"supported\": " + std::string(core::SupportedProcess() ? "true" : "false");
    j += ", \"exe\": " + JsonString(Utf8FromWide(exePath));
    j += ", \"pid\": " + std::to_string(GetCurrentProcessId());
    j += ", \"language\": null";
    j += ", \"modules\": {\"text\": " + std::string(text::Ready() ? "true" : "false");
    j += ", \"box\": " + std::string(text::BoxReady() ? "true" : "false");
    j += ", \"data\": " + std::string(data::Ready() ? "true" : "false") + "}";
    j += ", \"present\": " + std::string(g_presentHooked ? "true" : "false");
    j += ", \"present_count\": " + std::to_string(g_presentCount.load(std::memory_order_relaxed));
    j += ", \"scan\": {";
    for (size_t i = 0; i < core::PatternCount(); i++) {
        if (i) j += ", ";
        const char* name = core::PatternName(i);
        long long rva = core::FoundRva(name);
        j += JsonString(name) + ": {\"rva\": " + (rva < 0 ? std::string("null") : std::to_string(rva)) +
             ", \"count\": " + std::to_string(core::FoundCount(name)) + "}";
    }
    j += "}";
    j += ", \"frame_thread\": " + std::to_string((unsigned long)g_frameThread);
    j += ", \"hwnd\": " + std::to_string((unsigned long long)(uintptr_t)g_hwnd);
    return j + "}";
}

std::string Dispatch(const std::string& request) {
    std::vector<std::string> f = Split(request);
    const std::string& cmd = f[0];
    auto has = [&](size_t n) { return f.size() > n; };

    if (cmd == "loc.set") {
        if (!has(2)) return Err("usage: loc.set KEY TEXT");
        if (!text::Ready()) return Err("text module unavailable");
        std::string err;
        if (!text::LocSet(f[1], f[2], &err)) return Err(err);
        return Ok("");
    }
    if (cmd == "loc.hex") {
        if (!has(1)) return Err("usage: loc.hex KEY");
        if (!text::Ready()) return Err("text module unavailable");
        std::string hex, err;
        if (!text::LocHex(f[1], &hex, &err)) return Err(err);
        return Ok(hex);
    }
    if (cmd == "box.get") {
        if (!has(1) || f[1] != kBoxName) return Err("box not allowed");
        if (!text::BoxReady()) return Err("box module unavailable");
        std::string utf8;
        if (!text::BoxGet(f[1], &utf8)) return Err("not seen");
        return Ok(utf8);
    }
    if (cmd == "box.clear") {
        if (!has(1) || f[1] != kBoxName) return Err("box not allowed");
        if (!text::BoxReady()) return Err("box module unavailable");
        if (!text::BoxClear(f[1])) return Err("box not open");
        return Ok("");
    }
    if (cmd == "submit.poll") {
        if (!has(1) || f[1] != kBoxName) return Err("box not allowed");
        if (!text::BoxReady()) return Err("box module unavailable");
        std::string utf8;
        if (!text::TakeSubmit(f[1], &utf8)) return Err("empty");
        return Ok(utf8);
    }
    if (cmd == "event.get") {
        if (!text::Ready()) return Err("text module unavailable");
        std::string json;
        if (!text::ActiveEvent(&json)) return Ok("");
        return Ok(json);
    }
    if (cmd == "hotkey.set") {
        if (!has(2)) return Err("usage: hotkey.set VK MODS");
        unsigned vk = (unsigned)strtoul(f[1].c_str(), nullptr, 10);
        unsigned mods = (unsigned)strtoul(f[2].c_str(), nullptr, 10);
        if (!text::SetHotkey(vk, mods)) return Err("invalid hotkey");
        return Ok("");
    }
    if (cmd == "player") {
        if (!data::Ready()) return Err("data module unavailable");
        std::string tag, err;
        if (!data::Player(&tag, &err)) return Err(err);
        return Ok(tag);
    }
    if (cmd == "country") {
        if (!has(1)) return Err("usage: country TAG");
        if (!data::Ready()) return Err("data module unavailable");
        std::string out, err;
        double ms = 0;
        if (!data::Country(f[1], &out, &ms, &err)) return Err(err);
        char msText[32];
        snprintf(msText, sizeof msText, "%.3f", ms);
        return Ok(std::string(msText) + kSep + out);
    }
    if (cmd == "country.any") {
        if (!has(1)) return Err("usage: country.any TAG");
        if (!data::Ready()) return Err("data module unavailable");
        std::string out, err;
        double ms = 0;
        if (!data::CountryAny(f[1], &out, &ms, &err)) return Err(err);
        char msText[32];
        snprintf(msText, sizeof msText, "%.3f", ms);
        return Ok(std::string(msText) + kSep + out);
    }
    if (cmd == "world.meta") {
        if (!data::Ready()) return Err("data module unavailable");
        std::string out, err;
        double ms = 0;
        if (!data::WorldMeta(&out, &ms, &err)) return Err(err);
        char msText[32];
        snprintf(msText, sizeof msText, "%.3f", ms);
        return Ok(std::string(msText) + kSep + out);
    }
    if (cmd == "provinces") {
        if (!has(1)) return Err("usage: provinces IDS");
        if (!data::Ready()) return Err("data module unavailable");
        std::string out, err;
        double ms = 0;
        if (!data::Provinces(f[1], &out, &ms, &err)) return Err(err);
        char msText[32];
        snprintf(msText, sizeof msText, "%.3f", ms);
        return Ok(std::string(msText) + kSep + out);
    }
    if (cmd == "states") {
        if (!data::Ready()) return Err("data module unavailable");
        std::string out, err;
        double ms = 0;
        if (!data::States(has(1) ? f[1] : std::string(), &out, &ms, &err)) return Err(err);
        char msText[32];
        snprintf(msText, sizeof msText, "%.3f", ms);
        return Ok(std::string(msText) + kSep + out);
    }
    if (cmd == "world.section") {
        if (!has(1)) return Err("usage: world.section NAME");
        if (!data::Ready()) return Err("data module unavailable");
        std::string out, err;
        double ms = 0;
        if (!data::WorldSection(f[1], &out, &ms, &err)) return Err(err);
        char msText[32];
        snprintf(msText, sizeof msText, "%.3f", ms);
        return Ok(std::string(msText) + kSep + out);
    }
    return Err("unknown command");
}

void RunJob(const std::shared_ptr<Job>& job) {
    job->reply = Dispatch(job->request);
    SetEvent(job->done);
}

std::string HandleRequest(const std::string& request) {
    std::vector<std::string> f = Split(request);
    if (f[0] == "status") return Ok(StatusJson());
    if (!g_presentHooked) return Err("frame hook not active");

    auto job = std::make_shared<Job>();
    job->request = request;
    if (!job->done || !g_queue.Push(job)) return Err("busy");
    if (WaitForSingleObject(job->done, kReplyTimeoutMs) != WAIT_OBJECT_0) {
        g_queue.Cancel(job);
        return Err("timeout");
    }
    return job->reply;
}

DWORD WINAPI ClientThread(void* p) {
    HANDLE pipe = (HANDLE)p;
    std::string req;
    char buf[4096];
    DWORD got = 0;
    bool tooLarge = false;
    for (;;) {
        BOOL ok = ReadFile(pipe, buf, sizeof buf, &got, nullptr);
        if (got) req.append(buf, got);
        if (req.size() > kMaxRequestBytes) {
            tooLarge = true;
            break;
        }
        if (ok) break;
        if (GetLastError() != ERROR_MORE_DATA) {
            req.clear();
            break;
        }
    }
    if (tooLarge) {
        std::string reply = Err("request too large");
        DWORD wrote = 0;
        WriteFile(pipe, reply.data(), (DWORD)reply.size(), &wrote, nullptr);
        FlushFileBuffers(pipe);
    } else if (!req.empty()) {
        std::string reply = HandleRequest(req);
        DWORD wrote = 0;
        WriteFile(pipe, reply.data(), (DWORD)reply.size(), &wrote, nullptr);
        FlushFileBuffers(pipe);
    }
    DisconnectNamedPipe(pipe);
    CloseHandle(pipe);
    return 0;
}

PSECURITY_DESCRIPTOR g_pipeSecurity;

bool BuildCurrentUserSecurity(SECURITY_ATTRIBUTES* sa) {
    HANDLE token = nullptr;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return false;
    DWORD needed = 0;
    GetTokenInformation(token, TokenUser, nullptr, 0, &needed);
    std::vector<BYTE> buffer(needed);
    bool ok = needed > 0 && GetTokenInformation(token, TokenUser, buffer.data(), needed, &needed);
    CloseHandle(token);
    if (!ok) return false;
    LPWSTR sid = nullptr;
    auto* user = reinterpret_cast<TOKEN_USER*>(buffer.data());
    if (!ConvertSidToStringSidW(user->User.Sid, &sid)) return false;
    std::wstring sddl = std::wstring(L"D:P(A;;GA;;;") + sid + L")";
    LocalFree(sid);
    ok = ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl.c_str(), SDDL_REVISION_1, &g_pipeSecurity,
                                                              nullptr) != FALSE;
    if (!ok) return false;
    sa->nLength = sizeof(SECURITY_ATTRIBUTES);
    sa->lpSecurityDescriptor = g_pipeSecurity;
    sa->bInheritHandle = FALSE;
    return true;
}

DWORD WINAPI PipeThread(void* p) {
    auto* sa = static_cast<SECURITY_ATTRIBUTES*>(p);
    for (;;) {
        HANDLE pipe = CreateNamedPipeA(kPipeName, PIPE_ACCESS_DUPLEX,
                                       PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                       PIPE_UNLIMITED_INSTANCES, 64 * 1024, 64 * 1024, 0, sa);
        if (pipe == INVALID_HANDLE_VALUE) {
            core::Log("CreateNamedPipe failed: %lu", GetLastError());
            Sleep(2000);
            continue;
        }
        if (ConnectNamedPipe(pipe, nullptr) || GetLastError() == ERROR_PIPE_CONNECTED) {
            if (HANDLE h = CreateThread(nullptr, 0, ClientThread, pipe, 0, nullptr)) {
                CloseHandle(h);
                continue;
            }
        }
        DisconnectNamedPipe(pipe);
        CloseHandle(pipe);
    }
}

}  // namespace

bool Start() {
    static SECURITY_ATTRIBUTES sa = {};
    if (!BuildCurrentUserSecurity(&sa)) {
        core::Log("pipe not started: cannot build a current-user security descriptor (error %lu)", GetLastError());
        return false;
    }
    HANDLE h = CreateThread(nullptr, 0, PipeThread, &sa, 0, nullptr);
    if (!h) {
        core::Log("pipe thread failed: %lu", GetLastError());
        return false;
    }
    CloseHandle(h);
    core::Log("pipe listening on %s", kPipeName);
    return true;
}

void NoteFrame(DWORD thread, HWND hwnd) {
    g_presentCount.fetch_add(1, std::memory_order_relaxed);
    g_frameThread = thread;
    g_hwnd = hwnd;
}

void SetPresentHooked(bool hooked) { g_presentHooked = hooked; }

void RunQueued() {
    for (int i = 0; i < kMaxPerFrame; i++) {
        auto job = g_queue.Pop();
        if (!job) return;
        RunJob(job);
    }
}

}  // namespace server
