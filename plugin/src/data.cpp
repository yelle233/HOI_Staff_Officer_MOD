#include "data.h"

#include <windows.h>

#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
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
const long long kMaxStatesBytes = 32LL << 20;
const long long kMaxSectionBytes = 16LL << 20;
const long long kMaxProvinceBytes = 256LL << 10;
const long long kMaxMetaPartBytes = 4LL << 20;
const int kVtableWriteSlot = 2;
const int kVtableSaveBaseSlot = 1;

// Verified CGameState offsets for HOI4 Operation Postern v1.20.2.1.0f3f.
const size_t kGlobalFlagsPtrOffset = 0x258;
const size_t kCombatOffset = 0x260;
const size_t kProvincesDataOffset = 0x2b0;
const size_t kProvincesSizeOffset = 0x2bc;
const size_t kStatesDataOffset = 0x2c8;
const size_t kStatesSizeOffset = 0x2d4;
const size_t kStateIdOffset = 0x58;
const size_t kRegionsDataOffset = 0x2e0;
const size_t kRegionsSizeOffset = 0x2ec;
const size_t kCountriesDataOffset = 0x310;
const size_t kCountriesSizeOffset = 0x31c;
const size_t kCountryTagIdOffset = 0x8;
const size_t kSupplyPtrOffset = 0x3d8;
const size_t kRaidsPtrOffset = 0x3f0;
const size_t kFactionSystemPtrOffset = 0x3f8;
const size_t kFactionArrayDataOffset = 0x20;
const size_t kFactionArraySizeOffset = 0x2c;
const size_t kDoctrinePtrOffset = 0x400;
const size_t kGameRulesPtrOffset = 0x440;
const size_t kPowerBalancePtrOffset = 0x450;
const size_t kDateOffset = 0x470;
const size_t kStartDateOffset = 0x4b0;
const size_t kSpeedOffset = 0x4bc;
const size_t kPeaceOffset = 0x4e0;
const size_t kDifficultyOffset = 0x630;
const size_t kWeatherPtrOffset = 0x688;
const size_t kStrategicAirPtrOffset = 0x690;
const size_t kThreatPtrOffset = 0x6b0;
const size_t kTemplatesDataOffset = 0x6f0;
const size_t kTemplatesSizeOffset = 0x6fc;
const size_t kEquipmentsDataOffset = 0x708;
const size_t kEquipmentsSizeOffset = 0x714;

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
    bool allowCustomSlot1;
    bool wrapped;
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
    void* slot1 = vt[kVtableSaveBaseSlot];
    void* writeFn = nullptr;
    if (g_writableSlot1 && slot1 == g_writableSlot1) {
        writeFn = vt[kVtableWriteSlot];
        w->wrapped = false;
        if (!core::InText(writeFn)) {
            w->reason = "object looks wrong (write slot outside game code)";
            return;
        }
    } else if (w->allowCustomSlot1 && core::InText(slot1)) {
        writeFn = slot1;
        w->wrapped = true;
    } else if (!g_writableSlot1 && core::InText(vt[kVtableWriteSlot])) {
        writeFn = vt[kVtableWriteSlot];
        w->wrapped = false;
    } else {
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
    bool wrapped;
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

void WriteObject(void* obj, int depth, long long maxBytes, WriteResult* r, bool allowCustomSlot1 = false) {
    WriteCall call = {};
    call.obj = obj;
    call.depth = depth;
    call.allowCustomSlot1 = allowCustomSlot1;
    DWORD code = 0;
    r->attempted = false;
    r->ok = false;
    r->wrapped = false;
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
    r->wrapped = call.wrapped;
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

double ElapsedMs(LARGE_INTEGER t0, LARGE_INTEGER freq) {
    LARGE_INTEGER t1;
    QueryPerformanceCounter(&t1);
    return (double)(t1.QuadPart - t0.QuadPart) * 1000.0 / (double)freq.QuadPart;
}

void AppendPersistent(std::string* out, const char* key, void* obj, int depth, long long maxBytes,
                      bool allowCustomSlot1 = false) {
    if (!obj) return;
    WriteResult r;
    WriteObject(obj, depth, maxBytes, &r, allowCustomSlot1);
    if (!r.ok) return;
    if (r.wrapped) {
        *out += key;
        *out += "=";
        *out += r.text;
        *out += "\n";
    } else {
        *out += key;
        *out += "={\n";
        *out += r.text;
        *out += "\n}\n";
    }
}

void CallEnsureSlot1(void* p) {
    bool* ok = static_cast<bool*>(p);
    if (g_writableSlot1) {
        *ok = true;
        return;
    }
    uint8_t* gs = *g_gamestate;
    if (!gs) return;
    void** countries = *(void***)(gs + kCountriesDataOffset);
    int count = *(int*)(gs + kCountriesSizeOffset);
    if (!countries || count <= 1 || count > 2048) return;
    for (int i = 1; i < count; i++) {
        void* c = countries[i];
        if (!c) continue;
        void** vt = *(void***)c;
        if (core::InText(vt[kVtableSaveBaseSlot]) && core::InText(vt[kVtableWriteSlot])) {
            g_writableSlot1 = vt[kVtableSaveBaseSlot];
            *ok = true;
            return;
        }
    }
}

bool EnsureWritableSlot1() {
    if (g_writableSlot1) return true;
    bool ok = false;
    DWORD code = 0;
    return Guard(CallEnsureSlot1, &ok, &code) && ok;
}

std::vector<int> ParseIds(const std::string& spec, size_t maxCount) {
    std::vector<int> ids;
    const char* p = spec.c_str();
    while (*p && ids.size() < maxCount) {
        while (*p && (*p == ' ' || *p == ',' || *p == ';' || *p == '\t' || *p == '\r' || *p == '\n')) p++;
        if (!*p) break;
        if (!std::isdigit((unsigned char)*p)) {
            while (*p && *p != ' ' && *p != ',' && *p != ';') p++;
            continue;
        }
        char* end = nullptr;
        long val = std::strtol(p, &end, 10);
        if (end == p) break;
        if (val >= 1 && val <= 100000) ids.push_back((int)val);
        p = end;
    }
    return ids;
}

struct MetaSnapshot {
    bool ok = false;
    int speed = 0;
    int difficulty = 0;
    void* date = nullptr;
    void* startDate = nullptr;
    void* threat = nullptr;
    void* flags = nullptr;
    void* gameRules = nullptr;
    std::vector<void*> factions;
    std::vector<std::string> tags;
};

void CallReadMeta(void* p) {
    auto* m = static_cast<MetaSnapshot*>(p);
    uint8_t* gs = *g_gamestate;
    if (!gs) return;
    m->speed = *(int*)(gs + kSpeedOffset);
    m->difficulty = *(int*)(gs + kDifficultyOffset);
    m->date = gs + kDateOffset;
    m->startDate = gs + kStartDateOffset;
    m->threat = *(void**)(gs + kThreatPtrOffset);
    m->flags = *(void**)(gs + kGlobalFlagsPtrOffset);
    m->gameRules = *(void**)(gs + kGameRulesPtrOffset);

    uint8_t* fs = *(uint8_t**)(gs + kFactionSystemPtrOffset);
    if (fs) {
        void** fdata = *(void***)(fs + kFactionArrayDataOffset);
        int fcount = *(int*)(fs + kFactionArraySizeOffset);
        if (fdata && fcount > 0) {
            if (fcount > 128) fcount = 128;
            for (int i = 0; i < fcount; i++) {
                if (fdata[i]) m->factions.push_back(fdata[i]);
            }
        }
    }

    void** cdata = *(void***)(gs + kCountriesDataOffset);
    int ccount = *(int*)(gs + kCountriesSizeOffset);
    if (cdata && ccount > 1) {
        if (ccount > 1024) ccount = 1024;
        for (int i = 1; i < ccount; i++) {
            uint8_t* c = static_cast<uint8_t*>(cdata[i]);
            if (!c) continue;
            int tagId = *(int*)(c + kCountryTagIdOffset);
            if (tagId < 1) continue;
            MsvcString* s = g_tagName(&tagId);
            if (!s || s->size != 3) continue;
            const char* ptr = s->cap > 15 ? s->ptr : s->buf;
            char tag[4] = {ptr[0], ptr[1], ptr[2], 0};
            if (core::ValidNationTag(tag)) m->tags.emplace_back(tag, 3);
        }
    }
    m->ok = true;
}

struct PtrEntry {
    int id;
    void* ptr;
};

struct ProvQuery {
    const std::vector<int>* ids;
    std::vector<PtrEntry> items;
    bool ok = false;
};

void CallReadProvinces(void* p) {
    auto* q = static_cast<ProvQuery*>(p);
    uint8_t* gs = *g_gamestate;
    if (!gs) return;
    void** pdata = *(void***)(gs + kProvincesDataOffset);
    int pcount = *(int*)(gs + kProvincesSizeOffset);
    if (!pdata || pcount <= 1) return;
    for (int id : *q->ids) {
        if (id >= 1 && id < pcount && pdata[id]) {
            q->items.push_back({id, pdata[id]});
        }
    }
    q->ok = true;
}

struct StateQuery {
    const std::vector<int>* filterIds;
    std::vector<PtrEntry> items;
    bool ok = false;
};

void CallReadStates(void* p) {
    auto* q = static_cast<StateQuery*>(p);
    uint8_t* gs = *g_gamestate;
    if (!gs) return;
    void** sdata = *(void***)(gs + kStatesDataOffset);
    int scount = *(int*)(gs + kStatesSizeOffset);
    if (!sdata || scount <= 1) return;
    if (scount > 4096) scount = 4096;
    for (int i = 1; i < scount; i++) {
        uint8_t* st = static_cast<uint8_t*>(sdata[i]);
        if (!st) continue;
        int sid = *(int*)(st + kStateIdOffset);
        if (sid < 1) sid = i;
        if (!q->filterIds->empty()) {
            bool match = false;
            for (int want : *q->filterIds) {
                if (want == sid) { match = true; break; }
            }
            if (!match) continue;
        }
        q->items.push_back({sid, st});
    }
    q->ok = true;
}

struct SectionQuery {
    const std::string* name;
    bool isArray = false;
    void* obj = nullptr;
    std::vector<PtrEntry> items;
    bool ok = false;
};

void CallReadSection(void* p) {
    auto* q = static_cast<SectionQuery*>(p);
    uint8_t* gs = *g_gamestate;
    if (!gs) return;
    const std::string& n = *q->name;
    if (n == "combat") {
        q->obj = gs + kCombatOffset;
        q->ok = true;
    } else if (n == "air") {
        uint8_t* ptr = *(uint8_t**)(gs + kStrategicAirPtrOffset);
        q->obj = ptr ? ptr + 8 : nullptr;
        q->ok = true;
    } else if (n == "supply") {
        uint8_t* ptr = *(uint8_t**)(gs + kSupplyPtrOffset);
        q->obj = ptr ? ptr + 8 : nullptr;
        q->ok = true;
    } else if (n == "weather") {
        q->obj = *(void**)(gs + kWeatherPtrOffset);
        q->ok = true;
    } else if (n == "power_balance") {
        q->obj = *(void**)(gs + kPowerBalancePtrOffset);
        q->ok = true;
    } else if (n == "raids") {
        q->obj = *(void**)(gs + kRaidsPtrOffset);
        q->ok = true;
    } else if (n == "doctrine") {
        q->obj = *(void**)(gs + kDoctrinePtrOffset);
        q->ok = true;
    } else if (n == "peace") {
        q->obj = gs + kPeaceOffset;
        q->ok = true;
    } else if (n == "faction_system") {
        q->obj = *(void**)(gs + kFactionSystemPtrOffset);
        q->ok = true;
    } else if (n == "regions") {
        q->isArray = true;
        void** rdata = *(void***)(gs + kRegionsDataOffset);
        int rcount = *(int*)(gs + kRegionsSizeOffset);
        if (rdata && rcount > 1) {
            if (rcount > 512) rcount = 512;
            for (int i = 1; i < rcount; i++) {
                if (rdata[i]) q->items.push_back({i, rdata[i]});
            }
        }
        q->ok = true;
    } else if (n == "equipments") {
        q->isArray = true;
        void** edata = *(void***)(gs + kEquipmentsDataOffset);
        int ecount = *(int*)(gs + kEquipmentsSizeOffset);
        if (edata && ecount > 0) {
            if (ecount > 4096) ecount = 4096;
            for (int i = 0; i < ecount; i++) {
                if (edata[i]) q->items.push_back({i, edata[i]});
            }
        }
        q->ok = true;
    } else if (n == "templates") {
        q->isArray = true;
        void** tdata = *(void***)(gs + kTemplatesDataOffset);
        int tcount = *(int*)(gs + kTemplatesSizeOffset);
        if (tdata && tcount > 0) {
            if (tcount > 1024) tcount = 1024;
            for (int i = 0; i < tcount; i++) {
                if (tdata[i]) q->items.push_back({i, tdata[i]});
            }
        }
        q->ok = true;
    }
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

bool CountryAny(const std::string& tag, std::string* out, double* ms, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    std::string player;
    if (!Player(&player, err)) return false;
    if (!core::ValidNationTag(tag.c_str())) {
        *err = "invalid tag";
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

bool WorldMeta(std::string* out, double* ms, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    std::string player;
    if (!Player(&player, err)) return false;
    EnsureWritableSlot1();
    LARGE_INTEGER freq, t0;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&t0);

    MetaSnapshot meta;
    DWORD code = 0;
    if (!Guard(CallReadMeta, &meta, &code) || !meta.ok) {
        *err = "world state unavailable";
        return false;
    }
    std::string buf;
    buf.reserve(4096);
    AppendPersistent(&buf, "date", meta.date, 1, 256, true);
    AppendPersistent(&buf, "start_date", meta.startDate, 1, 256, true);
    buf += "speed=" + std::to_string(meta.speed) + "\n";
    buf += "difficulty=" + std::to_string(meta.difficulty) + "\n";
    AppendPersistent(&buf, "threat", meta.threat, 1, kMaxMetaPartBytes, true);
    AppendPersistent(&buf, "flags", meta.flags, 1, kMaxMetaPartBytes, true);
    AppendPersistent(&buf, "game_rules", meta.gameRules, 1, kMaxMetaPartBytes, true);
    buf += "factions={\n";
    for (void* f : meta.factions) {
        AppendPersistent(&buf, "faction", f, 1, kMaxMetaPartBytes, true);
    }
    buf += "}\n";
    buf += "country_tags={\n";
    for (const auto& t : meta.tags) {
        buf += t;
        buf += " ";
    }
    buf += "\n}\n";
    *out = std::move(buf);
    *ms = ElapsedMs(t0, freq);
    return true;
}

bool Provinces(const std::string& idsSpec, std::string* out, double* ms, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    std::string player;
    if (!Player(&player, err)) return false;
    std::vector<int> ids = ParseIds(idsSpec, 128);
    if (ids.empty()) {
        *out = "provinces={}\n";
        *ms = 0;
        return true;
    }
    EnsureWritableSlot1();
    LARGE_INTEGER freq, t0;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&t0);

    ProvQuery q;
    q.ids = &ids;
    DWORD code = 0;
    if (!Guard(CallReadProvinces, &q, &code) || !q.ok) {
        *err = "province array unavailable";
        return false;
    }
    std::string buf = "provinces={\n";
    for (const auto& item : q.items) {
        WriteResult r;
        WriteObject(item.ptr, 1, kMaxProvinceBytes, &r, false);
        if (!r.ok) continue;
        buf += std::to_string(item.id) + "={\n" + r.text + "\n}\n";
        if ((long long)buf.size() > kMaxSectionBytes) break;
    }
    buf += "}\n";
    *out = std::move(buf);
    *ms = ElapsedMs(t0, freq);
    return true;
}

bool States(const std::string& idsSpec, std::string* out, double* ms, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    std::string player;
    if (!Player(&player, err)) return false;
    std::vector<int> filter = ParseIds(idsSpec, 128);
    EnsureWritableSlot1();
    LARGE_INTEGER freq, t0;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&t0);

    StateQuery q;
    q.filterIds = &filter;
    DWORD code = 0;
    if (!Guard(CallReadStates, &q, &code) || !q.ok) {
        *err = "state array unavailable";
        return false;
    }
    std::string buf;
    buf.reserve(filter.empty() ? 1024 * 1024 : 4096);
    buf += "states={\n";
    for (const auto& item : q.items) {
        WriteResult r;
        WriteObject(item.ptr, 1, kMaxProvinceBytes, &r, false);
        if (!r.ok) continue;
        buf += std::to_string(item.id) + "={\n" + r.text + "\n}\n";
        if ((long long)buf.size() >= kMaxStatesBytes) break;
    }
    buf += "}\n";
    *out = std::move(buf);
    *ms = ElapsedMs(t0, freq);
    return true;
}

bool WorldSection(const std::string& name, std::string* out, double* ms, std::string* err) {
    if (!g_ready) {
        *err = "data module unavailable";
        return false;
    }
    std::string player;
    if (!Player(&player, err)) return false;
    EnsureWritableSlot1();
    LARGE_INTEGER freq, t0;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&t0);

    SectionQuery q;
    q.name = &name;
    DWORD code = 0;
    if (!Guard(CallReadSection, &q, &code) || !q.ok) {
        *err = "unknown or unavailable world section";
        return false;
    }
    std::string buf;
    if (!q.isArray) {
        if (!q.obj) {
            *out = name + "={}\n";
            *ms = ElapsedMs(t0, freq);
            return true;
        }
        WriteResult r;
        WriteObject(q.obj, 1, kMaxSectionBytes, &r, true);
        if (!r.ok) {
            *err = r.error;
            return false;
        }
        if (r.wrapped) {
            buf = name + "=" + r.text + "\n";
        } else {
            buf = name + "={\n" + r.text + "\n}\n";
        }
    } else {
        buf = name + "={\n";
        for (const auto& item : q.items) {
            WriteResult r;
            WriteObject(item.ptr, 1, kMaxProvinceBytes, &r, true);
            if (!r.ok) continue;
            buf += std::to_string(item.id) + "={\n" + r.text + "\n}\n";
            if ((long long)buf.size() >= kMaxSectionBytes) break;
        }
        buf += "}\n";
    }
    *out = std::move(buf);
    *ms = ElapsedMs(t0, freq);
    return true;
}

}  // namespace data
