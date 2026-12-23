# Staff Officer 0.3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer follow-ups about a blocked national focus or the visible battle, starting with the player's live country and installed rules rather than an image.

**Architecture:** Keep the existing read-only 0.2.0 plugin protocol. The companion owns short-lived question evidence, route position, source selection, OCR, model calls and guarded output. Treat a screenshot as a one-shot fallback and public pages as untrusted references, not live readings.

**Tech Stack:** Windows x64, HOI4 1.20.2.1.0f3f Steam, DX11, embedded Python 3.12, Win32 window rendering and Windows local OCR, HTTPS, OpenAI-compatible Chat Completions, pytest.

## Global Constraints

- [Approved design](../specs/2026-12-23-staff-officer-0.3-design.md). Non-Ironman single player and multiplayer, never hidden information, commands, other-country requests, saves or game assets. Unknown data is not zero.
- Simplified Chinese dialogue, 1-4 rows of at most 44 half-width cells, existing icon vocabulary. Preserve offline diagnoses, local reminders, provider error handling and secret filtering.
- No desktop capture, continuous recording, screenshot files or raw OCR/logs in reports. Optional image egress defaults off and binds to an explicitly approved normalized endpoint. No screenshots to fallback, text or search requests.
- Test first with synthetic fixtures; distinguish stub, Wine, Windows, genuine gameplay, multiplayer and paid services. Work on `main` per user, use `yelle233` for local commits. No push or active-install changes.

---

### Task 1: Player evidence and a resumable local route

**Files:** `advisor/{facts,focus,guide}.py`, `tests/{test_focus,test_facts,test_guide}.py`.

**Interfaces:** Keep `snapshot(tag, text)`, `brief(question, facts)`, `diagnose(question, facts)` and `FocusIndex.answer(question, facts)`. `FocusIndex.reset()` clears navigation only. Expose `FocusIndex.resolve_title(text: str) -> str | None` for an unambiguous exact localised title and `FocusIndex.target` (ID or None). `FocusIndex.navigate(question, facts, visible=None)` takes an optional resolved ID, returns the same rows as `answer`. No runtime dependency.

- [ ] Add tests with the existing fixture helpers, including six nodes in reverse lexical order, shared roots, alternative and impossible branches, progress while paging, tag changes, duplicate titles, strict numeric thresholds and an unrelated topic. Assert actual dependency order rather than set membership.

```python
def test_xp_cannot_come_from_other_scopes():
    facts = snapshot("GER", "experience_status={army_experience=9.999} other={army_experience=22}")
    assert facts["army_experience"] == 9.999
    assert brief("燃料", facts) == {"tag": "GER"}
    assert not snapshot("GER", "experience_status={army_experience=1 army_experience=2}")

def test_resume(tmp_path):
    rules(tmp_path, """focus_tree={ focus={id=GER_z cost=1}
        focus={id=GER_a cost=1 prerequisite={focus=GER_z}
        available={has_army_experience>=10}} }""")
    index = FocusIndex(tmp_path)
    f = {"tag":"GER", "completed":[], "army_experience":9}
    assert "GER_z" in str(index.navigate("GER_a", f))
    assert "陆军经验" in str(index.navigate("具体怎么做", f))
    assert "GER_z" not in str(index.navigate("完整路线", f | {"completed":["GER_z"]}))
    index.reset()
    assert not index.navigate("继续", f)
```

- [ ] Run `python3 -m pytest -q tests/test_focus.py tests/test_facts.py tests/test_guide.py` and confirm failures on missing readings/navigation.
- [ ] Read only direct scalars from `experience_status` and direct `production.general_lines.building.active_factories` (complete samples only); reject ambiguous singleton values, never infer available civilian factories. Preserve raw XP precision and scope the readings to explicit requests. Add local XP and construction usage answers. Extend `NUMERIC` for the three XP fields and command power. Without exact supporting values show unknown, never infer deployed manpower from reserves.

```python
for branch, label in (("army", "陆军"), ("navy", "海军"), ("air", "空军")):
    key = branch + "_experience"
    NUMERIC["has_" + key] = (key, label + "经验", "army")
NUMERIC["has_command_power"] = ("command_power", "指挥点数", "army")
```

- [ ] Reuse `_route`'s winning plan and fail-closed budgets. Derive the displayed dependency order with completed nodes initially satisfied. Never reconstruct a route by parsing formatted output. Carry a first actionable failed gate, its exact comparison, and the pending order forward as structured results. Preserve old short summaries. Use three entries plus a continuation hint when more remain. Recompute every time and reset cursor on changed order, explicit restart, new goal or tag. Never retain raw facts.

```python
ready = set(done)
order = []
while plan - ready:
    eligible = [k for k in plan - ready if all(ready.intersection(g) for g in rules.nodes[k].needs)]
    if not eligible:
        raise _Uncertain("无法确认顺序，请核对国策树")
    step = min(eligible, key=lambda k: (k != current, bool(warnings[k][0]), warnings[k][1], k))
    order.append(step)
    ready.add(step)
```

- [ ] Repeat the focused command with `tests/test_runtime.py`; expect all green. Review and commit `feat: 用本国读数核对国策条件并支持分段追问`.

### Task 2: Local visual evidence and a one-use image boundary

**Files:** create `advisor/{capture,observation}.py`, `advisor/ocr.ps1`, `tests/test_observation.py`. No plugin hooks or changes to the pipe.

**Interfaces:** `Capture(pid, exe)` is a context manager for an authenticated foreground game window. `reset()` invalidates outstanding frames, `take()` atomically consumes the current one or returns None. A frame has `valid()`, `read()` returning OCR lines with bounding boxes, and `crop(box)` returning an in-memory PNG. `observe(frame, question, resolve_title, vision=None)` returns `Observation(focus=None, modifier=None, percent=None, via_image=False)`; `vision(png: bytes) -> str` returns just the signed percentage or empty. `battle_lines(observation)` and `battle_topic(question)` are pure. Missing evidence yields no fabricated battle. Integration and authorization are Task 4.

- [ ] Use generated pixels and fake OCR lines; test a successful local read, missing side, positive bonus, ranges, ambiguous conflicting lines, expired or already consumed frame, wrong window, Escape/cancel, uncertain game, credentials or chat near a number, too-large/full-frame crops, no unnecessary model request and vision refusal. Check that an exact visible focus name is resolved only in a focus tooltip, not arbitrary map text.

```python
def test_specific_battle_is_not_a_country_aggregate():
    a = battle_lines(Observation(modifier="渡河", percent=-30))
    b = battle_lines(Observation(modifier="地形", percent=-15))
    assert "渡河" in str(a) and "地形" in str(b) and a != b
    assert not battle_lines(Observation())
```

- [ ] Run `python3 -m pytest -q tests/test_observation.py` before implementation; expect the missing module.
- [ ] On Windows only, sample the Alt+C shortcut for the connected foreground `hoi4.exe` PID, verify its actual path and window handle, never capture from the desktop. Render only the client via `PrintWindow` with client and full-content flags, discard failure/black frames. Capture on an edge only; cap dimensions and retain a single in-memory frame for at most 30 seconds. Cancel on foreground loss, Escape, close/reopen, expiry, reset or stop. Never block the game for OCR. Dispose every GDI object.

```python
def take(self):
    with self.lock:
        frame, self.frame = self.frame, None
    return frame if frame is not None and frame.valid() else None
```

- [ ] Use system Windows PowerShell with a fixed local script and no profile for Windows.Media.Ocr. Binary input over stdin, bounded UTF-8 JSON lines and coordinates over stdout, no execution policy changes, no temporary images, timeout and fail closed if unavailable. Limit to the pointer region. Accept exact Chinese labels and one explicit friendly-side battle modifier only. On ambiguous digits, allow only a tiny OCR-delimited numeric token from a recognised modifier, not the row or window. Reject overlap, missing anchors, private or uncertain context. Mark a visual candidate as needing confirmation and never quote invented figures.

```python
def battle_lines(obs):
    if obs.modifier not in ACTIONS or obs.percent is None or not -100 <= obs.percent < 0:
        return []
    prefix = "请核对" if obs.via_image else "本场"
    return [("army", ACTIONS[obs.modifier]), ("army", f"{prefix}{obs.modifier}修正{obs.percent:g}%")]
```

- [ ] Repeat `python3 -m pytest -q tests/test_observation.py`; require green, review and commit `feat: 按需识别钢四前台窗口和战斗修正`.

### Task 3: Endpoint consent, public references and settings

**Files:** create `advisor/references.py`, `tests/test_references.py`; modify `advisor/{settings,transport}.py`, `advisor/setup.html`, `tests/test_settings.py`.

**Interfaces:** `Store.save(profile, key, *, vision_model="", approved_endpoint="", web=False)`, `Store.vision() -> Profile | None`, `Store.web_enabled() -> bool`. Use the same normalized endpoint and credential as the primary profile, no fallback for images. `read_percent(store, png, valid, send=chat) -> str`. `Library.lookup(topic, version, dlcs=()) -> tuple[Reference, ...]` for a fixed topic code only. Each `Reference` exposes `code`, `label`, `version`, `hint`, `url`. `catalog()` returns the public link directory. Version 1.20.2.1; unknown DLC means general mechanics only.

- [ ] Test consent disabled by default, persistence across reopening, revoked endpoint, malformed data and no fallback. Check sent wire body contains only one small image and fixed instruction, never question, history or stored key in page. Test local mock public pages, challenge/redirect, deadline, hostile text, old patch/DLC claims, cache, unavailable source, unrecognised query and no raw query transmission.

```python
def test_explicit_consent(store):
    store.save(REMOTE, KEY)
    assert store.vision() is None
    store.save(REMOTE, "", vision_model="vl", approved_endpoint=REMOTE.endpoint)
    assert Store(store.path, store.vault).vision() == Profile(REMOTE.endpoint, "vl")
    store.save(replace(REMOTE, endpoint="https://other.invalid"), "other")
    assert store.vision() is None
```

- [ ] Run `python3 -m pytest -q tests/test_references.py tests/test_settings.py`; confirm new failures.
- [ ] Persist the options in the existing atomic settings transaction. Display the destination and cost, explain local recognition versus image transmission, uncheck on endpoint changes. Keep test-connection text-only. Existing settings stay local-only until enabled. Render reference links with textContent and fixed HTTPS destinations in the current Chinese style.

```python
if not approved_endpoint or normalize(Profile(approved_endpoint, model)).endpoint != current.endpoint:
    return None
return Profile(current.endpoint, model)
```

- [ ] Fetch only fixed topic pages from HOI4 Wiki, official Steam HOI4 patch announcements and Steam guides. Bound response sizes, deadline, cache success and failure by topic/version/DLC; no redirects, user strings or credentials. Match supported passages to a small vocabulary of curated mechanic hints, never feed raw web instructions, statistics or URLs into a model. No recognised relevant passage means no citation. Clearly label version uncertainty and community experience.

```python
if topic not in TOPICS:
    return ()
key = (topic, version, tuple(sorted(dlcs)))
```

- [ ] Repeat the focused command and check settings layout at desktop/mobile widths; review and commit `feat: 按接口授权视觉请求并按主题核对公开资料`.

### Task 4: Session integration and distributable

**Files:** `advisor/{runtime,coach,__main__}.py`, `tools/package_advisor.py`, `mod/ai_advisor/descriptor.mod`, `tests/{test_runtime,test_coach,test_distribution}.py`, `README.md`.

**Interfaces:** Consume `FocusIndex.navigate`, `Capture`, `observe`, `battle_lines`, `read_percent`, `Library.lookup` and `Store` from Tasks 1-3. Use the existing `Session` as the owner of session-scoped evidence and citations. Keep `Coach.ask(question, facts, local_lines)` for ordinary questions. Source entries come from actual successful lookups or local evidence only.

- [ ] Add tests for the real `FocusIndex` across dialogue, real rule fixtures and synthetic supplied observations, current facts after a route change, two battles with identical national summaries, no upload on a direct reading, citations and invalidation after a session change, clear/alert/privacy bypass, blocked transport and packaged imports. Verify existing fake focus handlers remain local. Update release version assertions and independent source allowlist before changing release files.

```python
def test_source_request_never_calls_provider(tmp_path):
    ctx = make(tmp_path, profile=True, polls=["现在指挥点有多少？", "出处"],
               countries={"GER":"command_power=9"})
    ctx.session.step()
    ctx.session.step()
    assert not ctx.sent and "本国" in ctx.client.last_log()
```

- [ ] Run `python3 -m pytest -q tests/test_runtime.py tests/test_coach.py tests/test_distribution.py` for initial failures.
- [ ] Consume a frame once per submitted question, never during a reminder. Only after private input checks and a fresh snapshot, use relevant visible information for missing details. Recheck session and authorization before image egress, after slow lookups, and before rendering. Reset navigation, citations and visual state on clear, reconnect or campaign change. Keep numbers and route/branch authority local. Add optional grounded model advice about the next action using only verified local evidence and curated reference hints, not untrusted snippets. Preserve the local answer on any failure. Answer “出处” without new web/model calls.

```python
def _same_campaign(self, local, player):
    self._require_process()
    return self._local_campaign() == local and self._read_player() == player
```

- [ ] Keep the native protocol at 0.2.0. Pin companion, descriptor and archive to 0.3.0. Include every new runtime module and OCR helper in the explicit allowlist; verify the new imports with embedded Python. Document precise coverage, data sent and unsupported conditions.

```python
DEFAULT_OUT = ROOT / "dist" / "hoi4-staff-officer-0.3.0.zip"
```

- [ ] Run the focused tests, `python3 -m advisor --check`, `python3 tools/package_advisor.py` and source/CRC verification. Run `HOI_WINE=/tmp/hoi4-toolchain/wine-11.23-amd64/bin/wine WINEPREFIX=/tmp/hoi4-toolchain/prefix WINEDEBUG=-all python3 -m pytest -q -rs tests` once on the integrated release. Verify on Windows in a new sandbox if available; never launch an active game or send real screenshots. Report unverified interactive scenarios separately. Review and commit `feat: 集成数据优先的随军参谋 0.3.0 对话与发行包`.
