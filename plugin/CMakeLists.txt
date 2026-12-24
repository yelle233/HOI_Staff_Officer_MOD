cmake_minimum_required(VERSION 3.20)
project(hoi4_ai_advisor LANGUAGES C CXX RC)

if(NOT CMAKE_SYSTEM_NAME STREQUAL "Windows")
    message(FATAL_ERROR "The plugin is built for Windows only; use toolchain-llvm-mingw.cmake")
endif()

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(minhook STATIC
    third_party/minhook/src/buffer.c
    third_party/minhook/src/hook.c
    third_party/minhook/src/trampoline.c
    third_party/minhook/src/hde/hde32.c
    third_party/minhook/src/hde/hde64.c
)
target_include_directories(minhook PUBLIC third_party/minhook/include)

add_library(advisor_core STATIC src/core.cpp)
target_include_directories(advisor_core PUBLIC src)
target_compile_options(advisor_core PRIVATE -fms-extensions)

add_library(ai_advisor_version SHARED
    src/main.cpp
    src/proxy.cpp
    src/server.cpp
    src/text.cpp
    src/data.cpp
    version.rc
    xinput1_3.def
)
set_target_properties(ai_advisor_version PROPERTIES OUTPUT_NAME "xinput1_3" PREFIX "")
target_link_libraries(ai_advisor_version PRIVATE advisor_core minhook d3d11 dxgi user32 kernel32 advapi32 imm32)
target_link_options(ai_advisor_version PRIVATE -static)

add_executable(host ${CMAKE_CURRENT_SOURCE_DIR}/../tests/native/host.cpp)
target_link_libraries(host PRIVATE advisor_core xinput1_3 d3d11 dxgi user32 kernel32)
target_link_options(host PRIVATE -static)
set_target_properties(host PROPERTIES OUTPUT_NAME "host")

# LLVM windres does not use the pragma in an UTF-8 dialog script as its input encoding.
set(CMAKE_RC_FLAGS "${CMAKE_RC_FLAGS} --codepage=65001")
add_executable(staff_officer WIN32 launcher.cpp launcher.rc)
target_link_options(staff_officer PRIVATE -static -municode)
target_link_libraries(staff_officer PRIVATE user32)
