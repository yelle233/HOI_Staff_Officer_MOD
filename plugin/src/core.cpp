#include "core.h"

#include <cctype>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <string>

#ifdef _WIN32
#include <wchar.h>
#endif

namespace core {
namespace {

constexpr int kMaxTokens = 256;

struct PatternDef {
    const char* name;
    const char* pattern;
};

const PatternDef kPatterns[] = {
#define PATTERN(name, pattern) {#name, pattern},
#include "patterns.inc"
#undef PATTERN
};
constexpr size_t kPatternCount = sizeof(kPatterns) / sizeof(kPatterns[0]);

uint8_t* g_base;
uint8_t* g_textStart;
uint8_t* g_textEnd;
uint8_t* g_found[kPatternCount];
int g_counts[kPatternCount];
bool g_searched[kPatternCount];
std::string g_gameVersion;

std::mutex g_logLock;
#ifdef _WIN32
wchar_t g_logPath[MAX_PATH];
#endif

int HexValue(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return 0;
}

uint8_t* Search(const PatternDef& def, int* count) {
    uint8_t* hit = nullptr;
    int n = 0;
    DWORD code = 0;
    auto scan = [&] { hit = FindIn(g_textStart, g_textEnd, def.pattern, &n); };
    if (!Guarded(scan, &code)) {
        Log("pattern %s: scan raised exception %#lx", def.name, (unsigned long)code);
        *count = 0;
        return nullptr;
    }
    *count = n;
    return hit;
}

uint8_t* Lookup(size_t index) {
    if (!g_searched[index]) {
        g_searched[index] = true;
        int count = 0;
        uint8_t* hit = Search(kPatterns[index], &count);
        g_counts[index] = count;
        if (count == 1) {
            g_found[index] = hit;
            Log("pattern %s: unique at hoi4+%#llx", kPatterns[index].name,
                (unsigned long long)(hit - g_base));
        } else {
            g_found[index] = nullptr;
            Log("pattern %s: %s (%d matches)", kPatterns[index].name,
                count == 0 ? "missing" : "ambiguous", count);
        }
    }
    return g_found[index];
}

}  // namespace

void LogInit(HMODULE self) {
#ifdef _WIN32
    GetModuleFileNameW(self, g_logPath, MAX_PATH);
    wchar_t* slash = wcsrchr(g_logPath, L'\\');
    if (slash) wcscpy_s(slash + 1, MAX_PATH - (slash + 1 - g_logPath), L"hoi4_ai_advisor.log");
    FILE* f = nullptr;
    if (_wfopen_s(&f, g_logPath, L"wb") == 0 && f) fclose(f);
#else
    (void)self;
#endif
}

void Log(const char* fmt, ...) {
    char line[1024];
    int n = 0;
#ifdef _WIN32
    SYSTEMTIME t;
    GetLocalTime(&t);
    n = snprintf(line, sizeof line, "%02d:%02d:%02d.%03d [tid %5lu] ", t.wHour, t.wMinute, t.wSecond,
                 t.wMilliseconds, (unsigned long)GetCurrentThreadId());
#endif
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line + n, sizeof line - n - 2, fmt, ap);
    va_end(ap);
    std::strcat(line, "\n");
    std::lock_guard<std::mutex> lock(g_logLock);
#ifdef _WIN32
    FILE* f = nullptr;
    if (_wfopen_s(&f, g_logPath, L"ab") == 0 && f) {
        fputs(line, f);
        fclose(f);
    }
#else
    fputs(line, stderr);
#endif
}

#ifdef _WIN32
namespace {
bool ScanVersion(uint8_t* rdataStart, uint8_t* rdataEnd, const uint8_t** out, size_t* len) {
    for (uint8_t* c = rdataStart + 1; c + 4 < rdataEnd; c++) {
        if (c[0] != ' ' || c[1] != 'v' || c[2] < '1' || c[2] > '9') continue;
        uint8_t* s = c;
        while (s > rdataStart && (isalpha(s[-1]) || s[-1] == ' ' || s[-1] == '\'')) s--;
        if (s == c || s[-1] != 0 || !isupper(*s)) continue;
        uint8_t* t = c + 2;
        int dots = 0;
        while (t < rdataEnd && (isdigit(*t) || (*t >= 'a' && *t <= 'f') || *t == '.')) dots += *t++ == '.';
        if (t >= rdataEnd || *t != 0 || dots < 3) continue;
        *out = s;
        *len = t - s;
        return true;
    }
    return false;
}
}  // namespace

bool ImageInit() {
    bool ok = false;
    DWORD code = 0, stamp = 0, imageSize = 0;
    const uint8_t* version = nullptr;
    size_t versionLen = 0;
    auto init = [&] {
        g_base = (uint8_t*)GetModuleHandleW(nullptr);
        auto dos = (IMAGE_DOS_HEADER*)g_base;
        auto nt = (IMAGE_NT_HEADERS*)(g_base + dos->e_lfanew);
        stamp = nt->FileHeader.TimeDateStamp;
        imageSize = nt->OptionalHeader.SizeOfImage;
        auto sec = IMAGE_FIRST_SECTION(nt);
        for (int i = 0; i < nt->FileHeader.NumberOfSections; i++, sec++) {
            if (!memcmp(sec->Name, ".text", 5)) {
                g_textStart = g_base + sec->VirtualAddress;
                g_textEnd = g_textStart + sec->Misc.VirtualSize;
            }
        }
        sec = IMAGE_FIRST_SECTION(nt);
        for (int i = 0; i < nt->FileHeader.NumberOfSections; i++, sec++) {
            if (!memcmp(sec->Name, ".rdata", 6)) {
                uint8_t* a = g_base + sec->VirtualAddress;
                if (ScanVersion(a, a + sec->Misc.VirtualSize, &version, &versionLen)) break;
            }
        }
        ok = g_textStart != nullptr;
    };
    if (!Guarded(init, &code)) {
        Log("image: reading the PE header raised exception %#lx", (unsigned long)code);
        return false;
    }
    if (version) g_gameVersion.assign((const char*)version, versionLen);
    Log("game: %s, exe timestamp %08lx, image size %#lx",
        g_gameVersion.empty() ? "version string not found" : g_gameVersion.c_str(), (unsigned long)stamp,
        (unsigned long)imageSize);
    if (!ok) {
        Log("image: no .text section");
        return false;
    }
    Log("image: base %p, .text %p-%p", (void*)g_base, (void*)g_textStart, (void*)g_textEnd);
    for (size_t i = 0; i < kPatternCount; i++) Lookup(i);
    return true;
}
#else
bool ImageInit() { return false; }
#endif

uint8_t* Base() { return g_base; }

bool InText(const void* p) {
    return (const uint8_t*)p >= g_textStart && (const uint8_t*)p < g_textEnd;
}

const char* GameVersion() { return g_gameVersion.empty() ? nullptr : g_gameVersion.c_str(); }

bool SupportedGame(const char* version) {
    return version && std::strcmp(version, "Operation Postern v1.20.2.1.0f3f") == 0;
}

#ifdef _WIN32
bool SupportedProcess() {
    wchar_t path[MAX_PATH] = {};
    DWORD n = GetModuleFileNameW(nullptr, path, MAX_PATH);
    if (!n || n >= MAX_PATH) return false;
    const wchar_t* slash = wcsrchr(path, L'\\');
    return _wcsicmp(slash ? slash + 1 : path, L"hoi4.exe") == 0 && SupportedGame(GameVersion());
}
#endif

uint8_t* FindIn(uint8_t* from, uint8_t* to, const char* pattern, int* count) {
    int bytes[kMaxTokens];
    int n = 0;
    for (const char* p = pattern; *p;) {
        if (*p == ' ') {
            p++;
            continue;
        }
        if (n == kMaxTokens) return nullptr;
        if (p[0] == '?') {
            bytes[n++] = -1;
            p += (p[1] == '?') ? 2 : 1;
        } else {
            bytes[n++] = HexValue(p[0]) * 16 + HexValue(p[1]);
            p += 2;
        }
    }
    uint8_t* first = nullptr;
    int hits = 0;
    if (n > 0) {
        for (uint8_t* c = from; c + n <= to; c++) {
            int i = 0;
            while (i < n && (bytes[i] < 0 || c[i] == bytes[i])) i++;
            if (i == n) {
                if (!first) first = c;
                hits++;
            }
        }
    }
    if (count) *count = hits;
    return first;
}

uint8_t* Find(const char* name) {
    for (size_t i = 0; i < kPatternCount; i++)
        if (!std::strcmp(kPatterns[i].name, name)) return Lookup(i);
    return nullptr;
}

int FoundCount(const char* name) {
    for (size_t i = 0; i < kPatternCount; i++)
        if (!std::strcmp(kPatterns[i].name, name)) return g_counts[i];
    return 0;
}

long long FoundRva(const char* name) {
    for (size_t i = 0; i < kPatternCount; i++)
        if (!std::strcmp(kPatterns[i].name, name)) return g_found[i] ? (long long)(g_found[i] - g_base) : -1;
    return -1;
}

size_t PatternCount() { return kPatternCount; }
const char* PatternName(size_t index) { return kPatterns[index].name; }

uint8_t* Rel32(uint8_t* insn, int dispOffset, int insnLen) {
    int32_t disp;
    std::memcpy(&disp, insn + dispOffset, sizeof disp);
    return insn + insnLen + disp;
}

uint8_t* CallTarget(uint8_t* call) {
    if (!call || *call != 0xE8) return nullptr;
    return Rel32(call, 1, 5);
}

bool ValidNationTag(const char* tag) {
    if (!tag || std::strlen(tag) != 3) return false;
    if (!(tag[0] >= 'A' && tag[0] <= 'Z')) return false;
    for (int i = 1; i < 3; i++) {
        bool upper = tag[i] >= 'A' && tag[i] <= 'Z';
        bool digit = tag[i] >= '0' && tag[i] <= '9';
        if (!upper && !digit) return false;
    }
    return true;
}

namespace {
__attribute__((noinline)) void Invoke(void (*fn)(void*), void* ctx) { fn(ctx); }
}  // namespace

bool Guarded(void (*fn)(void*), void* ctx, DWORD* code) {
#ifdef _WIN32
    __try {
        Invoke(fn, ctx);
        return true;
    } __except (*code = GetExceptionCode(), EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
#else
    (void)code;
    Invoke(fn, ctx);
    return true;
#endif
}

}  // namespace core
