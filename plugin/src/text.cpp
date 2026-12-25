#include "text.h"

#include <windows.h>
#include <imm.h>

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <utility>
#include <vector>

#include "MinHook.h"
#include "core.h"
#include "game.h"

namespace text {
namespace {

using AddEntriesFn = void(__fastcall*)(const char* lang, const char* const* keys, const char* const* values,
                                        int count, int mode, const char* prefix, const char* file);
using GetLangFn = const char*(__fastcall*)();
using LocalizeFn = MsvcString*(__fastcall*)(MsvcString* out, const char* key, void* args, int nargs);
using EbInsertFn = void(__fastcall*)(void* buffer, void* text);
using EbSetTextFn = void(__fastcall*)(void* buffer, const char* utf8);
using EbDtorFn = void*(__fastcall*)(void* box, unsigned flags);
using ItbSetTextFn = void(__fastcall*)(void* box, MsvcString* text);
using ItbDtorFn = void(__fastcall*)(void* box);
using ItbDelDtorFn = void*(__fastcall*)(void* box, unsigned flags);

// CEditBox keeps its text buffer as a subobject at +0x80; the buffer holds a std::u32string at +0x30
// (size at +0x40, capacity at +0x48, inline when capacity <= 3).
struct U32String {
    union {
        uint32_t buf[4];
        uint32_t* ptr;
    };
    size_t size;
    size_t cap;
};
const size_t kEbBufferOffset = 0x80;
const size_t kEbTextOffset = 0x80 + 0x30;
const size_t kVtableNameSlot = 0xa8;
const size_t kMaxBoxChars = 65536;
const char kLocPrefix[] = "AI_ADVISOR_";
const char kInputBox[] = "ai_advisor_input";
const char* const kWritableKeys[] = {"AI_ADVISOR_LOG", "AI_ADVISOR_STATUS", "AI_ADVISOR_TITLE",
                                     "AI_ADVISOR_ALERT", "AI_ADVISOR_ALERT_TIP"};
struct TextTarget {
    const char* widget;
    const char* key;
};
const TextTarget kTextTargets[] = {
    {"ai_advisor_log", "AI_ADVISOR_LOG"},
    {"ai_advisor_status", "AI_ADVISOR_STATUS"},
    {"ai_advisor_title", "AI_ADVISOR_TITLE"},
    {"ai_advisor_toggle_label", "AI_ADVISOR_TITLE"},
    {"ai_advisor_alert_text", "AI_ADVISOR_ALERT"},
};
const size_t kMaxEventTextBytes = 1024;
const size_t kMaxEventBoxes = 32;
const size_t kMaxEventOptions = 8;
const size_t kMaxSubmitQueue = 8;
const size_t kMaxSubmitBytes = 1024;
const size_t kMaxLocValueBytes = 64 * 1024;
const LONG kEnterRepeatBit = 1 << 30;

GetLangFn g_getLang;
AddEntriesFn g_addEntries;
LocalizeFn g_localize;
bool g_locReady;
bool g_localizeReady;

EbInsertFn g_ebInsert, o_ebInsert;
EbSetTextFn g_ebSetText;
EbDtorFn g_ebDtor, o_ebDtor;
void* g_editBoxVt;
bool g_boxReady;

ItbSetTextFn o_itbSetText;
ItbDtorFn o_itbDtor;
ItbDelDtorFn o_itbDelDtor;
void* g_itbVt;
bool g_itbReady;

struct TrackedBox {
    void* box = nullptr;
    std::string text;
};
struct TrackedTextBox {
    void* box = nullptr;
    const char* widget = nullptr;
    const char* key = nullptr;
};
struct TrackedEventBox {
    void* box = nullptr;
    std::string widget;
    std::string text;
    uint64_t seq = 0;
};
std::recursive_mutex g_lock;
std::vector<std::pair<std::string, TrackedBox>> g_boxes;
std::vector<TrackedTextBox> g_textBoxes;
std::vector<TrackedEventBox> g_eventBoxes;
uint64_t g_eventSeq = 0;
std::vector<std::pair<std::string, std::string>> g_submits;

core::SubmitGate g_submitGate;
HWND g_gameWindow;
HHOOK g_enterHook;
WNDPROC g_origWndProc;
bool g_imeComposing;
bool g_eatImeBackDown;
bool g_eatImeBackUp;
long g_lastQuickSeq = 0;
std::atomic<unsigned> g_hotkeyVk{0x43};   // 'C'
std::atomic<unsigned> g_hotkeyMods{1};    // 1=ALT, 2=CTRL, 4=SHIFT
const char* const kQuickQuestions[] = {
    nullptr,
    "\xe8\xaf\xb7\xe5\xaf\xb9\xe6\x88\x91\xe5\x9b\xbd\xe5\x81\x9a\xe4\xb8\x80\xe6\xac\xa1\xe5\x85\xa8\xe5\xb1\x80\xe4\xbd\x93\xe6\xa3\x80\xef\xbc\x88\xe5\xb7\xa5\xe4\xb8\x9a/\xe9\x83\xa8\xe9\x98\x9f/\xe8\xa1\xa5\xe7\xbb\x99/\xe5\xa4\x96\xe4\xba\xa4/\xe6\xb5\xb7\xe5\xb3\xa1\xef\xbc\x89",  // 请对我国做一次全局体检（工业/部队/补给/外交/海峡）
    "\xe8\xbf\x99\xe4\xb8\xaa\xe4\xba\x8b\xe4\xbb\xb6\xe6\x80\x8e\xe4\xb9\x88\xe9\x80\x89",  // 这个事件怎么选
    "\xe6\x8e\x92\xe6\x9f\xa5\xe6\x88\x91\xe7\x9a\x84\xe8\xb4\xb8\xe6\x98\x93\xe5\x92\x8c\xe8\xb5\x84\xe6\xba\x90\xe7\xbc\xba\xe5\x8f\xa3\xe5\x8f\x8a\xe6\xb5\xb7\xe5\xb3\xa1\xe5\xb0\x81\xe9\x94\x81\xe5\x8e\x9f\xe5\x9b\xa0",  // 排查我的贸易和资源缺口及海峡封锁原因
    "\xe6\x88\x91\xe7\x8e\xb0\xe5\x9c\xa8\xe4\xb8\x8b\xe4\xb8\x80\xe6\xad\xa5\xe4\xbc\x98\xe5\x85\x88\xe5\x81\x9a\xe4\xbb\x80\xe4\xb9\x88",  // 我现在下一步优先做什么
};

void AppendUtf8(std::string& out, uint32_t c) {
    if (c < 0x80) {
        out += (char)c;
    } else if (c < 0x800) {
        out += (char)(0xC0 | (c >> 6));
        out += (char)(0x80 | (c & 0x3F));
    } else if (c < 0x10000) {
        out += (char)(0xE0 | (c >> 12));
        out += (char)(0x80 | ((c >> 6) & 0x3F));
        out += (char)(0x80 | (c & 0x3F));
    } else if (c < 0x110000) {
        out += (char)(0xF0 | (c >> 18));
        out += (char)(0x80 | ((c >> 12) & 0x3F));
        out += (char)(0x80 | ((c >> 6) & 0x3F));
        out += (char)(0x80 | (c & 0x3F));
    }
}

std::string Trim(const std::string& s) {
    size_t b = s.find_first_not_of(" \t\r\n");
    if (b == std::string::npos) return std::string();
    size_t e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

struct LangCall {
    bool ok;
    char name[64];
};
void CallGetLang(void* p) {
    auto* r = static_cast<LangCall*>(p);
    const char* s = g_getLang();
    if (!s) return;
    size_t i = 0;
    for (; i + 1 < sizeof r->name && s[i]; i++) r->name[i] = s[i];
    r->name[i] = 0;
    r->ok = true;
}

struct AddCall {
    const char* const* keys;
    const char* const* values;
    int count;
    const char* file;
    bool ok;
};
void CallAddEntries(void* p) {
    auto* c = static_cast<AddCall*>(p);
    const char* lang = g_getLang();
    if (!lang) return;
    g_addEntries(lang, c->keys, c->values, c->count, 3, nullptr, c->file);
    c->ok = true;
}

struct LocCall {
    const char* key;
    bool ok;
    size_t size;
    const char* heap;
    char small[16];
};
void CallLocalize(void* p) {
    auto* r = static_cast<LocCall*>(p);
    MsvcString s = {};
    g_localize(&s, r->key, nullptr, 0);
    if (s.cap > 15) {
        r->heap = s.ptr;
    } else if (s.size <= 15) {
        memcpy(r->small, s.buf, s.size);
    } else {
        return;
    }
    r->size = s.size;
    r->ok = true;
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

struct BoxName {
    void* box;
    void* expectedVt;
    char name[128];
    bool ok;
};
void CallBoxName(void* p) {
    auto* r = static_cast<BoxName*>(p);
    if (!r->box || *(void**)r->box != r->expectedVt) return;
    auto getName = (const MsvcString*(__fastcall*)(void*))(*(void***)r->box)[kVtableNameSlot / 8];
    if (!core::InText((void*)getName)) return;
    const MsvcString* s = getName(r->box);
    if (!s || s->size == 0 || s->size >= sizeof r->name) return;
    memcpy(r->name, s->cap > 15 ? s->ptr : s->buf, s->size);
    r->name[s->size] = 0;
    r->ok = true;
}

struct TextBoxRefresh {
    void* box;
    const char* widget;
    const char* key;
    bool ok;
};
void CallTextBoxRefresh(void* p) {
    auto* r = static_cast<TextBoxRefresh*>(p);
    if (!r->box || *(void**)r->box != g_itbVt) return;
    auto getName = (const MsvcString*(__fastcall*)(void*))(*(void***)r->box)[kVtableNameSlot / 8];
    if (!core::InText((void*)getName)) return;
    const MsvcString* name = getName(r->box);
    if (!name || name->size == 0 || name->size >= 128) return;
    const char* ptr = name->cap > 15 ? name->ptr : name->buf;
    if (name->size != strlen(r->widget) || memcmp(ptr, r->widget, name->size) != 0) return;
    MsvcString localized = {};
    g_localize(&localized, r->key, nullptr, 0);
    o_itbSetText(r->box, &localized);
    r->ok = true;
}

struct BoxText {
    void* box;
    uint32_t* out;
    size_t cap;
    long long length;
};
void CallBoxText(void* p) {
    auto* r = static_cast<BoxText*>(p);
    r->length = -1;
    if (*(void**)r->box != g_editBoxVt) return;
    auto* s = (U32String*)((uint8_t*)r->box + kEbTextOffset);
    r->length = (long long)s->size;
    if (!r->out) return;
    size_t n = s->size < r->cap ? s->size : r->cap;
    const uint32_t* d = s->cap > 3 ? s->ptr : s->buf;
    memcpy(r->out, d, n * 4);
}

struct BoxSet {
    void* box;
    const char* utf8;
    bool ok;
};
void CallBoxSet(void* p) {
    auto* r = static_cast<BoxSet*>(p);
    if (*(void**)r->box != g_editBoxVt) return;
    g_ebSetText((uint8_t*)r->box + kEbBufferOffset, r->utf8);
    r->ok = true;
}

struct LocScan {
    uint8_t* getLang;
    uint8_t* addEntries;
    bool shapeOk;
};
struct EditScan {
    void* vtable;
};

bool Guard(void (*fn)(void*), void* ctx, const char* what) {
    DWORD code = 0;
    if (core::Guarded(fn, ctx, &code)) return true;
    core::Log("%s raised exception %#lx", what, (unsigned long)code);
    return false;
}

bool ReadBoxUtf8(void* box, std::string& out) {
    BoxText len{box, nullptr, 0, -1};
    if (!Guard(CallBoxText, &len, "reading a text box") || len.length < 0) return false;
    size_t n = len.length < (long long)kMaxBoxChars ? (size_t)len.length : kMaxBoxChars;
    std::vector<uint32_t> chars(n + 1);
    BoxText text{box, chars.data(), n, -1};
    if (!Guard(CallBoxText, &text, "reading a text box") || text.length < 0) return false;
    out.clear();
    size_t count = text.length < (long long)n ? (size_t)text.length : n;
    for (size_t i = 0; i < count; i++) AppendUtf8(out, chars[i]);
    return true;
}

bool SetBoxText(void* box, const char* utf8) {
    BoxSet set{box, utf8, false};
    return Guard(CallBoxSet, &set, "changing a text box") && set.ok;
}

TrackedBox* FindBox(const std::string& name) {
    for (auto& e : g_boxes)
        if (e.first == name) return &e.second;
    return nullptr;
}

void __fastcall hk_ebInsert(void* buffer, void* text) {
    o_ebInsert(buffer, text);
    void* box = (uint8_t*)buffer - kEbBufferOffset;
    BoxName bn{box, g_editBoxVt, {}, false};
    if (!Guard(CallBoxName, &bn, "reading a text box name") || !bn.ok || strcmp(bn.name, kInputBox) != 0) {
        g_submitGate.Cancel();
        return;
    }
    std::string utf8;
    if (!ReadBoxUtf8(box, utf8)) {
        g_submitGate.Cancel();
        return;
    }
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    TrackedBox* t = FindBox(bn.name);
    if (!t) {
        g_boxes.push_back({bn.name, TrackedBox()});
        t = &g_boxes.back().second;
        core::Log("editbox: tracking \"%s\"", bn.name);
    }
    t->box = box;
    t->text = std::move(utf8);
    if (t->text.empty()) g_submitGate.Cancel();
    else g_submitGate.Edited();
}

void* __fastcall hk_ebDtor(void* box, unsigned flags) {
    {
        std::lock_guard<std::recursive_mutex> lock(g_lock);
        for (auto& e : g_boxes) {
            if (e.second.box != box) continue;
            g_submitGate.Cancel();
            std::string last;
            if (ReadBoxUtf8(box, last)) e.second.text = std::move(last);
            e.second.box = nullptr;
        }
    }
    return o_ebDtor(box, flags);
}

const TextTarget* MatchTextTarget(const char* name) {
    for (const auto& t : kTextTargets)
        if (strcmp(name, t.widget) == 0) return &t;
    return nullptr;
}

void UntrackTextBox(void* box) {
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    for (size_t i = 0; i < g_textBoxes.size();) {
        if (g_textBoxes[i].box == box) {
            g_textBoxes.erase(g_textBoxes.begin() + i);
        } else {
            i++;
        }
    }
    for (size_t i = 0; i < g_eventBoxes.size();) {
        if (g_eventBoxes[i].box == box) {
            g_eventBoxes.erase(g_eventBoxes.begin() + i);
        } else {
            i++;
        }
    }
}

bool IsEventWidget(const char* name) {
    return strcmp(name, "Title") == 0 || strcmp(name, "Description") == 0 || strcmp(name, "Name") == 0;
}

struct MsvcStrCopy {
    const MsvcString* src;
    char buf[kMaxEventTextBytes];
    size_t len;
    bool ok;
};
void CallCopyMsvcString(void* p) {
    auto* r = static_cast<MsvcStrCopy*>(p);
    if (!r->src || r->src->size == 0) {
        r->len = 0;
        r->ok = true;
        return;
    }
    size_t n = r->src->size;
    if (n > kMaxEventTextBytes) n = kMaxEventTextBytes;
    const char* ptr = r->src->cap > 15 ? r->src->ptr : r->src->buf;
    if (!ptr) return;
    memcpy(r->buf, ptr, n);
    while (n > 0 && r->src->size > kMaxEventTextBytes && (static_cast<unsigned char>(r->buf[n - 1]) & 0xC0) == 0x80) n--;
    if (n > 0 && r->src->size > kMaxEventTextBytes && (static_cast<unsigned char>(r->buf[n - 1]) & 0xC0) == 0xC0) n--;
    r->len = n;
    r->ok = true;
}

void AppendJsonEscaped(std::string& out, const std::string& s) {
    out.push_back('"');
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') {
            out.push_back('\\');
            out.push_back(static_cast<char>(c));
        } else if (c < 0x20) {
            char buf[8];
            snprintf(buf, sizeof buf, "\\u%04x", c);
            out += buf;
        } else {
            out.push_back(static_cast<char>(c));
        }
    }
    out.push_back('"');
}

void RecordEventBox(void* box, const char* widget, const MsvcString* text) {
    if (!text) return;
    MsvcStrCopy copy{text, {}, 0, false};
    if (!Guard(CallCopyMsvcString, &copy, "reading an event text box") || !copy.ok) return;
    std::string val(copy.buf, copy.len);
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    if (val.empty()) {
        for (size_t i = 0; i < g_eventBoxes.size();) {
            if (g_eventBoxes[i].box == box) g_eventBoxes.erase(g_eventBoxes.begin() + i);
            else i++;
        }
        return;
    }
    uint64_t seq = ++g_eventSeq;
    for (auto& e : g_eventBoxes) {
        if (e.box == box) {
            e.widget = widget;
            e.text = std::move(val);
            e.seq = seq;
            return;
        }
    }
    if (g_eventBoxes.size() >= kMaxEventBoxes) g_eventBoxes.erase(g_eventBoxes.begin());
    g_eventBoxes.push_back({box, widget, std::move(val), seq});
}

void HandleQuickBridge(const MsvcString* text) {
    if (!text) return;
    MsvcStrCopy copy{text, {}, 0, false};
    if (!Guard(CallCopyMsvcString, &copy, "reading quick button bridge") || !copy.ok || copy.len == 0) return;
    std::string val(copy.buf, copy.len);
    size_t sep = val.find('_');
    if (sep == std::string::npos) return;
    long id = std::strtol(val.substr(0, sep).c_str(), nullptr, 10);
    long seq = std::strtol(val.substr(sep + 1).c_str(), nullptr, 10);
    if (seq <= 0 || id < 1 || id > 4) return;
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    if (seq == g_lastQuickSeq) return;
    g_lastQuickSeq = seq;
    if (g_submits.size() >= kMaxSubmitQueue) g_submits.erase(g_submits.begin());
    g_submits.emplace_back(kInputBox, kQuickQuestions[id]);
}

void __fastcall hk_itbSetText(void* box, MsvcString* text) {
    o_itbSetText(box, text);
    if (!box || !g_itbVt) return;
    BoxName bn{box, g_itbVt, {}, false};
    if (!Guard(CallBoxName, &bn, "reading an instant text box name") || !bn.ok) return;
    if (strcmp(bn.name, "ai_advisor_cmd_bridge") == 0) {
        HandleQuickBridge(text);
        return;
    }
    if (IsEventWidget(bn.name)) {
        RecordEventBox(box, bn.name, text);
        return;
    }
    const TextTarget* target = MatchTextTarget(bn.name);
    if (!target) return;
    {
        std::lock_guard<std::recursive_mutex> lock(g_lock);
        for (auto& e : g_textBoxes) {
            if (e.box == box) {
                e.widget = target->widget;
                e.key = target->key;
                return;
            }
        }
        g_textBoxes.push_back({box, target->widget, target->key});
        core::Log("textbox: tracking \"%s\" -> %s", target->widget, target->key);
    }
}

void __fastcall hk_itbDtor(void* box) {
    UntrackTextBox(box);
    o_itbDtor(box);
}

void* __fastcall hk_itbDelDtor(void* box, unsigned flags) {
    UntrackTextBox(box);
    return o_itbDelDtor(box, flags);
}

void RefreshTextBoxes(const std::string& key) {
    if (!g_itbReady || !g_localizeReady) return;
    std::vector<TrackedTextBox> targets;
    {
        std::lock_guard<std::recursive_mutex> lock(g_lock);
        for (const auto& e : g_textBoxes)
            if (e.box && key == e.key) targets.push_back(e);
    }
    for (const auto& t : targets) {
        TextBoxRefresh req{t.box, t.widget, t.key, false};
        if (!Guard(CallTextBoxRefresh, &req, "refreshing an instant text box") || !req.ok) {
            UntrackTextBox(t.box);
        }
    }
}

bool IsImeComposing(HWND hwnd) {
    if (!hwnd) return false;
    bool composing = false;
    if (HIMC context = ImmGetContext(hwnd)) {
        // Query length only; never read composition contents.
        composing = ImmGetCompositionStringW(context, GCS_COMPSTR, nullptr, 0) > 0;
        ImmReleaseContext(hwnd, context);
    }
    return composing;
}

LRESULT CALLBACK GameWndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_IME_STARTCOMPOSITION) {
        g_imeComposing = true;
    } else if (msg == WM_IME_COMPOSITION) {
        if (lp & GCS_COMPSTR) {
            g_imeComposing = IsImeComposing(hwnd);
        }
    } else if (msg == WM_IME_ENDCOMPOSITION || msg == WM_KILLFOCUS) {
        g_imeComposing = false;
        if (msg == WM_KILLFOCUS) g_submitGate.LostFocus();
    } else if (msg == WM_KEYDOWN) {
        if (wp == VK_PROCESSKEY) {
            bool eat = g_eatImeBackDown || g_imeComposing || IsImeComposing(hwnd);
            g_eatImeBackDown = false;
            unsigned scan = (static_cast<unsigned>(lp) >> 16) & 0xFFu;
            if (scan == 0x0Eu) {
                g_eatImeBackUp = true;
                return 0;
            }
            if (eat) return 0;
        } else if (wp == VK_BACK) {
            bool eat = g_eatImeBackDown || g_imeComposing || IsImeComposing(hwnd);
            g_eatImeBackDown = false;
            if (eat) {
                g_eatImeBackUp = true;
                return 0;
            }
            g_eatImeBackUp = false;
        } else {
            g_eatImeBackDown = false;
        }
    } else if (msg == WM_KEYUP) {
        if ((wp == VK_BACK || wp == VK_PROCESSKEY) && g_eatImeBackUp) {
            g_eatImeBackUp = false;
            return 0;
        }
    } else if (msg == WM_CHAR) {
        if (wp == 0x08 && (g_imeComposing || g_eatImeBackUp)) {
            return 0;
        }
    }
    return CallWindowProcW(g_origWndProc, hwnd, msg, wp, lp);
}

LRESULT CALLBACK GetMsgProc(int code, WPARAM wp, LPARAM lp) {
    if (code >= 0 && wp == PM_REMOVE) {
        MSG* m = reinterpret_cast<MSG*>(lp);
        bool consume = false;
        if (m->message == WM_KILLFOCUS && m->hwnd == g_gameWindow) {
            g_submitGate.LostFocus();
        } else if (m->message == WM_KILLFOCUS || m->message == WM_LBUTTONDOWN ||
            m->message == WM_RBUTTONDOWN || m->message == WM_SYSKEYDOWN ||
            (m->message == WM_KEYDOWN && (m->wParam == VK_ESCAPE || m->wParam == VK_TAB))) {
            g_submitGate.Cancel();
        } else if (m->message == WM_KEYUP && m->hwnd == g_gameWindow && m->wParam == VK_RETURN) {
            consume = g_submitGate.Release();
        } else if (m->message == WM_CHAR && m->hwnd == g_gameWindow && m->wParam == '\r') {
            consume = g_submitGate.Held();
        } else if ((m->message == WM_KEYDOWN || m->message == WM_SYSKEYDOWN) && m->hwnd == g_gameWindow &&
                   GetFocus() == g_gameWindow) {
            bool composing = g_imeComposing || IsImeComposing(g_gameWindow);
            unsigned hkVk = g_hotkeyVk.load(std::memory_order_relaxed);
            unsigned hkMods = g_hotkeyMods.load(std::memory_order_relaxed);
            bool isCustom = !(hkVk == 0x43u && hkMods == 1u);
            if (isCustom && !composing && (m->lParam & kEnterRepeatBit) == 0 && m->wParam == hkVk) {
                bool altDown = (GetKeyState(VK_MENU) & 0x8000) != 0 || (m->message == WM_SYSKEYDOWN);
                bool ctrlDown = (GetKeyState(VK_CONTROL) & 0x8000) != 0;
                bool shiftDown = (GetKeyState(VK_SHIFT) & 0x8000) != 0;
                bool match = (((hkMods & 1u) != 0) == altDown) &&
                             (((hkMods & 2u) != 0) == ctrlDown) &&
                             (((hkMods & 4u) != 0) == shiftDown);
                if (match) {
                    PostMessageW(g_gameWindow, WM_SYSKEYDOWN, 'C', (1L << 29));
                    PostMessageW(g_gameWindow, WM_SYSKEYUP, 'C', (1L << 29) | (1L << 30) | (1L << 31));
                    consume = true;
                }
            } else if (m->message == WM_KEYDOWN && (m->wParam == VK_BACK || m->wParam == VK_PROCESSKEY)) {
                unsigned scan = (static_cast<unsigned>(m->lParam) >> 16) & 0xFFu;
                if (m->wParam == VK_BACK) {
                    g_eatImeBackDown = composing;
                } else if (scan == 0x0Eu) {
                    g_eatImeBackDown = true;
                }
            } else if (m->message == WM_KEYDOWN && m->wParam == VK_RETURN) {
                consume = g_submitGate.Enter(composing, (m->lParam & kEnterRepeatBit) != 0);
            }
        }
        if (consume) {
            m->message = WM_NULL;
            m->wParam = 0;
            m->lParam = 0;
        }
    }
    return CallNextHookEx(g_enterHook, code, wp, lp);
}

}  // namespace

bool Init() {
    uint8_t* loader = core::Find("loc_loader");
    if (loader) {
        LocScan scan{};
        DWORD code = 0;
        auto job = [&] {
            scan.getLang = core::Rel32(loader, 1, 5);
            scan.addEntries = core::Rel32(loader + 48, 1, 5);
            scan.shapeOk = scan.getLang[0] == 0x48 && scan.getLang[1] == 0x8B && scan.getLang[2] == 0x05;
        };
        if (!core::Guarded(job, &code)) {
            core::Log("localisation: reading loc_loader raised exception %#lx", (unsigned long)code);
        } else if (!scan.shapeOk) {
            core::Log("localisation: unexpected GetLang code; LocSet disabled");
        } else {
            g_getLang = (GetLangFn)scan.getLang;
            g_addEntries = (AddEntriesFn)scan.addEntries;
            g_locReady = true;
            core::Log("localisation: addEntries=hoi4+%#llx getLang=hoi4+%#llx",
                      (unsigned long long)(scan.addEntries - core::Base()),
                      (unsigned long long)(scan.getLang - core::Base()));
        }
    }

    if (uint8_t* p = core::Find("localize")) {
        g_localize = (LocalizeFn)p;
        g_localizeReady = true;
    }

    uint8_t* ins = core::Find("box_insert");
    uint8_t* set = core::Find("box_set");
    uint8_t* dtor = core::Find("box_dtor");
    size_t vtOff = 0x12;
    if (!dtor) {
        dtor = core::Find("box_dtor_old");
        vtOff = 0x19;
    }
    if (ins && set && dtor) {
        EditScan es{};
        DWORD code = 0;
        auto job = [&] { es.vtable = core::Rel32(dtor + vtOff, 3, 7); };
        if (core::Guarded(job, &code)) {
            g_editBoxVt = es.vtable;
            g_ebInsert = (EbInsertFn)ins;
            g_ebSetText = (EbSetTextFn)set;
            g_ebDtor = (EbDtorFn)dtor;
            g_boxReady = MH_CreateHook((void*)ins, reinterpret_cast<void*>(&hk_ebInsert), (void**)&o_ebInsert) == MH_OK &&
                         MH_CreateHook((void*)dtor, reinterpret_cast<void*>(&hk_ebDtor), (void**)&o_ebDtor) == MH_OK &&
                         MH_EnableHook((void*)ins) == MH_OK && MH_EnableHook((void*)dtor) == MH_OK;
            core::Log(g_boxReady ? "editbox hooks on" : "editbox hooks FAILED");
        } else {
            core::Log("editbox: reading the vtable raised exception %#lx", (unsigned long)code);
        }
    } else {
        core::Log("editbox: patterns missing; text boxes disabled");
    }

    uint8_t* itbSet = core::Find("itb_set_text");
    uint8_t* itbDtor = core::Find("itb_dtor");
    uint8_t* itbDelDtor = core::Find("itb_del_dtor");
    if (itbSet && itbDtor && itbDelDtor) {
        EditScan is{};
        DWORD code = 0;
        auto job = [&] { is.vtable = core::Rel32(itbDtor + 9, 3, 7); };
        if (core::Guarded(job, &code) && is.vtable) {
            g_itbVt = is.vtable;
            g_itbReady =
                MH_CreateHook((void*)itbSet, reinterpret_cast<void*>(&hk_itbSetText), (void**)&o_itbSetText) == MH_OK &&
                MH_CreateHook((void*)itbDtor, reinterpret_cast<void*>(&hk_itbDtor), (void**)&o_itbDtor) == MH_OK &&
                MH_CreateHook((void*)itbDelDtor, reinterpret_cast<void*>(&hk_itbDelDtor), (void**)&o_itbDelDtor) == MH_OK &&
                MH_EnableHook((void*)itbSet) == MH_OK && MH_EnableHook((void*)itbDtor) == MH_OK &&
                MH_EnableHook((void*)itbDelDtor) == MH_OK;
            core::Log(g_itbReady ? "textbox live refresh hooks on" : "textbox live refresh hooks FAILED");
        } else {
            core::Log("textbox: reading the vtable raised exception %#lx", (unsigned long)code);
        }
    } else {
        core::Log("textbox: patterns missing; paused live refresh disabled");
    }
    return g_locReady && g_boxReady;
}

bool Ready() { return g_locReady && g_localizeReady; }
bool BoxReady() { return g_boxReady; }

bool Language(std::string* out) {
    if (!g_locReady) return false;
    LangCall r{};
    if (!Guard(CallGetLang, &r, "reading the language") || !r.ok) return false;
    *out = r.name;
    return true;
}

bool LocSet(const std::string& key, const std::string& value, std::string* err) {
    if (!g_locReady) {
        *err = "localisation support not active";
        return false;
    }
    bool writable = false;
    for (const char* k : kWritableKeys)
        if (key == k) writable = true;
    if (!writable) {
        *err = "key not writable";
        return false;
    }
    if (value.size() > kMaxLocValueBytes) {
        *err = "value too long";
        return false;
    }
    const char* keys[1] = {key.c_str()};
    const char* values[1] = {value.c_str()};
    AddCall call{keys, values, 1, "ai_advisor/loc_set", false};
    if (!Guard(CallAddEntries, &call, "localisation")) {
        *err = "exception inside the game's localisation code";
        return false;
    }
    if (!call.ok) {
        *err = "no current language (localisation not loaded yet?)";
        return false;
    }
    core::Log("loc.set %s (%zu bytes)", key.c_str(), value.size());
    RefreshTextBoxes(key);
    return true;
}

bool LocHex(const std::string& key, std::string* hex, std::string* err) {
    if (!g_localizeReady) {
        *err = "localisation lookup not active";
        return false;
    }
    if (key.compare(0, sizeof kLocPrefix - 1, kLocPrefix) != 0) {
        *err = "key must start with AI_ADVISOR_";
        return false;
    }
    LocCall r{};
    r.key = key.c_str();
    if (!Guard(CallLocalize, &r, "localisation lookup") || !r.ok) {
        *err = "localisation lookup failed";
        return false;
    }
    if (r.size > (1u << 20)) {
        *err = "localised text too long";
        return false;
    }
    std::vector<char> bytes(r.size);
    if (r.heap) {
        Copy c{bytes.data(), r.heap, r.size};
        if (!Guard(CallCopy, &c, "copying a localised text")) {
            *err = "copying the localised text failed";
            return false;
        }
    } else if (r.size) {
        memcpy(bytes.data(), r.small, r.size);
    }
    static const char digits[] = "0123456789abcdef";
    hex->clear();
    for (char b : bytes) {
        hex->push_back(digits[(unsigned char)b >> 4]);
        hex->push_back(digits[(unsigned char)b & 15]);
    }
    return true;
}

bool BoxGet(const std::string& name, std::string* utf8) {
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    TrackedBox* t = FindBox(name);
    if (!t) return false;
    if (t->box) {
        std::string live;
        if (ReadBoxUtf8(t->box, live)) t->text = std::move(live);
        else t->box = nullptr;
    }
    *utf8 = t->text;
    return true;
}

bool BoxClear(const std::string& name) {
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    g_submitGate.Cancel();
    TrackedBox* t = FindBox(name);
    if (!t) return false;
    if (t->box && !SetBoxText(t->box, "")) t->box = nullptr;
    if ((t = FindBox(name)) != nullptr) t->text.clear();
    return true;
}

bool HookInput(HWND hwnd, HINSTANCE self) {
    DWORD tid = GetWindowThreadProcessId(hwnd, nullptr);
    if (!tid) return false;
    g_gameWindow = hwnd;
    if (!g_origWndProc) {
        g_origWndProc = (WNDPROC)SetWindowLongPtrW(hwnd, GWLP_WNDPROC, (LONG_PTR)&GameWndProc);
        if (g_origWndProc) core::Log("ime backspace filter on");
    }
    g_enterHook = SetWindowsHookExW(WH_GETMESSAGE, GetMsgProc, self, tid);
    if (!g_enterHook) core::Log("SetWindowsHookEx failed: %lu", (unsigned long)GetLastError());
    return g_enterHook != nullptr;
}

void OnFrame() {
    if (!g_submitGate.Take()) return;
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    for (size_t i = 0; i < g_boxes.size(); i++) {
        void* box = g_boxes[i].second.box;
        if (!box) continue;
        std::string live;
        if (!ReadBoxUtf8(box, live)) {
            g_boxes[i].second.box = nullptr;
            continue;
        }
        std::string text = Trim(live);
        if (text.empty()) continue;
        if (text.size() > kMaxSubmitBytes) {
            size_t cut = kMaxSubmitBytes;
            while (cut > 0 && (static_cast<unsigned char>(text[cut]) & 0xC0) == 0x80) cut--;
            text.resize(cut);
        }
        if (g_submits.size() >= kMaxSubmitQueue) g_submits.erase(g_submits.begin());
        g_submits.emplace_back(g_boxes[i].first, text);
        SetBoxText(box, "");
        g_boxes[i].second.text.clear();
    }
}

bool TakeSubmit(const std::string& name, std::string* utf8) {
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    for (size_t i = 0; i < g_submits.size(); i++) {
        if (g_submits[i].first != name) continue;
        *utf8 = std::move(g_submits[i].second);
        g_submits.erase(g_submits.begin() + i);
        return true;
    }
    return false;
}

bool ActiveEvent(std::string* outJson) {
    std::lock_guard<std::recursive_mutex> lock(g_lock);
    const TrackedEventBox* desc = nullptr;
    const TrackedEventBox* title = nullptr;
    std::vector<const TrackedEventBox*> options;
    for (const auto& e : g_eventBoxes) {
        if (e.text.empty()) continue;
        if (e.widget == "Description") {
            if (!desc || e.seq > desc->seq) desc = &e;
        } else if (e.widget == "Title") {
            if (!title || e.seq > title->seq) title = &e;
        } else if (e.widget == "Name") {
            options.push_back(&e);
        }
    }
    if (!desc) {
        outJson->clear();
        return false;
    }
    // Keep only options updated near the active Description so stale widgets from other windows are excluded.
    for (size_t i = 1; i < options.size(); i++) {
        const TrackedEventBox* key = options[i];
        size_t j = i;
        while (j > 0 && options[j - 1]->seq > key->seq) {
            options[j] = options[j - 1];
            j--;
        }
        options[j] = key;
    }
    if (options.size() > kMaxEventOptions) {
        options.erase(options.begin(), options.end() - kMaxEventOptions);
    }
    std::string j = "{\"title\":";
    AppendJsonEscaped(j, title ? title->text : std::string());
    j += ",\"description\":";
    AppendJsonEscaped(j, desc->text);
    j += ",\"options\":[";
    for (size_t i = 0; i < options.size(); i++) {
        if (i) j.push_back(',');
        AppendJsonEscaped(j, options[i]->text);
    }
    j += "]}";
    *outJson = std::move(j);
    return true;
}

bool SetHotkey(unsigned vk, unsigned mods) {
    bool validVk = (vk >= 0x30u && vk <= 0x5Au) || (vk >= 0x70u && vk <= 0x7Bu);
    if (!validVk || mods > 7u) return false;
    g_hotkeyVk.store(vk, std::memory_order_relaxed);
    g_hotkeyMods.store(mods, std::memory_order_relaxed);
    core::Log("hotkey set: vk=%#x mods=%u", vk, mods);
    return true;
}

}  // namespace text
