#pragma once

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <mutex>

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
bool SupportedGame(const char* version);

uint8_t* FindIn(uint8_t* from, uint8_t* to, const char* pattern, int* count);

uint8_t* Find(const char* name);
long long FoundRva(const char* name);
int FoundCount(const char* name);
size_t PatternCount();
const char* PatternName(size_t index);

uint8_t* Rel32(uint8_t* insn, int dispOffset, int insnLen);
uint8_t* CallTarget(uint8_t* call);
bool ValidNationTag(const char* tag);

bool Guarded(void (*fn)(void*), void* ctx, DWORD* code);

#ifdef _WIN32
bool SupportedProcess();
#endif

template <class F>
bool Guarded(F& f, DWORD* code) {
    return Guarded([](void* p) { (*static_cast<F*>(p))(); }, &f, code);
}

class SubmitGate {
public:
    void Edited() { state_.store(Armed); }
    void Cancel() { state_.store(Idle); }
    bool Enter(bool composing, bool repeated) {
        if (repeated) return held_;
        int expected = Armed;
        held_ = !composing && state_.compare_exchange_strong(expected, Pending);
        return held_;
    }
    bool Take() {
        int expected = Pending;
        return state_.compare_exchange_strong(expected, Idle);
    }
    bool Held() const { return held_; }
    bool Release() {
        const bool owned = held_;
        held_ = false;
        return owned;
    }
    void LostFocus() {
        Cancel();
        Release();
    }
private:
    enum { Idle, Armed, Pending };
    std::atomic<int> state_{Idle};
    bool held_ = false;
};

template <class T>
class PendingJobs {
public:
    bool Push(const T& job) {
        std::lock_guard<std::mutex> lock(lock_);
        if (jobs_.size() >= 64) return false;
        jobs_.push_back(job);
        return true;
    }

    T Pop() {
        std::lock_guard<std::mutex> lock(lock_);
        if (jobs_.empty()) return {};
        T job = jobs_.front();
        jobs_.pop_front();
        return job;
    }

    void Cancel(const T& job) {
        std::lock_guard<std::mutex> lock(lock_);
        auto it = std::find(jobs_.begin(), jobs_.end(), job);
        if (it != jobs_.end()) jobs_.erase(it);
    }

private:
    std::deque<T> jobs_;
    std::mutex lock_;
};

}  // namespace core
