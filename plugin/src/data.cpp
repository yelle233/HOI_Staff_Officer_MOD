#include "data.h"

#include <windows.h>

#include <cstdio>
#include <cstring>
#include <utility>
#include <vector>

#include "core.h"
#include "game.h"

namespace data {
namespace {

using TagParseFn = int*(__fastcall*)(int* outId, MsvcString* tag);
using CountryFn = void*(__fastcall*)(int* id);
using TagNameFn = MsvcString*(__fastcall*)(int* id);
using WriterCtor = void*(__fastcall*)(void* writer, void* output, char flag);
using BufCtor = void*(__fastcall*)(void* buf);
using MemFileCtor = void*(__fastcall*)(void* file, void* buf, int textMode, int writeMode, char flag);
using WriteFn = void(__fastcall*)(void* obj, void* writer);
using FreeFn = void(__fastcall*)(void* alloc, void* data);

const size_t kPlayerIdOffset = 0x520;
const size_t kPlayerIdAltOffset = 0x524;
const size_t kWriterDepthOffset = 8;
const size_t kBufferSizeOffset = 0xc;
const size_t kBufferAllocOffset = 0x10;
const int kCountryDepth = 2;
const int kWorldDepth = 0;
const long long kMaxCountryBytes = 64LL << 20;
const long long kMaxWorldBytes = 512LL << 20;
const size_t kTailBytes = 300;
const int kVtableWriteSlot = 2;
const int kVtableSaveBaseSlot = 1;
const int kVtableCount = 32;
const size_t kLocatorTypeDescriptorOffset = 0x0c;
const size_t kLocatorSelfOffset = 0x14;
const size_t kTypeDescriptorNameOffset = 0x10;

TagParseFn g_tagParse;
CountryFn g_countryById;
TagNameFn g_tagName;
WriterCtor g_writerCtor;
BufCtor g_bufCtor;
MemFileCtor g_memFileCtor;
uint8_t** g_gamestate;
void* g_writableSlot1;
bool g_ready;

struct ScanCall {
    uint8_t* tagParse;
    uint8_t* countryById;
    uint8_t* tagName;
    uint8_t* writerCtor;
    uint8_t* memFile;
    uint8_t** gamestate;
    bool ok;
};
void CallScan(void* p) {
    auto* s = static_cast<ScanCall*>(p);
    g_tagParse = (TagParseFn)core::Rel32(s->tagParse, 11, 5);
    g_countryById = (CountryFn)core::Rel32(s->countryById, 4, 5);
    g_tagName = (TagNameFn)s->tagName;
    g_writerCtor = (WriterCtor)s->writerCtor;
    g_bufCtor = (BufCtor)core::Rel32(s->memFile + 3, 1, 5);
    g_memFileCtor = (MemFileCtor)core::Rel32(s->memFile + 59, 1, 5);
    s->gamestate = (uint8_t**)core::Rel32(s->tagName + 6, 3, 8);
    s->ok = true;
}

struct PlayerCall {
    char tag[16];
    size_t size;
    bool ok;
};
void CallPlayer(void* p) {
    auto* r = static_cast<PlayerCall*>(p);
    uint8_t* gs = *g_gamestate;
    if (!gs) return;
    int id = *(int*)(gs + kPlayerIdOffset);
    if (id < 1) id = *(int*)(gs + kPlayerIdAltOffset);
    if (id < 1) return;
    MsvcString* s = g_tagName(&id);
    if (!s || s->size == 0 || s->size > 7) return;
    r->size = s->size;
    memcpy(r->tag, s->cap > 15 ? s->ptr : s->buf, s->size);
    r->tag[s->size] = 0;
    r->ok = true;
}

struct LookupCall {
    const char* tag;
    void* country;
    bool ok;
    const char* reason;
};
void CallLookup(void* p) {
    auto* l = static_cast<LookupCall*>(p);
    MsvcString s = {};
    size_t n = strlen(l->tag);
    memcpy(s.buf, l->tag, n);
    s.size = n;
    s.cap = 15;
    int id = 0;
    g_tagParse(&id, &s);
    if (id < 1) {
        l->reason = "unknown country tag";
        return;
    }
    void* country = g_countryById(&id);
    if (!country) {
        l->reason = "country does not exist";
        return;
    }
    g_writableSlot1 = (*(void***)country)[kVtableSaveBaseSlot];
    l->country = country;
    l->ok = true;
}

struct WriteCall {
    void* obj;
    int depth;
    alignas(16) uint8_t buffer[0x40];
    alignas(16) uint8_t memfile[0x100];
    alignas(16) uint8_t writer[0x40];
    int stage;
    bool attempted;
    bool ok;
    const char* reason;
    char* data;
    int size;
    void* alloc;
    double ms;
    long long partialSize;
    char tail[kTailBytes];
    size_t tailSize;
};
void CallWrite(void* p) {
    auto* w = static_cast<WriteCall*>(p);
    void** vt = *(void***)w->obj;
    void* writeFn = vt[kVtableWriteSlot];
    if (!core::InText(writeFn)) {
        w->reason = "object looks wrong (write slot outside game code)";
        return;
    }
    if (g_writableSlot1 && vt[kVtableSaveBaseSlot] != g_writableSlot1) {
        w->reason = "object has no save writer";
        return;
    }
    w->attempted = true;
    g_bufCtor(w->buffer);
    w->stage = 1;
    g_memFileCtor(w->memfile, w->buffer, 1, 1, 1);
    w->stage = 2;
    g_writerCtor(w->writer, w->memfile, 0);
    *(int*)(w->writer + kWriterDepthOffset) = w->depth;
    LARGE_INTEGER freq, t0, t1;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&t0);
    w->stage = 3;
    ((WriteFn)writeFn)(w->obj, w->writer);
    QueryPerformanceCounter(&t1);
    w->ms = (double)(t1.QuadPart - t0.QuadPart) * 1000.0 / (double)freq.QuadPart;
    w->data = *(char**)w->buffer;
    w->size = *(int*)(w->buffer + kBufferSizeOffset);
    w->alloc = *(void**)(w->buffer + kBufferAllocOffset);
    w->ok = true;
}

void CallPartial(void* p) {
    auto* w = static_cast<WriteCall*>(p);
    if (w->stage < 1) return;
    char* data = *(char**)w->buffer;
    int size = *(int*)(w->buffer + kBufferSizeOffset);
    if (!data || size <= 0) return;
    w->partialSize = size;
    size_t n = (size_t)size < kTailBytes ? (size_t)size : kTailBytes;
    memcpy(w->tail, data + size - n, n);
    w->tailSize = n;
}

struct Copy {
    char* dst;
    const char* src;
    size_t n;
};
void CallCopy(void* p) {
    auto* c = static_cast<Copy*>(p);
    memcpy(c->dst, c->src, c->n);
}

struct FreeCall {
    void* alloc;
    void* data;
};
void CallFree(void* p) {
    auto* f = static_cast<FreeCall*>(p);
    ((FreeFn)(*(void***)f->alloc)[2])(f->alloc, f->data);
}

struct SlotCall {
    void* obj;
    char className[128];
    long long slots[kVtableCount];
    uint8_t* base;
    void* slot1;
    bool hasClass;
    bool ok;
};
void CallSlots(void* p) {
    auto* s = static_cast<SlotCall*>(p);
    if (!*g_gamestate) return;
    s->obj = *g_gamestate;
    void** vt = *(void***)s->obj;
    s->slot1 = vt[kVtableSaveBaseSlot];
    for (int i = 0; i < kVtableCount; i++) s->slots[i] = (uint8_t*)vt[i] - s->base;
    uint8_t* locator = (uint8_t*)vt[-1];
    if (*(int*)locator != 1) {
        s->ok = true;
        return;
    }
    uint8_t* imageBase = locator - *(int*)(locator + kLocatorSelfOffset);
    uint8_t* typeDescriptor = imageBase + *(int*)(locator + kLocatorTypeDescriptorOffset);
    size_t n = 0;
    while (n + 1 < sizeof s->className && typeDescriptor[kTypeDescriptorNameOffset + n] != 0) {
        s->className[n] = (char)typeDescriptor[kTypeDescriptorNameOffset + n];
        n++;
    }
    s->className[n] = 0;
    s->hasClass = n > 0;
    s->ok = true;
}

struct WriteResult {
    bool attempted;
    bool ok;
    std::string text;
    double ms;
    long long partialSize;
    std::string tail;
    std::string error;
};

std::string Printable(const char* s, size_t n) {
    std::string out;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        out += (c < 0x20 || c == 0x7f) ? '?' : (char)c;
    }
    return out;
}

bool Guard(void (*fn)(void*), void* ctx, DWORD* code) { return core::Guarded(fn, ctx, code); }

bool LookupCountry(const std::string& tag, void** country, std::string* err) {
    LookupCall call{tag.c_str(), nullptr, false, nullptr};
    DWORD code = 0;
    if (!Guard(CallLookup, &call, &code)) {
        char msg[80];
        snprintf(msg, sizeof msg, "exception %#lx while looking up the country", (unsigned long)code);
        *err = msg;
        return false;
    }
    if (!call.ok) {
        *err = call.reason;
        return false;
    }
    *country = call.country;
    return true;
}

void WriteObject(void* obj, int depth, long long maxBytes, WriteResult* r) {
    WriteCall call = {};
    call.obj = obj;
    call.depth = depth;
    DWORD code = 0;
    r->attempted = false;
    r->ok = false;
    if (!Guard(CallWrite, &call, &code)) {
        r->attempted = call.attempted;
        DWORD partialCode = 0;
        Guard(CallPartial, &call, &partialCode);
        r->partialSize = call.partialSize;
        r->tail = Printable(call.tail, call.tailSize);
        char msg[160];
        snprintf(msg, sizeof msg, "exception %#lx while the game wrote the object; wrote %lld bytes",
                 (unsigned long)code, call.partialSize);
        r->error = msg;
        core::Log("%s; tail: %s", msg, r->tail.c_str());
        return;
    }
    r->attempted = call.attempted;
    if (!call.ok) {
        r->error = call.reason;
        return;
    }
    r->ms = call.ms;
    if (call.size < 0 || call.size > maxBytes) {
        r->error = "game returned a bad size";
        return;
    }
    std::vector<char> text((size_t)call.size);
    if (call.size > 0) {
        Copy copy{text.data(), call.data, (size_t)call.size};
        if (!Guard(CallCopy, &copy, &code)) {
            r->error = "exception while copying the save text";
            return;
        }
    }
    if (call.data && call.alloc) {
        FreeCall release{call.alloc, call.data};
        Guard(CallFree, &release, &code);
    }
    r->text.assign(text.data(), text.size());
    r->ok = true;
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

}  // namespace

bool Init() {
    uint8_t* tagParse = core::Find("tag_parse");
    uint8_t* countryById = core::Find("country_by_id");
    uint8_t* tagName = core::Find("tag_name");
    uint8_t* writerCtor = core::Find("writer_ctor");
    uint8_t* memFile = core::Find("mem_file");
    if (!tagParse || !countryById || !tagName || !writerCtor || !memFile) {
        core::Log("data: patterns missing; country data disabled");
        return false;
    }
    ScanCall scan{tagParse, countryById, tagName, writerCtor, memFile, nullptr, false};
    DWORD code = 0;
    auto job = [&] { CallScan(&scan); };
    if (!core::Guarded(job, &code) || !scan.ok) {
        core::Log("data: reading the patterns raised exception %#lx", (unsigned long)code);
        return false;
    }
    g_writerCtor = (WriterCtor)writerCtor;
    g_gamestate = scan.gamestate;
    g_ready = true;
    core::Log("data: tagParse=hoi4+%#llx countryById=hoi4+%#llx tagName=hoi4+%#llx gamestate=hoi4+%#llx writerCtor=hoi4+%#llx",
              (unsigned long long)((uint8_t*)g_tagParse - core::Base()),
              (unsigned long long)((uint8_t*)g_countryById - core::Base()),
              (unsigned long long)(tagName - core::Base()), (unsigned long long)((uint8_t*)g_gamestate - core::Base()),
              (unsigned long long)(writerCtor - core::Base()));
    return true;
}

bool Ready() { return g_ready; }

bool Player(std::string* tag, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    PlayerCall call{};
    DWORD code = 0;
    if (!Guard(CallPlayer, &call, &code)) {
        char msg[80];
        snprintf(msg, sizeof msg, "exception %#lx while reading the player", (unsigned long)code);
        *err = msg;
        return false;
    }
    if (!call.ok) {
        *err = "player not known yet";
        return false;
    }
    tag->assign(call.tag, call.size);
    return true;
}

bool Country(const std::string& tag, std::string* out, double* ms, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    std::string player;
    if (!Player(&player, err)) return false;
    if (tag != player) {
        *err = "not allowed";
        return false;
    }
    void* country = nullptr;
    if (!LookupCountry(tag, &country, err)) return false;
    WriteResult r;
    WriteObject(country, kCountryDepth, kMaxCountryBytes, &r);
    if (!r.ok) {
        *err = r.error;
        if (r.attempted) *err += "; tail: " + r.tail;
        return false;
    }
    *out = std::move(r.text);
    *ms = r.ms;
    return true;
}

bool World(const std::wstring& path, std::string* json, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    SlotCall slots{};
    slots.base = core::Base();
    DWORD code = 0;
    if (!Guard(CallSlots, &slots, &code) || !slots.ok) {
        *err = "no game state";
        return false;
    }
    std::string reason;
    void* country = nullptr;
    std::string player;
    bool attempted = false;
    WriteResult r;
    if (!Player(&player, &reason)) {
        reason = "player unknown: " + reason;
    } else if (!LookupCountry(player, &country, &reason)) {
        reason = "player country unknown: " + reason;
    } else if (slots.slot1 != g_writableSlot1) {
        reason = "gamestate slot 1 differs from a country's; whole-game write not attempted";
    } else {
        WriteObject(slots.obj, kWorldDepth, kMaxWorldBytes, &r);
        attempted = r.attempted;
        if (!r.ok) reason = r.error;
    }
    bool ok = attempted && r.ok;
    std::string fileErr;
    if (ok) {
        FILE* f = nullptr;
        if (_wfopen_s(&f, path.c_str(), L"wb") != 0 || !f) {
            fileErr = "cannot open output file";
            ok = false;
        } else {
            size_t written = fwrite(r.text.data(), 1, r.text.size(), f);
            fclose(f);
            if (written != r.text.size()) {
                fileErr = "short write to output file";
                ok = false;
            }
        }
    }
    std::string error = !fileErr.empty() ? fileErr : reason;

    std::string j = "{";
    j += "\"class\": " + (slots.hasClass ? JsonString(slots.className) : std::string("null"));
    j += ", \"slots\": [";
    for (int i = 0; i < kVtableCount; i++) {
        if (i) j += ", ";
        char buf[24];
        snprintf(buf, sizeof buf, "\"0x%llx\"", (unsigned long long)slots.slots[i]);
        j += buf;
    }
    j += "]";
    j += std::string(", \"attempted\": ") + (attempted ? "true" : "false");
    j += std::string(", \"ok\": ") + (ok ? "true" : "false");
    char msBuf[32];
    snprintf(msBuf, sizeof msBuf, "%.3f", r.ms);
    j += ", \"ms\": " + std::string(msBuf);
    j += ", \"size\": " + std::to_string(ok ? r.text.size() : 0);
    j += ", \"partial_size\": " + std::to_string(r.partialSize);
    j += ", \"tail\": " + JsonString(r.tail);
    j += ", \"error\": " + (error.empty() ? std::string("null") : JsonString(error));
    *json = j + "}";
    return true;
}

}  // namespace data
