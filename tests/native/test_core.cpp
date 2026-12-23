#include <cstdio>
#include <cstring>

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
    CHECK(core::PatternCount() == 11);
    CHECK(std::strcmp(core::PatternName(0), "loc_loader") == 0);
    CHECK(std::strcmp(core::PatternName(10), "box_dtor_old") == 0);
    CHECK(core::Find("no_such_pattern") == nullptr);
    CHECK(core::FoundRva("no_such_pattern") == -1);
    {
        int value = 0;
        DWORD code = 7;
        CHECK(core::Guarded(Invoke, &value, &code));
        CHECK(value == 42);
        CHECK(code == 7);
    }

    if (failures == 0) std::printf("all native core checks passed\n");
    return failures == 0 ? 0 : 1;
}
