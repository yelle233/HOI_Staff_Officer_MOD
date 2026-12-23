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
const long long kMaxCountryBytes = 64LL << 20;
const int kVtableWriteSlot = 2;
const int kVtableSaveBaseSlot = 1;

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
    g_tagParse = (TagParseFn)core::CallTarget(s->tagParse + 11);
    g_countryById = (CountryFn)core::CallTarget(s->countryById + 4);
    g_bufCtor = (BufCtor)core::CallTarget(s->memFile + 3);
    g_memFileCtor = (MemFileCtor)core::CallTarget(s->memFile + 59);
    g_tagName = (TagNameFn)s->tagName;
    g_writerCtor = (WriterCtor)s->writerCtor;
    s->gamestate = (uint8_t**)core::Rel32(s->tagName + 6, 3, 8);
    s->ok = core::InText((void*)g_tagParse) && core::InText((void*)g_countryById) &&
            core::InText((void*)g_bufCtor) && core::InText((void*)g_memFileCtor);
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
    if (!s || s->size != 3) return;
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
    int size = *(int*)(w->buffer + kBufferSizeOffset);
    if (size > 0) w->partialSize = size;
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

struct WriteResult {
    bool attempted;
    bool ok;
    std::string text;
    double ms;
    long long partialSize;
    std::string error;
};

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
        Guard(CallPartial, &call, &code);
        r->partialSize = call.partialSize;
        char msg[160];
        snprintf(msg, sizeof msg, "exception %#lx while the game wrote the object; wrote %lld bytes",
                 (unsigned long)code, call.partialSize);
        r->error = msg;
        core::Log("%s", msg);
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
        core::Log("data: reading the patterns raised exception %#lx or targets lie outside the image",
                  (unsigned long)code);
        return false;
    }
    g_gamestate = scan.gamestate;
    g_ready = true;
    core::Log("data: tagParse=hoi4+%#llx countryById=hoi4+%#llx bufCtor=hoi4+%#llx memFileCtor=hoi4+%#llx",
              (unsigned long long)((uint8_t*)g_tagParse - core::Base()),
              (unsigned long long)((uint8_t*)g_countryById - core::Base()),
              (unsigned long long)((uint8_t*)g_bufCtor - core::Base()),
              (unsigned long long)((uint8_t*)g_memFileCtor - core::Base()));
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
    if (!call.ok || !core::ValidNationTag(call.tag)) {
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
    if (!core::ValidNationTag(tag.c_str()) || tag != player) {
        *err = "not allowed";
        return false;
    }
    void* country = nullptr;
    if (!LookupCountry(tag, &country, err)) return false;
    WriteResult r;
    WriteObject(country, kCountryDepth, kMaxCountryBytes, &r);
    if (!r.ok) {
        *err = r.error;
        return false;
    }
    *out = std::move(r.text);
    *ms = r.ms;
    return true;
}

}  // namespace data
