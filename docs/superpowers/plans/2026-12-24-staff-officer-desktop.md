# Staff Officer 0.4.2 Desktop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Double-click one Windows launcher to install, configure a remembered provider and run the advisor without a browser.

**Architecture:** Reuse the embedded Python, existing installer transaction, `Store` and runtime loop. A small Windows GUI executable launches the packaged `pythonw` with a fixed module entry; a native Win32 dialog drives the Python controller. Separate the provider being edited from the provider used by the game.

**Tech Stack:** Windows 10/11 x64, Win32, LLVM-MinGW C++17/RC, Python 3.12 standard library, pytest.

> Status (2026-12-24): all three tasks implemented and verified in the sandbox. Native Windows behaviour is evidenced only under Wine 9.0 with private Xvfb; see `.superpowers/sdd/v42-task-3-report.md`.

## Global Constraints

- Work on the existing `main` checkout; no push, release, game installation, real credentials, paid model calls or user settings access. Use temporary fake stores and game trees. Keep 0.4.1 archives intact.
- `随军参谋.exe` is the only user launcher in the formal archive. Do not alter the independent developer probe package or change game protocol 0.2.0.
- Keep the existing app's privacy, file ownership and rollback guards. Use ordinary per-user permissions. Never include keys in JSON, log output, command arguments, environment, errors or browser responses.
- Review the actual diff after each test-first batch. Keep implementation changes in the worktree until an integration commit is requested.

### Task 1: Remember one profile per provider

**Files:** `advisor/providers.py`, `advisor/transport.py`, `advisor/settings.py`, `tests/test_settings.py`, `tests/test_coach.py`.

- [x] Use the existing `store`, `FakeVault`, `REMOTE`, `KEY` fixtures. Add these failing cases plus legacy saved key consumption, clear-all, invalid provider, same-provider address change, rollback while saving an inactive provider, independent web/vision flags and a same-address cross-provider history reset.

```python
def test_selecting_and_testing_an_inactive_profile_does_not_activate_it(store):
    first = Profile("https://api.deepseek.com/v1", "deepseek-flash", provider="deepseek")
    second = replace(first, provider="custom")
    store.save(first, KEY, vision_model="vl", approved_endpoint=first.endpoint, web=True)
    with pytest.raises(ModelError):
        store.save(second, "")
    store.save(second, "other")
    ping = Mock(return_value="OK")
    store.test_connection(first, "", send=ping)
    ping.assert_called_once_with(first, KEY, [{"role": "user", "content": "Reply OK."}])
    assert store.load() == second and store.key(first) == ""
    assert not store.vision() and not store.web_enabled()
    store.save(first, "", web=True)
    assert store.load() == first and store.key(first) == KEY
    store.remove("deepseek")
    assert store.load() is None and store.saved("custom") == second
    store.clear()
    assert not store.vault.data
```

- [x] Run `python3 -m pytest -q tests/test_settings.py -k inactive_profile` before production edits; expect missing provider argument. Add a fixed ordered catalogue `PRESETS` mapping id to immutable `Preset(label, endpoint, models, hint)` with these exact destinations. Models are editable examples, not guarantees. Empty tuples require a user ID. `provider_for(endpoint)` compares fully normalized addresses (including the 0.4.1 DeepSeek address), default `"custom"`.

```python
PRESETS = {
    "deepseek": Preset("DeepSeek", "https://api.deepseek.com/v1", ("deepseek-flash", "deepseek-v4-pro"), "使用开放平台 API 密钥"),
    "qwen": Preset("通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1", ("qwen-plus", "qwen3.6-flash"), "百炼北京地域，其他地域请修改地址"),
    "kimi": Preset("Kimi", "https://api.moonshot.cn/v1", ("kimi-k3.1-pro", "kimi-k3"), "使用 Kimi 开放平台密钥"),
    "ark": Preset("火山方舟 · 豆包", "https://ark.cn-beijing.volces.com/api/v3", ("doubao-seed-2-2-turbo-261215",), "输入已开通的模型 ID 或 ep- 接入点 ID"),
    "glm": Preset("智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", ("glm-5.3-flash", "glm-5.3-flashx"), "使用智谱开放平台通用接口"),
    "hunyuan": Preset("腾讯混元 · TokenHub", "https://tokenhub.tencentmaas.com/v1", ("hy4-flash", "hy4", "hy3"), "使用广州地域 TokenHub API 密钥"),
    "siliconflow": Preset("硅基流动", "https://api.siliconflow.cn/v1", ("deepseek-ai/DeepSeek-V4-Flash",), "使用模型广场中的完整模型 ID"),
    "openai": Preset("OpenAI", "https://api.openai.com/v1", ("gpt-5.4-mini",), "使用 OpenAI API 密钥，不是 ChatGPT 订阅"),
    "gemini": Preset("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", ("gemini-3.6-flash", "gemini-3.5-flash-lite"), "使用 Gemini API 密钥"),
    "openrouter": Preset("OpenRouter", "https://openrouter.ai/api/v1", ("openai/gpt-5.4-mini",), "填写厂商/模型 ID，可能由第三方托管"),
    "ollama": Preset("Ollama · 本机", "http://127.0.0.1:11434/v1", (), "先启动 Ollama，填写 ollama list 中的名称"),
    "lmstudio": Preset("LM Studio · 本机", "http://127.0.0.1:1234/v1", (), "先开启本地服务器，填写已加载模型的 ID"),
    "custom": Preset("自定义 · OpenAI 兼容", "", (), "填写服务地址和支持 Chat Completions 的模型 ID"),
}
```

- [x] Extend `Profile` with trailing `provider: str = "custom"` and preserve it through `normalize`, `replace`, vision, retries and history comparison. No provider field on the wire. Keep the active record flat in settings JSON for backwards compatibility, with `others` mapping inactive id to public record; no active fields means offline. Read old files lazily; infer only absent provider. Serialize known validated fields only. Use provider-aware exact endpoint targets and keep the legacy target for the canonical owner of that exact endpoint, so upgrades need no secret copy:

```python
identity = profile.endpoint
if profile.provider != provider_for(profile.endpoint):
    identity = profile.provider + "\0" + profile.endpoint
return "HOI4StaffOfficer:" + hashlib.sha256(identity.encode()).hexdigest()
```

- [x] Implement `Store.saved(provider) -> Profile | None`, `Store.options(provider) -> dict` with `credential`, `vision_model`, `web` only, `test_connection(profile, key, send=chat)`, `remove(provider)` and all-profile `clear()`. Public `key` is active-only, including active vision; private lookup for tests and activation requires same saved provider and exact normalized endpoint. Reuse existing `save` arguments and atomic replace, preserve inactive credentials and restore only affected targets on failure. In any retained browser fallback never expose inactive secrets or automatically choose another credential when editing a URL. Run `python3 -m pytest -q tests/test_settings.py tests/test_coach.py` and review the diff.

### Task 2: Native dashboard and setup

**Files:** `plugin/CMakeLists.txt`, `plugin/launcher.cpp`, `plugin/launcher.rc`, `advisor/desktop.py`, `advisor/win32.py`, `advisor/__main__.py`, `advisor/runtime.py`, `probe/modinstall.py`, `tests/test_desktop.py`, `tests/test_distribution.py`, `tests/test_runtime.py`.

- [x] Add tests using the `machine` fixture of `tests/test_distribution.py` for install/update/foreign files, missing and cancelled folder, mod-only and uninstall. Add controller tests for dropdown restore, switching destinations clears pending key/image consent, save/test errors, offline operation, double start, cancellation and clean stop. Check `runtime.run(stop=..., report=...)` using a fake pipe and `threading.Event`, including stop on first waiting hint and closing capture. Begin with:

```python
def test_dashboard_install_update_and_uninstall(machine):
    from advisor.desktop import inspect_install, manage
    base, game, mods = machine
    user = mods.parent
    assert inspect_install(base, user, game).action == "install"
    manage("install", base, user, game)
    assert inspect_install(base, user, game).action == "start"
    (game / mi.PLUGIN_DLL).write_bytes(DLL + b"old")
    assert inspect_install(base, user, game).action == "update"
    manage("uninstall", base, user, game)
    assert inspect_install(base, user, game).action == "install"
```

- [x] `python3 -m pytest -q tests/test_distribution.py -k dashboard_install` goes red. Factor a noninteractive `modinstall.perform(action, base, user, game)` from the current plan/commit function, returning user-facing status; keep CLI detection and input in `main`. Inspect via existing `_plan` output without applying it; distinguish missing, out of date, foreign files, missing `hoi4.exe` and ready. No overwrite of foreign files; guard before planning and immediately before `_apply`.
- [x] Add cooperative stop and status to `runtime.run(*, stop=None, report=print)`; use interruptible waits when a stop event is present, retain CLI sleeps and `finally: session.close()`. Use background threads for runtime and one-shot actions, a UI-drained queue for messages and a distinct run-finished signal. Never start twice, stop via the event and wait for cleanup before accepting a new start. Store only non-secret pending UI fields; never echo saved keys. The desktop opens through `--desktop` and `--settings` (directly to models); keep any browser compatibility entry explicit and separate.

```python
def main_action(action, running):
    return "停止参谋" if running else {
        "install": "安装参谋", "update": "更新参谋", "start": "启动参谋",
        "choose": "选择游戏目录", "blocked": "重新检测",
    }[action]
```

- [x] Add a GUI target independent of the plugin DLL. Resolve the executable directory using `GetModuleFileNameW`, use the absolute packaged `python\\pythonw.exe` as `CreateProcessW` application, command line `"<absolute-pythonw>" -I -B -m advisor --desktop`, working directory the release root, never shell out or search `PATH`. Missing files/start failure must show a Chinese native error. Wait for the child, report abnormal exit, close handles.

```cmake
add_executable(staff_officer WIN32 launcher.cpp launcher.rc)
target_link_options(staff_officer PRIVATE -static -municode)
target_link_libraries(staff_officer PRIVATE user32)
```

- [x] Use a `DIALOGEX` resource (UTF-8, Microsoft YaHei UI, system DPI aware), loaded as a data file from `随军参谋.exe` in `advisor/win32.py` using pointer-width-safe ctypes. `DialogBoxParamW` callback handles `WM_INITDIALOG`, `WM_COMMAND`, `WM_TIMER`, `WM_CLOSE`; top-level named mutex prevents duplicate windows. Warm off-white canvas, forest-green masthead and brass rule, native keyboard-accessible controls and status text. Two pages: 首页 (installation, connection, active model, primary action, management and directory picker) and 模型设置 (preset list, editable model combo, password edit, address display, advanced options, usage hints, explicit test/save, separate confirmed delete/clear). Fresh editing cannot affect live service until save. CLI import stays portable on Linux. Build `cmake --build plugin/build-issues --target staff_officer -j2` and run `python3 -m pytest -q tests/test_desktop.py tests/test_distribution.py tests/test_runtime.py`. Review changes; incomplete Windows evidence is reported separately.

### Task 3: Release integration

**Files:** `tools/package_advisor.py`, `tests/test_distribution.py`, `tests/test_runtime.py`, `advisor/__main__.py`, `advisor/runtime.py`, `README.md`, `mod/ai_advisor/descriptor.mod`, both `mod/ai_advisor/localisation/*/*.yml`.

- [x] Replace formal BAT assertions (not probe tests) with a single exact root GUI executable, strict source allowlist plus `advisor/providers.py`, `advisor/desktop.py`, `advisor/win32.py` and unchanged embedded `_pth`. Fixture writes a mock launcher beside the DLL. Require self-check and version 0.4.2. Run `python3 -m pytest -q tests/test_distribution.py` red before edits.

```python
assert [n for n in z.namelist() if "/" not in n and n.endswith(".exe")] == ["随军参谋.exe"]
assert not any(n.lower().endswith(".bat") for n in z.namelist())
assert z.read("随军参谋.exe") == dll.with_name("staff_officer.exe").read_bytes()
```

- [x] Update `_sources(dll)` to include `"随军参谋.exe": Path(dll).with_name("staff_officer.exe")`, preserve build/check APIs, exact allowlist, runtime verification, rejection of linked sources, local paths and archive clobbers. Update formal version identifiers, in-game directions, build and offline instructions. Retain technical CLI diagnostics and explain provider limitations, credentials, consent and connection cost.
- [x] Re-run distribution tests, then `cmake --build plugin/build-issues -j2`, `python3 -m advisor --check`, `python3 -m pytest -q -rs tests`, `git diff --check`, `python3 tools/package_advisor.py --dll plugin/build-issues/xinput1_3.dll`. Verify `check`, `ZipFile.testzip()`, byte equality to `_sources`, GUI subsystem, digest and previous archive preservation. Exercise the packaged desktop in an isolated Windows-compatible environment if available, never the user's installed copy. Report platform limitations separately.
