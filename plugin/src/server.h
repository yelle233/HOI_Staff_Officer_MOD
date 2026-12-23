#pragma once

#include <windows.h>

namespace server {

bool Start();
void NoteFrame(DWORD thread, HWND hwnd);
void SetPresentHooked(bool hooked);
void RunQueued();

}  // namespace server
