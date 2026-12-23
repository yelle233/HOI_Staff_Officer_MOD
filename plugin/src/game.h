#pragma once

#include <cstddef>

// MSVC x64 std::string layout as the game's own functions use it: 16 bytes inline, heap pointer when cap > 15.
struct MsvcString {
    union {
        char buf[16];
        char* ptr;
    };
    size_t size;
    size_t cap;
};
