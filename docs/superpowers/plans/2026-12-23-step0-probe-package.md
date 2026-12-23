# 第 0 步测试包 Implementation Plan

> **For agentic workers:** Steps use checkbox (`- [ ]`) syntax for tracking. Implement task-by-task, one commit per task.

**Goal:** 做一个能在 Windows 上双击运行的测试包，验证设计文档第 8 节的 T1 至 T4，并取回 T5 所需的数据。

**Architecture:** 模组提供面板和输入框；`xinput1_3.dll` 插件读输入、改文字、只读地取国家数据，通过命名管道通信；`probe.py`（随包附带的嵌入式 Python）驱动测试并生成报告。插件从 hoi4-bridge（MIT）移植所需的四个模块，不移植控制台、脚本和下命令的部分。

**Tech Stack:** C++17，llvm-mingw 20261202 (ucrt)，MinHook 1.3.4，Python 3.12.10 嵌入版（仅标准库），pytest

## Global Constraints

- 目标：Windows，Steam 版 HOI4 1.20.2.1，DirectX 11。
- 插件不发送任何游戏命令，不调用控制台，不执行游戏脚本，不修改对局状态。
- 不包含任何 Paradox 的文件或素材。
- 插件内的异常不能让游戏崩溃：所有进入游戏代码的调用都必须经过 `Guarded()`。
- 管道名：`\\.\pipe\hoi4_ai_advisor`。
- 代码默认不加注释，只在内存布局和偏移处说明依据。
- 仓库许可 AGPL-3.0；移植代码保留 hoi4-bridge、hoi4-ime-fix、MinHook 的许可声明。
- 提交身份：`git -c user.name=yelle233 -c user.email=1376982098@qq.com commit`，提交信息不带任何工具署名，不修改 git 配置，不 push。

移植来源：`/tmp/hoi4-research/hoi4-bridge`，提交见该目录 `git rev-parse HEAD`，需写入 `THIRD_PARTY_NOTICES.md`。

## File Structure

```
LICENSE                         AGPL-3.0 全文
THIRD_PARTY_NOTICES.md
.gitignore                      build/ dist/ .cache/ __pycache__/
mod/ai_advisor/                 模组本体
  descriptor.mod
  common/scripted_guis/ai_advisor.txt
  interface/ai_advisor.gui
  localisation/{simp_chinese,english}/ai_advisor_l_*.yml
plugin/
  CMakeLists.txt  toolchain-llvm-mingw.cmake  xinput1_3.def
  third_party/minhook/          源码，1.3.4
  src/patterns.inc              特征码表，C++ 和 Python 共用
  src/core.{h,cpp}              日志、镜像范围、特征码搜索、Guarded
  src/text.{h,cpp}              输入框和文字更新
  src/data.{h,cpp}              国家数据、整局数据探测
  src/server.{h,cpp}            命令分发、帧队列、管道
  src/main.cpp                  DllMain、Present 挂接、回车识别、输入法
probe/
  pipe_client.py  icons.py  modinstall.py  report.py  probe.py
  安装.bat  开始测试.bat  卸载.bat  使用说明.txt
tools/
  check_patterns.py             离线检查 hoi4.exe
  package_probe.py              生成 dist/hoi4-staff-officer-probe.zip
tests/
  test_*.py  native/test_core.cpp  native/host.cpp
```

## 管道协议

一个请求一条消息，UTF-8。字段用 `\x1f` 分隔，第一个字段是命令。回复以 `OK\x1f` 或 `ERR\x1f` 开头。

| 命令 | 回复内容 |
|---|---|
| `status` | JSON：`version, exe, pid, language, modules{text,box,data}, scan{名称: rva 或 null}, frame_thread, hwnd` |
| `loc.set\x1fKEY\x1fTEXT` | 空 |
| `loc.hex\x1fKEY` | 该文字在游戏内的原始字节（十六进制） |
| `box.get\x1fNAME` | 输入框当前文字；没打开过返回 `ERR\x1fnot seen` |
| `box.clear\x1fNAME` | 空 |
| `submit.poll\x1fNAME` | 有提交时返回文字并清空输入框；没有返回 `ERR\x1fempty` |
| `player` | 玩家国家代码 |
| `country\x1fTAG` | `耗时毫秒\x1f存档格式文本` |
| `world` | JSON：`class, slots[], attempted, ok, ms, size, error`；成功时文本写入请求第二个字段给出的文件路径 |

---

### Task 1: 特征码表与离线检查工具

**Files:** Create `plugin/src/patterns.inc`, `tools/check_patterns.py`, `tests/test_check_patterns.py`

**Interfaces:** Produces `load_patterns(path) -> dict[str, str]`；`scan(exe: bytes, patterns) -> dict[str, list[int]]`（返回 RVA 列表，只搜 `.text`）。

- [ ] **Step 1:** 从 hoi4-bridge 的 `ScanGame`（只取 `.text` 范围）、`ScanLoc`、`ScanLocalize`、`ScanData`、`ScanEditBox` 抄录特征码，每行一个：

```c
PATTERN(loc_loader, "E8 ?? ?? ?? ?? 48 89 5C 24 30 48 C7 44 24 28 00 00 00 00 C7 44 24 20 03 00 00 00 44 8B 4D ?? 48 8B 7D ?? 4C 8B C7 48 8B 5D ?? 48 8B D3 48 8B C8 E8 ?? ?? ?? ??")
```

名称固定为：`loc_loader, localize, tag_parse, country_by_id, tag_name, writer_ctor, mem_file, box_insert, box_set, box_dtor, box_dtor_old`。

- [ ] **Step 2:** 写失败的测试：用 `struct` 拼一个最小 PE64（一个 `.text` 节，RVA 0x1000，文件偏移 0x400），在已知位置放入字节，断言唯一匹配、通配符匹配、多处匹配和无匹配四种结果，以及 `.text` 之外的字节不参与匹配。
- [ ] **Step 3:** 实现。命令行 `python tools/check_patterns.py hoi4.exe` 逐项打印 `名称  唯一/缺失/多处(n)  RVA`。`box_dtor` 和 `box_dtor_old` 只要求其一；其他任何一项不是唯一匹配就返回退出码 1。
- [ ] **Step 4:** `pytest tests/test_check_patterns.py -q` 通过，提交。

### Task 2: 插件骨架

**Files:** Create `plugin/CMakeLists.txt`, `plugin/toolchain-llvm-mingw.cmake`, `plugin/xinput1_3.def`, `plugin/src/core.{h,cpp}`, `plugin/src/server.{h,cpp}`, `plugin/src/main.cpp`, `tests/native/{test_core.cpp,host.cpp}`

**Interfaces:** Produces（`core.h`）：

```cpp
namespace core {
void LogInit(HMODULE self);
void Log(const char* fmt, ...);
bool ImageInit();
uint8_t* Base();
bool InText(const void* p);
uint8_t* FindIn(uint8_t* from, uint8_t* to, const char* pattern, int* count);
uint8_t* Find(const char* name);
uint8_t* Rel32(uint8_t* insn, int dispOffset, int insnLen);
bool Guarded(void (*fn)(void*), void* ctx, DWORD* code);
template <class F> bool Guarded(F& f, DWORD* code) {
    return Guarded([](void* p) { (*static_cast<F*>(p))(); }, &f, code);
}
}
```

`Find(name)` 只接受唯一匹配，零处或多处都记日志并返回 `nullptr`。

- [ ] **Step 1:** `Guarded` 是全项目唯一使用 `__try` 的地方。clang 不保证捕获同一函数内直接触发的硬件异常，所以被保护的代码必须在独立的非内联函数里：

```cpp
__attribute__((noinline)) static void Invoke(void (*fn)(void*), void* ctx) { fn(ctx); }
bool core::Guarded(void (*fn)(void*), void* ctx, DWORD* code) {
    __try { Invoke(fn, ctx); return true; }
    __except (*code = GetExceptionCode(), EXCEPTION_EXECUTE_HANDLER) { return false; }
}
```

被保护的 lambda 里不能构造需要析构的 C++ 对象（异常时不会执行析构），只做指针读写和游戏函数调用，结果写到外部缓冲区。

- [ ] **Step 2:** `xinput1_3.def` 导出 xinput1_3 的 11 个函数（序号 2 至 8、100 至 103）。插件文件名为 `xinput1_3.dll`，因为 `version.dll` 常被其他插件占用。llvm-mingw 不支持转发到绝对路径时，改为导出跳板函数：首次调用时从 `GetSystemDirectoryW` 加载真正的 `version.dll` 并跳转。`DllMain` 内不调用 `LoadLibrary`。
- [ ] **Step 3:** 挂接 Present（参照 `PresentAddress`、`hk_present`），每帧执行至多 8 个排队命令。管道线程参照 `PipeThread`、`ClientThread`，保留 `PIPE_REJECT_REMOTE_CLIENTS`。请求等待超过 15 秒返回 `ERR\x1ftimeout`。`status` 不进帧队列，挂接失败时也能回答。
- [ ] **Step 4:** `DllMain` 在 `DLL_PROCESS_ATTACH` 时 `SetEnvironmentVariableW(L"SDL_IME_SHOW_UI", L"1")`，用户已自行设置时不覆盖。
- [ ] **Step 5:** `test_core.cpp` 用本机 g++ 编译，测试 `FindIn` 的匹配、通配符、计数和边界；平台相关部分用 `#ifdef _WIN32` 隔开。`host.cpp` 编成 `host.exe`：静态导入 `xinput1_3.dll`，调用 `XInputGetState(0)` 打印返回值（无手柄时为 1167），创建 D3D11 窗口循环 Present 10 秒；并用一次空指针读取和一次空函数指针调用验证 `Guarded` 能捕获。
- [ ] **Step 6:** 在便携版 Wine 下运行 `host.exe`，期间用管道客户端请求 `status`，确认：转发正常、Present 挂上、所有特征码为 null 且程序不崩溃。提交。

### Task 3: 文字与输入模块

**Files:** Create `plugin/src/text.{h,cpp}`; Modify `server.cpp`, `main.cpp`

**Interfaces:** Produces：

```cpp
namespace text {
bool Init();
bool LocSet(const std::string& key, const std::string& value, std::string* err);
bool LocHex(const std::string& key, std::string* hex, std::string* err);
bool BoxGet(const std::string& name, std::string* utf8);
bool BoxClear(const std::string& name);
void OnEnter();
bool TakeSubmit(const std::string& name, std::string* utf8);
}
```

- [ ] **Step 1:** 移植 `ScanLoc`、`RawAddEntries`、`ReadPool`、`ScanLocalize`、`RawLocalize`、`ScanEditBox`、`RawBoxName`、`RawBoxText`、`RawBoxSetText`、`hk_ebInsert`、`hk_ebDtor`。所有 `__try` 改为 `core::Guarded`。`LocSet` 原样传入字节，不做编码转换；只允许修改 `AI_ADVISOR_` 开头的键。只跟踪名称以 `ai_advisor_` 开头的输入框，不读取游戏里其他输入框。
- [ ] **Step 2:** 回车识别：`SetWindowsHookExW(WH_GETMESSAGE, ..., 窗口线程)`，仅在 `PM_REMOVE` 且 `message == WM_KEYDOWN && wParam == VK_RETURN` 时计数。输入法组字时该消息的 `wParam` 是 `VK_PROCESSKEY`，因此不会误发。下一帧执行 `OnEnter()`：输入框存在且去除空白后非空，就保存文字并清空输入框。窗口和线程取自交换链的 `GetDesc().OutputWindow`。
- [ ] **Step 3:** 编译通过，Wine 下 `loc.set` 返回 `ERR`（模块不可用）且不崩溃。提交。

### Task 4: 数据模块

**Files:** Create `plugin/src/data.{h,cpp}`; Modify `server.cpp`

**Interfaces:** Produces：

```cpp
namespace data {
bool Init();
bool Player(std::string* tag, std::string* err);
bool Country(const std::string& tag, std::string* out, double* ms, std::string* err);
bool World(const std::wstring& path, std::string* json, std::string* err);
}
```

- [ ] **Step 1:** 移植 `ScanData`、`RawCountryByTag`、`RawWriteObject`、`RawPlayerTag`、`DumpCountry`。计时只包含游戏写入函数本身。`Country` 在测试包里只允许读取玩家自己的国家，其他国家返回 `ERR\x1fnot allowed`。
- [ ] **Step 2:** `World`：对 `*g_gamestate` 用 MSVC RTTI（虚表前 8 字节的 CompleteObjectLocator，签名必须为 1）读类名，记录前 32 个虚表槽的 RVA。仅当第 1 个槽与国家对象的第 1 个槽相同时，才调用第 2 个槽尝试整局写出；否则 `attempted=false`。
- [ ] **Step 3:** 编译通过，Wine 下 `player`、`country`、`world` 都返回 `ERR`。提交。

### Task 5: 测试用模组

**Files:** Create `mod/ai_advisor/**`, `tests/test_mod_files.py`

- [ ] **Step 1:** 写失败的测试：`.gui`、`.txt` 花括号配平；yml 以 UTF-8 BOM 开头且首行是 `l_simp_chinese:` / `l_english:`；两种语言的键完全一致；`.gui` 中引用的 `AI_ADVISOR_*` 键都存在；scripted GUI 的 `window_name` 都在 `.gui` 中定义。
- [ ] **Step 2:** 实现两个窗口：

  - `ai_advisor_toggle_window`：右侧小图标 `ai_advisor_toggle`，`shortcut = "ALT+C"`，点击切换国家标记 `ai_advisor_open`。
  - `ai_advisor_window`：420×460，可拖动。含标题、关闭图标、可滚动容器（文字框 `AI_ADVISOR_LOG`，`maxWidth = 370`，`maxHeight = 2000`）、状态行 `AI_ADVISOR_STATUS`、输入框 `ai_advisor_input`（`ignore_enter = yes`，字体 `hoi_18`）。
  - scripted GUI 用 `context_type = player_context`、`ai_enabled = { always = no }`，不使用 `dirty`。面板可见条件：`has_country_flag = ai_advisor_open` 且 `is_ironman = no`。

  占位文字：`AI_ADVISOR_LOG` 为“未检测到插件。请先运行随军参谋的安装程序。”；另有固定对照键 `AI_ADVISOR_ENCODING: "补给测试"`，用于判断游戏内部的文字编码。

- [ ] **Step 3:** 测试通过，提交。

### Task 6: 测试程序

**Files:** Create `probe/{pipe_client,icons,modinstall,report,probe}.py`, `probe/*.bat`, `probe/使用说明.txt`, `tests/test_probe.py`

**Interfaces:**
- `pipe_client.Client(transport).call(cmd, *args) -> str`，失败抛 `ProbeError`。
- `icons.collect(game_dir) -> dict[str, str]`：解析 `interface/*.gfx`，返回 `texturefile` 位于 `gfx/texticons/` 的 `GFX_名称 -> 路径`。
- `icons.pick(available) -> dict[str, str]`：按候选名单为 `supply, organisation, manpower, stability, war_support, political_power, civ_factory, mil_factory, fuel, army` 各选一个存在的图标；没有就省略。
- `modinstall.install(user_dir, mod_src)`、`uninstall(user_dir)`：只写入和删除 `mod/ai_advisor/` 与 `mod/ai_advisor.mod`。
- `probe.detect_encoding(hex: str) -> str | None`：与“补给测试”的 utf-8、gb18030 字节比较。
- `probe.multiplayer(log_text: str) -> bool | None`：取最后一次出现的 `Launching MULTIPLAYER-game` 或 `Launching SINGLEPLAYER-game`。
- `probe.sanitize(text: str) -> str`：去掉 `$ [ ] § £ @ " \` 和控制字符。
- `probe.render(question, lines, icons) -> str`：每行 `£图标 文字`，用 `\n` 连接，不超过 4 行。

- [ ] **Step 1:** 为以上纯函数和假管道写失败的测试，包括：注入 `[ROOT.GetName]` 被清除；图标缺失时该行仍显示文字；日志中先单人后多人时返回 True；没有记录时返回 None；`uninstall` 不删除其他文件。
- [ ] **Step 2:** 实现。流程：
  1. 等待管道，读取 `status`，写入 `report/status.json`。
  2. 从 `status.exe` 得到游戏目录，收集图标，写入 `report/icons.json`。
  3. 读 `loc.hex AI_ADVISOR_ENCODING` 判断编码；判断不出时按 utf-8 继续，并记入报告。
  4. 向面板写入欢迎语、国旗和全部选中图标的样例。
  5. 每 100 毫秒 `submit.poll`。收到文字后，面板显示该文字和 4 行带图标的示例回答，并执行一次 `country`（写入 `report/country.txt`，记录耗时）。首次提交时再执行一次 `world`；多人模式下跳过 `world`。
  6. 退出时生成 `report/summary.txt` 和 `report.zip`。报告不包含 API Key、完整用户名路径（用 `~` 代替用户目录）。
- [ ] **Step 3:** `安装.bat`：定位 Steam 库中的游戏目录（注册表 `SteamPath` 加 `libraryfolders.vdf`，查找应用 394360），找不到时让用户粘贴路径；目标处已有 `xinput1_3.dll` 且不是本插件时停止并说明，不覆盖；`version.dll`、`winhttp.dll`、`winmm.dll` 等其他插件完全不动。`卸载.bat` 只删除本插件文件和本模组。游戏运行时两者都拒绝执行。
- [ ] **Step 4:** 测试通过，提交。

### Task 7: 打包与整体冒烟测试

**Files:** Create `tools/package_probe.py`, `tests/test_package.py`, `LICENSE`, `THIRD_PARTY_NOTICES.md`

- [ ] **Step 1:** 下载 Python 3.12.10 嵌入版并核对固定的 SHA-256，连同 `xinput1_3.dll`、模组、测试程序和许可文件打成 `dist/hoi4-staff-officer-probe.zip`。
- [ ] **Step 2:** 测试断言压缩包内容完整、`.bat` 为 CRLF 且可被中文 Windows 正确显示（文件开头 `chcp 65001`）、不含 `.dds/.tga/.exe`（嵌入版 Python 自带的除外）。
- [ ] **Step 3:** 在 Wine 下解压到临时目录，用包内的 Python 连接 `host.exe` 中的插件，确认报告能生成。
- [ ] **Step 4:** 全部测试通过，提交。

## 真机测试清单（由用户执行）

| 编号 | 操作 | 需要反馈 |
|---|---|---|
| T1 | 开单人局，打开面板，用中文输入法提问 | 能否看到候选框；面板是否显示提问和图标；截图 |
| T2、T3 | 提问后自动执行 | `report.zip` |
| T4 | 两台电脑联机一个游戏年，都启用模组，只有一方装插件 | 是否失步或被移出 |
