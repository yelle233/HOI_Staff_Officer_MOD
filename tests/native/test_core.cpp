#include <cstdio>
#include <cstring>
#include <memory>

#include "core.h"

namespace {

int failures = 0;

#define CHECK(cond)                                                    \
    do {                                                               \
        if (!(cond)) {                                                 \
            std::printf("FAIL line %d: %s\n", __LINE__, #cond);        \
            failures++;                                                \
        }                                                              \
    } while (0)

void Invoke(void* p) { *static_cast<int*>(p) = 42; }

}  // namespace

int main() {
    CHECK(core::SupportedGame("Operation Postern v1.20.2.1.0f3f"));
    CHECK(!core::SupportedGame("Operation Postern v1.20.2.1.0f3e"));
    CHECK(!core::SupportedGame("Operation Postern v1.20.2.1.0f3f0"));
    CHECK(!core::SupportedGame("Operation Postern v1.20.2.0.0f3f"));
    CHECK(!core::SupportedGame("Operation Postern v1.20.2.2.0f3f"));
    CHECK(!core::SupportedGame(""));
    CHECK(!core::SupportedGame(nullptr));

    {
        uint8_t img[] = {0x90, 0x48, 0x8B, 0x05, 0x11, 0xC3, 0x90};
        int n = -1;
        uint8_t* hit = core::FindIn(img, img + sizeof img, "48 8B 05 ?? C3", &n);
        CHECK(hit == img + 1);
        CHECK(n == 1);
    }
    {
        uint8_t img[] = {0x48, 0x8B, 0x05, 0x11, 0x22};
        int n = -1;
        CHECK(core::FindIn(img, img + sizeof img, "48 ? 05 ?? 22", &n) == img);
        CHECK(n == 1);
    }
    {
        uint8_t img[] = {0xAA, 0xAA, 0xAA, 0xAA};
        int n = 0;
        CHECK(core::FindIn(img, img + sizeof img, "AA AA", &n) == img);
        CHECK(n == 3);
    }
    {
        uint8_t img[] = {0x00, 0x01, 0x02};
        int n = -1;
        CHECK(core::FindIn(img, img + sizeof img, "CC CC", &n) == nullptr);
        CHECK(n == 0);
    }
    {
        uint8_t img[] = {0xAA, 0xBB, 0x00};
        int n = 0;
        CHECK(core::FindIn(img, img + 1, "AA BB", &n) == nullptr);
        CHECK(n == 0);
        CHECK(core::FindIn(img, img + 2, "AA BB", &n) == img);
        CHECK(n == 1);
    }
    {
        uint8_t img[] = {0xAA, 0xBB};
        CHECK(core::FindIn(img, img + 2, "AA BB", nullptr) == img);
    }
    {
        uint8_t code[16] = {0xE8, 0x10, 0x00, 0x00, 0x00};
        CHECK(core::Rel32(code, 1, 5) == code + 5 + 0x10);
        uint8_t fwd[8] = {0x8B, 0x05, 0x08, 0x00, 0x00, 0x00};
        CHECK(core::Rel32(fwd + 2, 0, 4) == fwd + 2 + 4 + 8);
    }
    CHECK(core::PatternCount() == 14);
    CHECK(std::strcmp(core::PatternName(0), "loc_loader") == 0);
    CHECK(std::strcmp(core::PatternName(10), "box_dtor_old") == 0);
    CHECK(std::strcmp(core::PatternName(13), "itb_del_dtor") == 0);
    CHECK(core::Find("no_such_pattern") == nullptr);
    CHECK(core::FoundRva("no_such_pattern") == -1);
    {
        int value = 0;
        DWORD code = 7;
        CHECK(core::Guarded(Invoke, &value, &code));
        CHECK(value == 42);
        CHECK(code == 7);
    }

    {
        uint8_t buf[64] = {};
        const uint8_t fwdCall[5] = {0xE8, 0x10, 0x00, 0x00, 0x00};
        const uint8_t backCall[5] = {0xE8, 0xF0, 0xFF, 0xFF, 0xFF};
        const uint8_t nopCall[5] = {0x90, 0x10, 0x00, 0x00, 0x00};
        const uint8_t jmpCall[5] = {0xE9, 0x10, 0x00, 0x00, 0x00};
        std::memcpy(buf + 16, fwdCall, 5);
        std::memcpy(buf + 40, backCall, 5);
        std::memcpy(buf + 8, nopCall, 5);
        std::memcpy(buf + 0, jmpCall, 5);
        uint8_t* fwd = buf + 16;
        uint8_t* back = buf + 40;
        CHECK(core::CallTarget(fwd) == buf + 37);
        CHECK(core::CallTarget(back) == buf + 29);
        CHECK(core::CallTarget(buf + 8) == nullptr);
        CHECK(core::CallTarget(buf + 0) == nullptr);
        CHECK(core::CallTarget(nullptr) == nullptr);
    }
    CHECK(core::ValidNationTag("GER"));
    CHECK(core::ValidNationTag("A2B"));
    CHECK(!core::ValidNationTag("GE"));
    CHECK(!core::ValidNationTag("GERM"));
    CHECK(!core::ValidNationTag("ger"));
    CHECK(!core::ValidNationTag("G-R"));
    CHECK(!core::ValidNationTag("1AB"));
    CHECK(!core::ValidNationTag(""));
    CHECK(!core::ValidNationTag(nullptr));

    {
        core::PendingJobs<std::shared_ptr<int>> queue;
        auto first = std::make_shared<int>(1);
        auto cancelled = std::make_shared<int>(1);
        auto last = std::make_shared<int>(1);
        CHECK(queue.Push(first));
        CHECK(queue.Push(cancelled));
        CHECK(queue.Push(last));
        queue.Cancel(std::make_shared<int>(1));
        queue.Cancel(cancelled);
        CHECK(queue.Pop() == first);
        queue.Cancel(first);
        CHECK(queue.Pop() == last);
        CHECK(queue.Pop() == nullptr);
    }
    {
        core::PendingJobs<std::shared_ptr<int>> queue;
        std::shared_ptr<int> jobs[65];
        for (auto& job : jobs) job = std::make_shared<int>();
        for (int i = 0; i < 64; ++i) CHECK(queue.Push(jobs[i]));
        CHECK(!queue.Push(jobs[64]));
        queue.Cancel(jobs[32]);
        CHECK(queue.Push(jobs[64]));
        for (int i = 0; i < 65; ++i) {
            if (i != 32) CHECK(queue.Pop() == jobs[i]);
        }
        CHECK(queue.Pop() == nullptr);
    }

    {
        core::SubmitGate gate;
        CHECK(!gate.Enter(false, false));
        CHECK(!gate.Release());
        gate.Edited();
        CHECK(!gate.Enter(true, false));
        CHECK(!gate.Enter(false, true));
        CHECK(gate.Enter(false, false));
        CHECK(gate.Held());
        CHECK(gate.Take());
        CHECK(gate.Enter(false, true));
        CHECK(!gate.Take());
        CHECK(gate.Release());
        CHECK(!gate.Release());
        CHECK(!gate.Enter(false, false));
        gate.Edited();
        gate.Cancel();
        CHECK(!gate.Enter(false, false));
        gate.Edited();
        CHECK(gate.Enter(false, false));
        gate.LostFocus();
        CHECK(!gate.Take() && !gate.Held());
    }

    {
        core::SubmitGate gate;
        gate.Enter(false, false);
        CHECK(!gate.Take());
        gate.Edited();
        gate.Enter(true, false);
        gate.Enter(false, true);
        CHECK(!gate.Take());
        gate.Enter(false, false);
        CHECK(gate.Take());
        CHECK(!gate.Take());
        gate.Enter(false, false);
        CHECK(!gate.Take());
        gate.Edited();
        gate.Enter(false, false);
        gate.Cancel();
        CHECK(!gate.Take());
        gate.Enter(false, false);
        CHECK(!gate.Take());
        gate.Edited();
        gate.Enter(false, false);
        CHECK(gate.Take());
        gate.Edited();
        CHECK(!gate.Take());
    }

    if (failures == 0) std::printf("all native core checks passed\n");
    return failures == 0 ? 0 : 1;
}
