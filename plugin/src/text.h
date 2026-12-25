#pragma once

#include <windows.h>

#include <string>

namespace text {

bool Init();
bool Ready();
bool BoxReady();
bool Language(std::string* out);

bool LocSet(const std::string& key, const std::string& value, std::string* err);
bool LocHex(const std::string& key, std::string* hex, std::string* err);
bool BoxGet(const std::string& name, std::string* utf8);
bool BoxClear(const std::string& name);

bool HookInput(HWND hwnd, HINSTANCE self);
void OnFrame();
bool TakeSubmit(const std::string& name, std::string* utf8);
bool ActiveEvent(std::string* outJson);
bool SetHotkey(unsigned vk, unsigned mods);

}  // namespace text
