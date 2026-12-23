# Staff Officer 0.2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the canned probe response with real, short, campaign-aware advice, including useful offline answers.

**Architecture:** Keep the existing scripted GUI, local native pipe and a separate Python process. Only the local process knows settings and credentials. It selects a small set of player facts before constructing any model request. Use a user-started launcher, not an arbitrary process launched by a DLL.

**Tech Stack:** HOI4 1.20.2.1, Windows x64, C++17, embedded CPython 3.12, Windows Credential Manager, localhost HTML, OpenAI-compatible Chat Completions.

## Global Constraints

- Non-Ironman single player and multiplayer; unknown mode is restricted. No commands, saves, debug mode, other-country queries or world dumps. No game assets in the distribution.
- Answer in Chinese, one to four lines, 44 half-width cells per line. Only mapped game icons, no invented numbers. Last ten turns in memory, no raw state, credentials or questions in logs.
- A static match, simulated game, provider stub, Windows host and actual game are separate verification levels. Do not infer multiplayer or paid-provider success.

---

### Task 1: Country-only connection

Files: `plugin/src/{core.h,core.cpp,data.cpp,data.h,server.cpp}`, `probe/{pipe_client,probe}.py`, `tests/native/test_core.cpp`, `tests/test_probe.py`.

- [ ] Exercise the call-site offsets with synthetic `E8` instructions and invalid opcodes. Capture the failure on the current executable (both calculated targets are outside the image). Cover a >64 KiB country reply and deny `world` even when the mode is unknown.
- [ ] Use a single checked call decoder and remove the unrestricted dump command. Bound requests, restrict pipe access and require message read mode on the client.

```cpp
uint8_t* CallTarget(uint8_t* call) {
    return *call == 0xe8 ? Rel32(call, 1, 5) : nullptr;
}
```

- [ ] `python3 -m pytest -q tests/test_native_core.py tests/test_probe.py` and `cmake --build plugin/build -j2` must pass.

### Task 2: Settings and HTTP transport

Files: `advisor/settings.py`, `advisor/transport.py`, `advisor/setup.html`, `tests/test_settings.py`.

- [ ] First exercise save/reload with a fake vault, refused redirects, error sanitization, token/origin checks and an OpenAI-compatible local responder.
- [ ] Implement the following interface. The setup page must never receive the saved key. Bind credentials to the normalized base URL; allow plaintext HTTP only on loopback.

```python
profile = Profile("https://api.deepseek.com/v1", "example-model", "optional-backup")
store.save(profile, "test-key")
assert store.load() == profile
assert store.key(profile) == "test-key"
assert chat(profile, "test-key", [{"role": "user", "content": "ping"}]) == "pong"
```

- [ ] `python3 -m pytest -q tests/test_settings.py` must pass without external traffic.

### Task 3: Local rules and context

Files: `advisor/{facts,focus}.py`, `advisor/copilot/`, `THIRD_PARTY_NOTICES.md`, `tests/test_{facts,focus}.py`.

- [ ] Test duplicate keys, malformed or mismatched snapshots, explicit empty research slots, missing values, alternative prerequisites, shared dependencies, mutual exclusion and cycles.
- [ ] Use the pinned Co-Pilot span parser only. Parse direct player fields, never traverse arbitrary subtrees for a statistic. Test alerts on transitions, not on unchanged samples.

```python
facts = snapshot("GER", "fuel_status={ fuel=1 max_fuel=10 }")
assert facts["fuel_pct"] == 10
assert "supply_min_pct" not in facts
assert FocusIndex(game).answer("德奥合并", {"tag":"GER", "completed":[]})
```

- [ ] `python3 -m pytest -q tests/test_facts.py tests/test_focus.py` must pass. Test the German route separately against installed rules and Chinese localization.

### Task 4: Advice and conversation

Files: `advisor/{coach,answer}.py`, `tests/test_coach.py`.

- [ ] Run failing tests for context reset, refusal, timeouts, fabricated figures, special characters, history and too-long lines.
- [ ] `Coach(store, send=chat).ask(question, facts, local_lines)` returns `list[tuple[str,str]]`. A cleaned retry drops history; a configured fallback uses the same endpoint. Format errors get one rewrite. Never expose server error bodies. Prefer authoritative offline routes over speculative text.

```python
assert width("补给35%") == 7
assert len(coach.ask("为什么打不动", facts, local_lines)) <= 4
```

- [ ] `python3 -m pytest -q tests/test_coach.py` must pass using only local fixtures.

### Task 5: Game loop and distribution

Files: `advisor/{__init__,__main__,runtime}.py`, `tools/package_advisor.py`, `mod/ai_advisor/descriptor.mod`, `README.md`, `tests/test_runtime.py`.

- [ ] Simulate handshake, submitted question, local and model replies, stale session, disconnect, repeated alerts and packaged import.
- [ ] Use `status`, `loc.hex`, `submit.poll`, `player`, `country`, `loc.set` only. Reset when game or country changes. Keep alerts local and separate from chat. Ship an explicit file allowlist with the existing embedded runtime, install/uninstall and settings launchers.

```python
assert not any(cmd == "world" for cmd, *args in calls)
assert any(cmd == "loc.set" and key == "AI_ADVISOR_LOG" for cmd, key, *_ in calls if cmd == "loc.set")
```

- [ ] Run `python3 tools/package_advisor.py`, `python3 -m pytest -q tests` with Wine enabled, and Windows offline smoke checks over SSH using an isolated directory. Do not replace a running game, active playset, keys or unrelated files. Review the diff and record limitations before committing as `yelle233`.
