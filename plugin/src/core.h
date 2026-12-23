#pragma once

#include <cstddef>
#include <cstdint>

#ifdef _WIN32
#include <windows.h>
#else
using DWORD = unsigned long;
using HMODULE = void*;
#endif

namespace core {

void LogInit(HMODULE self);
void Log(const char* fmt, ...);

bool ImageInit();
uint8_t* Base();
bool InText(const void* p);
const char* GameVersion();

uint8_t* FindIn(uint8_t* from, uint8_t* to, const char* pattern, int* count);

uint8_t* Find(const char* name);
long long FoundRva(const char* name);
int FoundCount(const char* name);
size_t PatternCount();
const char* PatternName(size_t index);

uint8_t* Rel32(uint8_t* insn, int dispOffset, int insnLen);

bool Guarded(void (*fn)(void*), void* ctx, DWORD* code);

template <class F>
bool Guarded(F& f, DWORD* code) {
    return Guarded([](void* p) { (*static_cast<F*>(p))(); }, &f, code);
}

}  // namespace core
