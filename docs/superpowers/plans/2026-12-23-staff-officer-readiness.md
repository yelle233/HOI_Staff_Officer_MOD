# Staff Officer 0.4 Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer the [approved scenarios](../specs/2026-12-23-staff-officer-readiness-design.md) in the existing dialogue, starting with individual divisions and production.

**Architecture:** Reuse the parser once per question. A validated current-country Block is temporary input to independent local modules, never to a model. Route explicit detail questions before ordinary chat; convert only an allowlisted comparison into a request. Keep the old summary interface for diagnostics.

**Tech Stack:** Steam 1.20.2.1.0f3f, Windows x64 DX11, companion Python 3.12 stdlib, existing native 0.2.0 protocol, pytest.

## Global Constraints

- Non-Ironman single player and multiplayer. Only the current player's country, local rules and player-visible information. No saves, other-country reads, commands, desktop access, new image egress or changes to the installed game.
- Simplified Chinese dialogue, 1-4 rows of at most 44 half-width cells, existing icons. Unknown is not zero. Distinguish probable schema from in-game verification.
- No detail question, name, position, stable ID, raw Block, history or map goes to a provider. Strategy comparison only: at most 3 anonymised divisions and 3 lines, fixed actions, no free text. Direct readings are local.
- Test first with synthetic inputs. Review the changes and commit locally on main as yelle233. No push. Preserve 0.3.0 archive. Distinguish simulation, live UI, multiplayer and paid provider results.

---

### Task 1: Local readiness, stock and production

**Files:** create `advisor/readiness.py`, `advisor/materiel.py`, `tests/test_readiness.py`. No runtime edits.

**Interface:** `Readiness().answer(question: str, country: Block | None) -> Assessment | None`, `.reset()`. None only for unrelated questions. The argument is already validated and unwrapped. `Assessment` has `rows: list[tuple[str,str]]`, `sources: list[tuple[str,str]]`, `comparison: dict | None`, `options: tuple[str,...]` (action codes). A comparison reserves row zero for the first local action. Expose `ACTIONS: dict[str,str]` mapping fixed action codes to Chinese text, `CATEGORIES: dict[str,str]` mapping standard archetypes to Chinese labels. No I/O or campaign snapshots retained.

- [ ] Write failing tests; import after test setup to get an assertion of the missing interface. Use `from advisor.copilot.clausewitz import parse` for country bodies:

```python
def test_local_chain():
    from advisor.readiness import Readiness
    country = parse('''units={division={id={id=19 type=51} name="三师"
      equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}}
      production={military_lines={id=47 archetype=infantry_equipment active_factories=2
      requested_factories=3 factory_efficiencies={10 30 90} resources={resource=steel need=2}}
      equipments={equipment={archetype=infantry_equipment amount=0}}}''')
    desk = Readiness()
    report = desk.answer("哪个师最缺步兵装备，应该调哪条生产线？", country)
    assert all(s in str(report.rows) for s in ("三师", "240", "钢"))
    assert "三师" not in str(report.comparison) and report.options
    assert "20%" in str(desk.answer("那条线呢", country).rows)
```

- [ ] Run `python3 -m pytest -q tests/test_readiness.py` expecting red. Cover swapped gaps with equal national totals; different missing-count and ratio rankings; partial data and ties; duplicate IDs, reordering, replacement and removed objects; no fabricated template, aggregate deficit, line resource or daily output. Check zero/nonpositive net, positive net and stock-sufficient branch. `python3 -m pytest -q tests/test_readiness.py` must then pass.
- [ ] Implement local parsing in `materiel.py`. Only direct `units.division`, `production.military_lines`, `production.equipments.equipment`, typed `id={id=... type=...}` or direct integer IDs. Match exact `(type,id)` for `equipment_variant_index`; if product unknown, still answer numbered lines and their matching stock by variant, not by a guessed title. Use unique direct `archetype` or standard equipment token, never custom names, to classify. Read direct `equipment.equipment` amounts and required counts, `equipment_ratio` (0..1), `organisation`/`organization`, supply divided by positive `max_supply`, direct `regiments`, `support` or unambiguous country-local `division_templates.division_template` by `division_template_id`. Join `theatres.theatre.orders_group.member.unit` to report group, nonvirtual order count, training and execution stance (0 谨慎, 1 均衡, 2 激进), not an assertion that an attack is executing.

```python
def active_efficiency(active, values):
    if type(active) is not int or not 0 < active <= len(values):
        return None
    slots = values[:active]
    if all(type(v) in (float, int) and 0 <= v <= 100 for v in slots):
        return round(sum(slots) / active, 1)
    return None
```

- [ ] Require unique nonnegative finite direct counts, reject malformed references and incomplete sums. Use `active_factories`, `requested_factories`, `factory_efficiencies`, direct or child `resources.{resource,need}`. Direct `daily_output`, `shortage`, signed `net_daily` and typed `required` are conditional inputs, not claims of game support. Only estimate nationwide days with known positive same-class deficit and net gain (`ceil(shortage/net_daily)`), never infer daily production from speed/cost or produced. Label missing values. Support one-shot local fallback `装备核对：步兵装备 需求1000 已配760 库存0 日产12 全国缺口480 日净增8` using optional typed fields, no persistence or upload; malformed reports stay local, cite player, no fabricated unit.
- [ ] In `readiness.py` route specific questions including named divisions, weakest supply or organisation, 编制/支援连/作战计划, 装备率, line details/equipment stocks, ranking and follow-ups (“它的编制呢”, “那条线呢”, “为什么不先加军工”, “继续”). Keep ordinary national diagnostics unchanged. Restrict remembered selection to local stable identity, category and pagination; resolve each turn anew, clarify duplicate names or unavailable joins. Preserve evidence scope and complete ties. Use `compact` for output. For strategy only build the following closed subset, never use a player string for an enum, reserve action zero as deterministic fallback:

```python
comparison = {"category": "infantry_equipment",
              "divisions": [{"gap": 240, "fill_pct": 76}],
              "lines": [{"active": 2, "efficiency_pct": 20, "steel_need": 2}]}
```

Allowed measurement keys: divisions `gap,fill_pct,supply_pct,organisation`; lines `active,requested,efficiency_pct,daily_output,steel_need,rubber_need,oil_need,aluminium_need,tungsten_need,chromium_need,coal_need`. Send only relevant measurements, not whole records. Prioritize reinforcement checks if stocked; resolve known resource blockers before additional factories if insufficient. Never claim a shortage for an unmatched line. Test then local review and commit `feat: 关联本国逐师战备和生产线，按实际缺口给出建议`.

### Task 2: Command and government

**Files:** create `advisor/council.py`, `tests/test_council.py`. No runtime edits.

**Interface:** `Council(game_dir: Path).answer(question: str, country: Block | None) -> tuple[list[tuple[str,str]],list[tuple[str,str]]] | None`, `.reset()`. Returns rows and sources; None only for unrelated questions. No provider.

- [ ] Start with `python3 -m pytest -q tests/test_council.py` on failing tests including:

```python
def test_laws(tmp_path):
    from advisor.council import Council
    from advisor.copilot.clausewitz import parse
    body = parse("politics={ideas={war_economy limited_exports}}")
    rows, sources = Council(tmp_path).answer("目前的法案是什么", body)
    assert "战时经济" in str(rows) and "有限出口" in str(rows) and sources
```

- [ ] Match `theatres.theatre.orders_group` and `field_marshal_group.orders_group` typed IDs, leader refs and member units. List the actual hierarchy, distinguish absent detail from absent commander. Read local `characters.character` owned records with `corps_commander`/`field_marshal` typed IDs, names, skills (level, attack, defence, planning, logistics) and traits. Only resolve unambiguous own references. Compare attack or logistics for general recommendations if available. Handle “谁指挥第三师”, “将领特长”, “哪个将领适合进攻”, “集团军群”, “顾问”, “国家精神”, “决议” and paging.
- [ ] Use active `politics.ideas`, `characters.appointed_advisors` slot/character and `decision_status` active or timed records, not guessed visibility. Index installed `common/ideas`, `common/decisions`, `common/characters` and `localisation/simp_chinese` lazily with bounded reads and exact tokens, sanitized display only. Distinguish current laws vs other ideas and starting vs current skills. When named rule has verified direct cost compare to political power; no inference of availability from cost alone. Unknown scripted conditions require UI confirmation. Return local source for each used fact/rule only.

```python
def shortfall(cost, points):
    if all(type(v) in (float, int) and abs(v) <= 1e9 for v in (cost, points)) and cost >= 0:
        return max(0, cost - points)
    return None
```

- [ ] Test leaders, duplicate/foreign references, no roster-only invented skill, rules and localization, current law vs proposed change, cost gap and complex conditions, advisor and completed decision not reported available. Run `python3 -m pytest -q tests/test_council.py`, expect green. Review and commit `feat: 核对本国将领指挥链与内政规则`.

### Task 3: Campaign goals and references

**Files:** create `advisor/strategy.py`, `tests/test_strategy.py`; extend `advisor/references.py`, `tests/test_references.py`.

**Interface:** `Strategy().answer(question: str, facts: dict, focus) -> tuple[list[tuple[str,str]],list[tuple[str,str]]] | None`, `.reset()`, `.hint(question: str, facts: dict) -> tuple[str,str] | None`. `focus` can be None; if goal is an exact local title use existing navigation for route status. `references.extra_topic(question: str) -> str | None` only for explicit lookups routed by runtime. No new provider call.

- [ ] Red `python3 -m pytest -q tests/test_strategy.py tests/test_references.py` with existing reference stubs and:

```python
def test_goal():
    from advisor.strategy import Strategy
    s = Strategy()
    assert s.answer("这局我想发展装甲部队", {"tag":"GER"}, None)
    assert "燃料" in str(s.answer("下一步做什么", {"tag":"GER","fuel_pct":3}, None))
    assert "装甲" not in str(s.answer("我的目标", {"tag":"FRA"}, None))
```

- [ ] Recognize only explicit commitments (这局我想、本局目标、设定目标、更换目标), view/clear (我的目标、取消目标), never store arbitrary question history, raw goal goes neither to chat nor lookup, scope by tag and session. Rank recommendations for armour, defence, industry, air, navy, offensive preparation using current known readings and safe checks when missing. Different goals must change priority; identify conflicts for unambiguously named focus via actual FocusIndex rules, never infer mutually exclusive from free text. Preserve ordinary national questions with no goal. Keep a goal-aware one-line suggestion for related strategic advice, never replace direct readings.

```python
def extra_topic(question):
    for pattern, code in ((r"生产|军工|效率","production"),(r"编制|支援连","division"),
                          (r"法案|顾问|国家精神|决议","politics"),(r"将领|指挥","command"),
                          (r"战线|合围|包围","front")):
        if re.search(pattern, question):
            return code
    return None
```

- [ ] Extend fixed sources for Wiki Production, Division, Ideas, Commander, Land battle, relevant Steam player guide passages and official material where applicable. Require a relevant passage supporting each hint, no invented quotes, no relaxing version/DLC/challenge or endpoint guards; reject contradictory/negative passages. Test all topics using fake HTML, invalid titles, challenge, irrelevant and contradictory phrases. No arbitrary search strings. Re-run `python3 -m pytest -q tests/test_strategy.py tests/test_references.py` then review and commit `feat: 按本局战略目标调整建议并扩展可核对资料`.

### Task 4: Local front analysis

**Files:** create `advisor/front.py`, `tests/test_front.py`. No runtime or capture edits.

**Interface:** `Front(game_dir: Path).answer(question: str, country: Block | None) -> tuple[list[tuple[str,str]],list[tuple[str,str]]] | None`. No memory of a player's map or units. Use local geography rather than unvalidated screenshot recognition. Never send positions.

- [ ] Red `python3 -m pytest -q tests/test_front.py` with generated maps and:

```python
def test_no_objective_map_claim(tmp_path):
    from advisor.front import Front
    reply, sources = Front(tmp_path).answer("这条战线能打包围圈吗", None)
    assert "无法" in str(reply) and not sources
```

- [ ] Join `theatres.theatre.front.provinces` and `orders_group.order_instance.root_front` to own assigned `member.unit` and `units.division` by typed IDs, checking `location`, `army_current_supply_ratio`, `max_supply` and organisation. Distinguish multiple fronts; request selection by front number when ambiguous. Never traverse enemy lists, secondary country scopes or unseen control. Do not equate a plan with actual control.
- [ ] On explicit 战线部署/突出部/包围圈/合围/侧翼/退路 questions read local `map/definition.csv` and `map/provinces.bmp` (bounded uncompressed 24-bit BMP, row padding, orientation; no external libraries) to identify land adjacency of relevant front and friendly occupied positions, province terrain and an exposed single connector between clusters. Use `map/rivers.bmp` indexed 8-bit if available, report only nearby river pixels not confirmed crossing. Exclude impassable or missing data from confident path claims. Detect narrow neck or two occupied shoulders on a concave front as a candidate to inspect, not certain victory. Mark supply concerns separately. Cache only static game geography. For insufficient geometry provide concrete local checks. Use fractions only from known supply samples.

```python
def cut_size(edges, start, omit):
    seen, pending = set(), [start]
    while pending:
        p = pending.pop()
        if p != omit and p not in seen:
            seen.add(p)
            pending.extend(edges.get(p, set()) - seen)
    return len(seen)
```

- [ ] Test synthetic contiguous bottleneck vs broad shape, weak supply, enemy-field exclusion, multi-front selection, missing or invalid map, BMP padding, nearby river and terrain. Bound CPU and memory, no per-question full raster reload. Run `python3 -m pytest -q tests/test_front.py`, expect green. Review and commit `feat: 用本国战线与本机地图判断侧翼和补给风险`.

### Task 5: Privacy-preserving dialogue and 0.4.0 distribution

**Files:** `advisor/{facts,runtime,coach,__main__}.py`, `advisor/setup.html`, `tools/package_advisor.py`, `mod/ai_advisor/descriptor.mod`, `README.md`, `tests/{test_runtime,test_coach,test_distribution}.py`.

**Interfaces:** `read_country(tag,text) -> tuple[dict, Block | None]` validates exactly as `snapshot` and returns the summary and temporary unwrapped block, even for a valid detail-only country. `snapshot` returns the first element. Runtime owns all four desks. `Coach.compare(comparison, options, valid) -> str | None` returns only a listed action.

- [ ] Red `python3 -m pytest -q tests/test_runtime.py tests/test_coach.py tests/test_distribution.py` using mock transport and real runtime:

```python
def test_goal_never_shared(tmp_path):
    ctx = make(tmp_path, profile=True)
    ask(ctx, "这局我想发展装甲部队")
    ask(ctx, "下一步做什么")
    assert not ctx.sent and "燃料" in str(ctx.session.history[0][1])
    ask(ctx, "清空对话")
    ask(ctx, "我的目标")
    assert "装甲" not in str(ctx.session.history[0][1])
```

- [ ] Hook the new modules after privacy, alert, source and explicit lookup handling, before general chat. Keep 0.3 focus, battle and national answers working. Data-first: a single validated country read for local questions; never attach Block to facts, context, cache or transport. Clear selection on topic change except “出处”; reset all desks on new campaign, country, process, disconnect, clear. Bound comparison to known mode and supported status; recheck before sending and on completion. After slow model selection re-read for confirmation, compare to the current local decision and discard stale choices/rows. Restrict raw names and local reports to local paths including malformed cases, no fallback to normal chat on an exception.

```python
def anonymous(rows, prefix, allowed):
    return [dict({"ref": f"{prefix}{i}"}, **{
        key: value for key, value in row.items()
        if key in allowed and type(value) in (int, float) and 0 <= value <= 1e12
    }) for i, row in enumerate(rows[:3], 1)]
```

- [ ] Only predefined category, action, intent, permitted numbers/units and ephemeral refs; no raw question or other chat context in comparison, including retries. Model selects a single action code; reject malformed/unlisted data, fallback locally. Show names only in the local UI. Preserve previous 0.3 privacy checks and 4-line output. Test provider payloads, direct zero-call behaviour, subsequent ordinary chat, timestamp changes, removal, malformed selection and disabled authorization. Add natural Chinese examples and limitations, the 3+3 disclosure, fixed lookup topics, current vs unverified fields, no new map transmission. Version to 0.4.0, preserve native 0.2.0. Explicitly list the five new files in packaging and tests.
- [ ] Re-run focused command then review and commit `feat: 集成去名战备分析、本局目标与随军参谋 0.4.0 发行包`. Run `python3 -m advisor --check`, `python3 tools/package_advisor.py`, verify CRC/allowlist/source equality and `HOI_WINE=/tmp/hoi4-toolchain/wine-11.23-amd64/bin/wine WINEPREFIX=/tmp/hoi4-toolchain/prefix WINEDEBUG=-all python3 -m pytest -q -rs tests`. Verify new archive in a new isolated Windows temporary directory if reachable. No real game launch. Report exact evidence and missing live validation.
