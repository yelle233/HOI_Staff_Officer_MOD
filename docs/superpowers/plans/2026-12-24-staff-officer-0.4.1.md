# Staff Officer 0.4.1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One Enter per message, readable answers grounded in this campaign, and local evidence for live validation.

**Architecture:** Keep Windows input ownership in the native message handler. Use the existing session for read-only samples, short-lived strategy and performance state; keep answer validation before history, and presentation after validation. Never treat a simulated campaign as a real one.

**Tech Stack:** C++17, Win32, Python 3.12, pytest, CMake, LLVM-MinGW, existing game localisation and OCR.

## Global Constraints

- Windows x64, Steam 1.20.2.1.0f3f, DX11, Simplified Chinese, non-Ironman. Preserve Alt+C, scrolling, ten turns, the 0.2.0 pipe protocol, own-country scope, and image/web consent.
- Work on `main` in place. Do not revert or stage the prior issue fixes, deploy, push, change a save or send a real model request. Review each batch with a scoped diff; keep integration commits separate from this working tree until requested.
- Use the synthetic fixtures below with local fakes; Windows game acceptance is separate. No private names, raw country text, OCR results or provider details in diagnostics.

---

### 1. Own the accepted Enter

**Files:** `plugin/src/core.h`, `plugin/src/text.cpp`, `tests/native/test_core.cpp`.

- [ ] Exercise the real gate through down, repeat, `Take()` and up, including IME, idle, cancelled, lost focus and second fresh Enter:

```cpp
core::SubmitGate gate;
gate.Edited();
CHECK(gate.Enter(false, false));
CHECK(gate.Take());
CHECK(gate.Enter(false, true));
CHECK(!gate.Take());
CHECK(gate.Release());
CHECK(!gate.Enter(false, false));
CHECK(!gate.Release());
```

- [ ] `python3 -m pytest -q tests/test_native_core.py` first exposes the missing consume decision.
- [ ] Return ownership from the atomic Armed-to-Pending transition. Keep held-key state distinct from pending text so a frame does not release it. In `GetMsgProc` convert only owned game `WM_KEYDOWN`, `WM_CHAR` and `WM_KEYUP` to `WM_NULL` before the next hook; cancel on focus loss in the actual window callback too. Do not consume a composing or unrelated key. Replay with a fake original window procedure.
- [ ] Rerun the native test and compile `cmake --build plugin/build-issues -j2`. Expect one submit, zero game messages, normal idle forwarding.

### 2. Ground model readings, then format the panel

**Files:** `advisor/answer.py`, `advisor/coach.py`, `advisor/facts.py`, `advisor/runtime.py`, `tests/test_coach.py`, `tests/test_runtime.py`.

- [ ] Use real `Coach.ask` fixtures, both JSON and prose, with good and wrong values and cross-field collisions:

```python
bad = reply(line("目前政治点有900点"), line("燃料库存95%", kind="advice"))
coach, send, _ = session(bad, bad)
assert coach.ask(ASK, FACTS | {"fuel_pct": 10}, LOCAL) == LOCAL
assert send.call_count == 2 and not coach._history
```

- [ ] `python3 -m pytest -q tests/test_coach.py tests/test_runtime.py -k 'ground or icon or adaptive'` must reproduce unsupported values and wrong symbols. Replace obsolete expectations for icons, online direct readings and unsupported dock totals, preserving the tests for valid route numbers.
- [ ] Validate normalized, unwrapped rows before `compact`, including prose. Compare current measurements by object and unit; reserve explicit recipe/threshold/timing examples for advice. A bad row requests one rewrite, never falls back through unvalidated prose. Use the existing `diagnose` path for unambiguous direct readings. In the display path choose the exact available topic symbol or plain text, mark conclusion/evidence/action locally, suppress repeated icons and cap ordinary replies at four physical lines. Keep events, routes and explicit analyses detailed (up to twelve). Preserve local paging, sources, flags, safety warnings and usable offline answers.
- [ ] Run `python3 -m pytest -q tests/test_coach.py tests/test_runtime.py tests/test_facts.py` and inspect actual localised log strings for source, spacing and wrapping.

### 3. Match split event labels

**Files:** `advisor/events.py`, `tests/test_runtime.py`.

- [ ] `ctx, _ = popup_ctx(tmp_path, 'unused', texts=('资源','谈判','接受','提议','拒绝提议'), profile=False)` then `ask(ctx, '该怎么选')`; expect `政治点-10` in `newest(ctx)`. Repeat with scaled boxes, multiple titles, distant lines, a private marker and a stale frame.
- [ ] `python3 -m pytest -q tests/test_runtime.py -k 'popup or event_choice'` must first fail for valid wrapping.
- [ ] Extend `EventIndex.match(rows)` to use adjacent, aligned OCR rows with height-relative bounds. Require a unique event and non-overlapping visible labels. Keep dynamic, hidden, private and stale evidence excluded. Only localized static data goes to `Coach.advise_event`.
- [ ] Rerun the focused command plus `python3 -m pytest -q tests/test_observation.py`. The actual DX11 window, IME and UI scale remain a Windows gate.

### 4. Keep campaign observations local

**Files:** `advisor/strategy.py`, `advisor/dialogue.py`, `advisor/facts.py`, `advisor/runtime.py`, `tests/test_runtime.py`.

- [ ] Set an armour goal in `make(tmp_path, profile=True)`; use `ctx.countries["GER"] = "production={equipments={equipment={archetype=infantry_equipment amount=75 shortage=25}}}"` then ask `装备趋势`. Change amount to 95 and shortage to 5, ask again and assert `+20` and `-20`, not a daily rate. Ask `阶段计划`; assert no sends. Change player, regress date and clear to test isolation.
- [ ] `python3 -m pytest -q tests/test_runtime.py -k '趋势 or trend or phase_plan or goal'` should fail on missing local commands.
- [ ] `Strategy.observe(facts, country, tag)` records only bounded samples of `national(country, tag)` and aggregate risks. Observe once per fresh player question, never a hand report or second comparison read. `Strategy.answer` owns trend/plan intents and goal follow-ups, with no provider transfer, disk writes or fictitious dates. Reset on local session changes, clear or time reversal.
- [ ] Rerun targeted tests and `python3 -m pytest -q tests/test_strategy.py tests/test_readiness.py`.

### 5. Measure the live path without extra polling

**Files:** `plugin/src/server.cpp`, `advisor/runtime.py`, `advisor/__main__.py`, `tests/test_runtime.py`.

- [ ] Use a fake clock and status frame counter, `country` replies with a serialization time prefix, mixed known/unknown data and a changed player. Check `ask(ctx, "性能")` is local, `ask(ctx, "数据核对")` distinguishes missing from zero. Test `ctx.clock.t = 10; ask(ctx, "燃料多少")` with a due alert and count one new `country` request, then verify a new question reads fresh.
- [ ] `python3 -m pytest -q tests/test_runtime.py -k 'performance or calibration or same_tick'` exposes the missing observations and redundant read.
- [ ] Add a relaxed atomic count to existing `NoteFrame` and optional `status` field. Compute frames per elapsed monotonic second only between valid samples of the same process. Separate native prefix, full pipe, parse and previous answer durations; no subtraction presented as network or GPU time. Use already requested country data for an on-demand local cross-check; retain `--country-shape` for sharing. Limit reuse to the same step and confirmed player, never the post-model comparison. Compare a large synthetic workload before/after.
- [ ] Rerun focused tests plus the campaign, alert and stale-selection cases. Verify missing frame data on an older plugin does not imply zero FPS.

### 6. Integrate and verify the experimental package

**Files:** `README.md`, `advisor/__main__.py`, `advisor/setup.html`, `mod/ai_advisor/descriptor.mod`, `tools/package_advisor.py`, `tests/test_runtime.py`, `tests/test_distribution.py`.

- [ ] Assert `package.DEFAULT_OUT == ROOT / "dist/hoi4-staff-officer-0.4.1.zip"` and `0.4.1 OK` from self-check. Run `python3 -m pytest -q tests/test_distribution.py` before and after aligning app and descriptor versions. Preserve the existing native protocol version. Include new runtime files in both release allowlists.
- [ ] Build the fresh DLL and run `python3 -m advisor --check`, `python3 -m pytest -q -rs tests`, `git diff --check`, `python3 tools/package_advisor.py --dll plugin/build-issues/xinput1_3.dll`. Verify CRC and byte matches to package sources. Report failures and skipped Wine checks separately.
- [ ] In a Windows test campaign compare Enter with/without IME, a waiting confirm dialog, stock/line names against logistics and production, a popup at multiple UI scales, and the same late-game view with and without the advisor. Only claim observed results.
