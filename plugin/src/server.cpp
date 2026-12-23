#include "server.h"

#include <cstdio>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "core.h"
#include "data.h"
#include "text.h"

namespace server {
namespace {

const char* const kPipeName = "\\\\.\\pipe\\hoi4_ai_advisor";
const char* const kPluginVersion = "0.1.0";
const int kMaxPerFrame = 8;
const DWORD kReplyTimeoutMs = 15000;
const DWORD kWorldTimeoutMs = 120000;
const char kSep = '\x1f';

struct Job {
    std::string request;
    std::string reply;
    HANDLE done = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    ~Job() { CloseHandle(done); }
};

std::mutex g_queueLock;
std::deque<std::shared_ptr<Job>> g_queue;
volatile DWORD g_frameThread = 0;
volatile HWND g_hwnd = nullptr;
volatile bool g_presentHooked = false;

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

std::wstring WideFromUtf8(const std::string& s) {
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    std::wstring out(n, L'\0');
    if (n > 0) MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &out[0], n);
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
    std::string language;
    bool hasLanguage = text::Language(&language);

    std::string j = "{";
    j += "\"version\": " + JsonOrNull(core::GameVersion());
    j += ", \"plugin\": " + JsonString(kPluginVersion);
    j += ", \"exe\": " + JsonString(Utf8FromWide(exePath));
    j += ", \"pid\": " + std::to_string(GetCurrentProcessId());
    j += ", \"language\": " + (hasLanguage ? JsonString(language) : std::string("null"));
    j += ", \"modules\": {\"text\": " + std::string(text::Ready() ? "true" : "false");
    j += ", \"box\": " + std::string(text::BoxReady() ? "true" : "false");
    j += ", \"data\": " + std::string(data::Ready() ? "true" : "false") + "}";
    j += ", \"present\": " + std::string(g_presentHooked ? "true" : "false");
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
        if (!has(1)) return Err("usage: box.get NAME");
        if (!text::BoxReady()) return Err("box module unavailable");
        std::string utf8;
        if (!text::BoxGet(f[1], &utf8)) return Err("not seen");
        return Ok(utf8);
    }
    if (cmd == "box.clear") {
        if (!has(1)) return Err("usage: box.clear NAME");
        if (!text::BoxReady()) return Err("box module unavailable");
        if (!text::BoxClear(f[1])) return Err("box not open");
        return Ok("");
    }
    if (cmd == "submit.poll") {
        if (!has(1)) return Err("usage: submit.poll NAME");
        if (!text::BoxReady()) return Err("box module unavailable");
        std::string utf8;
        if (!text::TakeSubmit(f[1], &utf8)) return Err("empty");
        return Ok(utf8);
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
    if (cmd == "world") {
        if (!has(1)) return Err("usage: world PATH");
        if (!data::Ready()) return Err("data module unavailable");
        std::string json, err;
        if (!data::World(WideFromUtf8(f[1]), &json, &err) && json.empty()) return Err(err);
        return Ok(json);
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
    {
        std::lock_guard<std::mutex> lock(g_queueLock);
        g_queue.push_back(job);
    }
    DWORD timeout = f[0] == "world" ? kWorldTimeoutMs : kReplyTimeoutMs;
    if (WaitForSingleObject(job->done, timeout) != WAIT_OBJECT_0) return Err("timeout");
    return job->reply;
}

DWORD WINAPI ClientThread(void* p) {
    HANDLE pipe = (HANDLE)p;
    std::string req;
    char buf[4096];
    DWORD got = 0;
    for (;;) {
        BOOL ok = ReadFile(pipe, buf, sizeof buf, &got, nullptr);
        if (got) req.append(buf, got);
        if (ok) break;
        if (GetLastError() != ERROR_MORE_DATA) {
            req.clear();
            break;
        }
    }
    if (!req.empty()) {
        std::string reply = HandleRequest(req);
        DWORD wrote = 0;
        WriteFile(pipe, reply.data(), (DWORD)reply.size(), &wrote, nullptr);
        FlushFileBuffers(pipe);
    }
    DisconnectNamedPipe(pipe);
    CloseHandle(pipe);
    return 0;
}

DWORD WINAPI PipeThread(void*) {
    for (;;) {
        HANDLE pipe = CreateNamedPipeA(kPipeName, PIPE_ACCESS_DUPLEX,
                                       PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                       PIPE_UNLIMITED_INSTANCES, 64 * 1024, 64 * 1024, 0, nullptr);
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
    HANDLE h = CreateThread(nullptr, 0, PipeThread, nullptr, 0, nullptr);
    if (!h) {
        core::Log("pipe thread failed: %lu", GetLastError());
        return false;
    }
    CloseHandle(h);
    core::Log("pipe listening on %s", kPipeName);
    return true;
}

void NoteFrame(DWORD thread, HWND hwnd) {
    g_frameThread = thread;
    g_hwnd = hwnd;
}

void SetPresentHooked(bool hooked) { g_presentHooked = hooked; }

void RunQueued() {
    for (int i = 0; i < kMaxPerFrame; i++) {
        std::shared_ptr<Job> job;
        {
            std::lock_guard<std::mutex> lock(g_queueLock);
            if (g_queue.empty()) return;
            job = g_queue.front();
            g_queue.pop_front();
        }
        RunJob(job);
    }
}

}  // namespace server
