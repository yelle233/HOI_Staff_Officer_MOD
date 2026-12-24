"""Local readers for the current country: divisions, templates, orders, production lines and stock. Nothing is kept."""

import math
import re
from collections import Counter
from dataclasses import dataclass

from .copilot.clausewitz import Block

CATEGORIES = {
    "infantry_equipment": "步兵装备",
    "artillery_equipment": "火炮",
    "support_equipment": "支援装备",
    "motorized_equipment": "摩托化步兵装备",
    "medium_tank_equipment": "中型坦克",
    "light_tank_equipment": "轻型坦克",
    "anti_tank_equipment": "反坦克炮",
    "anti_air_equipment": "防空炮",
    "truck_equipment": "卡车",
    "train_equipment": "火车",
}
RESOURCES = {"steel": "钢", "rubber": "橡胶", "oil": "石油", "aluminium": "铝", "tungsten": "钨",
             "chromium": "铬", "coal": "煤"}
FORMATIONS = {"infantry": "步兵营", "engineer": "工兵连", "artillery": "炮兵营", "anti_tank": "反坦克营",
              "anti_air": "防空营", "recon": "侦察营", "armor": "装甲营", "motorized": "摩托化营",
              "mechanized": "机械化营"}
SUPPORT = {"engineer": "工兵连", "artillery": "支援炮兵连", "logistics": "后勤连", "anti_air": "支援防空连",
           "recon": "侦察连", "signal": "通讯连", "military_police": "宪兵连"}
STANCE = {0: "谨慎", 1: "均衡", 2: "激进"}
LIMIT = 1e12


def active_efficiency(active, values):
    if type(active) is not int or not 0 < active <= len(values):
        return None
    slots = values[:active]
    if all(type(v) in (float, int) and 0 <= v <= 100 for v in slots):
        return round(sum(slots) / active, 1)
    return None


def _num(value, low=0):
    if type(value) in (int, float) and low <= value <= LIMIT and math.isfinite(value):
        return value
    return None


def _one(block, key):
    if not isinstance(block, Block):
        return None
    entries = [e for e in block.entries() if e.key == key]
    return entries[0].value if len(entries) == 1 and entries[0].operator == "=" else None


def _own(block, tag):
    return all(not block.values(k) or (tag and _one(block, k) == tag) for k in ("owner", "country"))


def _children(block, key, tag):
    """Child blocks under key. A child that names an owner or country other than the current tag is never read."""
    if not isinstance(block, Block):
        return []
    return [e.value for e in block.entries() if e.key == key and e.operator == "=" and isinstance(e.value, Block)
            and _own(e.value, tag)]


def _single(block, key, tag):
    found = _children(block, key, tag)
    return found[0] if len(found) == 1 else None


def _ref(value, tag=None):
    if type(value) is int and value >= 0:
        return None, value
    if isinstance(value, Block) and _own(value, tag):
        raw, kind = _one(value, "id"), _one(value, "type")
        if type(raw) is int and type(kind) is int and min(raw, kind) >= 0:
            return kind, raw
    return None


def identity(block, tag=None):
    return _ref(_one(block, "id"), tag)


def _formations(block, tag):
    if block is None:
        return None
    return Counter(e.key for e in block.entries() if e.key is not None and isinstance(e.value, Block)
                   and e.operator == "=" and all(not e.value.values(k) or (tag and _one(e.value, k) == tag)
                                                   for k in ("owner", "country")))


def _equipment(division, tag):
    holder = _single(division, "equipment", tag)
    result = {}
    for row in _children(holder, "equipment", tag):
        arch = _one(row, "archetype")
        if not isinstance(arch, str):
            continue
        if arch in result:
            result[arch] = (None, None)
            continue
        amount, required = _num(_one(row, "amount")), _num(_one(row, "required"))
        result[arch] = (amount, required if required is not None and required >= 1 else None)
    return result


def _templates(country, tag):
    holder = _single(country, "division_templates", tag)
    found = {}
    for raw in _children(holder, "division_template", tag):
        key = identity(raw, tag)
        if key is not None:
            found[key] = None if key in found else raw
    return found


@dataclass(frozen=True)
class Division:
    key: tuple
    name: str | None
    equipment: dict
    ratio: float | None
    supply_pct: float | None
    organisation: float | None
    template: str | None
    regiments: Counter | None
    support: Counter | None


def divisions(country, tag=None):
    """Divisions with a unique typed or direct identity, and how many were refused."""
    tag = tag or _one(country, "tag")
    units = _single(country, "units", tag)
    raw = _children(units, "division", tag)
    keys = Counter(identity(d, tag) for d in raw)
    templates = _templates(country, tag)
    result, refused = [], 0
    for division in raw:
        key = identity(division, tag)
        if key is None or keys[key] > 1:
            refused += 1
            continue
        name = _one(division, "name")
        have, cap = _num(_one(division, "army_current_supply_ratio")), _num(_one(division, "max_supply"))
        supply = round(have / cap * 100, 1) if have is not None and cap is not None and cap >= 1e-6 and have <= cap else None
        org = _num(_one(division, "organisation"))
        org = org if org is not None else _num(_one(division, "organization"))
        ratio = _num(_one(division, "equipment_ratio"))
        template_key = _ref(_one(division, "division_template_id"), tag)
        template = templates.get(template_key) if template_key is not None else None
        regiments = _formations(_single(division, "regiments", tag), tag)
        support = _formations(_single(division, "support", tag), tag)
        template_name = None
        if template is not None:
            name_value = _one(template, "name")
            template_name = name_value if isinstance(name_value, str) else None
            regiments = regiments if regiments is not None else _formations(_single(template, "regiments", tag), tag)
            support = support if support is not None else _formations(_single(template, "support", tag), tag)
        result.append(Division(key, name if isinstance(name, str) else None, _equipment(division, tag),
                               ratio if ratio is not None and ratio <= 1 else None, supply, org,
                               template_name, regiments, support))
    return result, refused


@dataclass(frozen=True)
class Order:
    name: str | None
    stance: str | None
    training: bool
    nonvirtual: int


def orders(country):
    """Exact typed unit -> the orders groups it belongs to. Several groups mean ambiguous membership."""
    tag = _one(country, "tag")
    holder = _single(country, "theatres", tag)
    result = {}
    for theatre in _children(holder, "theatre", tag):
        for group in _children(theatre, "orders_group", tag):
            name = _one(group, "name")
            instances = _children(group, "order_instance", tag)
            nonvirtual = sum(1 for inst in instances
                             if _one(inst, "virtual_order") != "yes" and not inst.values("virtual_creator"))
            order = Order(name if isinstance(name, str) else None, STANCE.get(_one(group, "execution_type")),
                          _one(group, "training") == "yes", nonvirtual)
            for member in _children(group, "member", tag):
                key = _ref(_one(member, "unit"), tag)
                if key is not None:
                    result.setdefault(key, []).append(order)
    return result


@dataclass(frozen=True)
class Stock:
    amount: float | None
    shortage: float | None
    net: float | None


def national(country, tag=None):
    """Archetype -> national stock. A record with its own identity is a variant, never national stock."""
    tag = tag or _one(country, "tag")
    production = _single(country, "production", tag)
    holder = _single(production, "equipments", tag)
    result = {}
    for row in _children(holder, "equipment", tag):
        arch = _one(row, "archetype")
        if not isinstance(arch, str) or row.values("id"):
            continue
        if arch in result:
            result[arch] = None
            continue
        result[arch] = Stock(_num(_one(row, "amount")), _num(_one(row, "shortage")), _num(_one(row, "net_daily"), -LIMIT))
    return result


def variants(country, tag=None):
    """Exact typed equipment variant -> amount. A repeated key is unknown."""
    tag = tag or _one(country, "tag")
    production = _single(country, "production", tag)
    holder = _single(production, "equipments", tag)
    result = {}
    for row in _children(holder, "equipment", tag):
        key = identity(row, tag)
        if key is None:
            continue
        result[key] = None if key in result else _num(_one(row, "amount"))
    return result


def line_variant(line, tag):
    return _ref(_one(line, "equipment_variant_index"), tag)


def _product_tokens(row, tag, *, naval=False):
    eq = _single(row, "equipment", tag)
    values = [_one(eq, "type"), _one(row, "type"), _one(row, "archetype")]
    if naval:
        ship = _single(row, "ship", tag)
        values.extend((_one(ship, "definition"), _one(ship, "type"), _one(row, "definition"), _one(row, "ship")))
    return {value for value in values if isinstance(value, str) and value}


def _product(known):
    """'' when no source labels the key, None when labels conflict; a bare family yields to its single numbered version."""
    if not known:
        return ""
    if len(known) == 1:
        return next(iter(known))
    numbered = [token for token in known if re.search(r"_\d+$", token)]
    bases = {re.sub(r"_\d+$", "", token) for token in known}
    return numbered[0] if len(known) == 2 and len(numbered) == 1 and len(bases) == 1 else None


def variant_types(country, tag):
    """Exact typed variant key -> equipment token, '' if unlabelled, None if the evidence conflicts."""
    tokens, stock, designs = {}, Counter(), Counter()

    def note(key, token):
        if key is not None:
            tokens.setdefault(key, set()).add(token)

    holder = _single(country, "equipments", tag)
    for entry in holder.entries() if holder is not None else []:
        if entry.key and entry.operator == "=" and isinstance(entry.value, Block) and _own(entry.value, tag):
            key = _ref(_one(entry.value, "id"), tag)
            designs[key] += 1
            note(key, entry.key)
    production = _single(country, "production", tag)
    for row in _children(_single(production, "equipments", tag), "equipment", tag):
        key = identity(row, tag)
        if key is not None:
            stock[key] += 1
            tokens.setdefault(key, set()).update(_product_tokens(row, tag))
    for block_key in ("military_lines", "naval_lines", "ship_refit_lines"):
        for line in _children(production, block_key, tag):
            key = line_variant(line, tag)
            if key is not None:
                tokens.setdefault(key, set()).update(
                    _product_tokens(line, tag, naval=block_key != "military_lines"))
    result = {}
    for key, values in tokens.items():
        known = {value for value in values if value}
        result[key] = None if stock[key] > 1 or designs[key] > 1 else _product(known)
    return result


def _resources(line, tag):
    pairs = {}
    for holder in _children(line, "resources", tag):
        for candidate in [holder] + _children_any(holder, tag):
            resource = _one(candidate, "resource")
            if resource in RESOURCES:
                pairs.setdefault(resource, set()).add(_num(_one(candidate, "need"), -LIMIT))
    return {res: (next(iter(values)) if len(values) == 1 else None) for res, values in pairs.items()}


def _children_any(block, tag):
    if not isinstance(block, Block):
        return []
    return [e.value for e in block.entries() if e.key is None and isinstance(e.value, Block)
            and all(not e.value.values(k) or (tag and _one(e.value, k) == tag) for k in ("owner", "country"))]


@dataclass(frozen=True)
class Line:
    number: int
    key: tuple | None
    archetype: str | None
    active: int | None
    requested: int | None
    efficiency: float | None
    resources: dict
    daily: float | None
    variant: tuple | None


def lines(country):
    tag = _one(country, "tag")
    production = _single(country, "production", tag)
    raw = _children(production, "military_lines", tag)
    keys = Counter(identity(line, tag) for line in raw)
    types = variant_types(country, tag)
    result = []
    for number, line in enumerate(raw, 1):
        key = identity(line, tag)
        if key is not None and keys[key] > 1:
            key = None
        variant = line_variant(line, tag)
        if variant in types and types[variant] is None:
            variant = None
        arch = _one(line, "archetype")
        if not isinstance(arch, str):
            eq_block = _single(line, "equipment", tag)
            eq_type = _one(eq_block, "type") if eq_block is not None else None
            eq_type = eq_type if isinstance(eq_type, str) else types.get(variant) or None
            if isinstance(eq_type, str):
                base = eq_type.rsplit("_", 1)[0] if eq_type.rsplit("_", 1)[-1].isdigit() else eq_type
                arch = base if base in CATEGORIES else eq_type
        active, requested = _one(line, "active_factories"), _one(line, "requested_factories")
        values = _single(line, "factory_efficiencies", tag)
        result.append(Line(
            number, key, arch if isinstance(arch, str) else None,
            active if type(active) is int and active >= 0 else None,
            requested if type(requested) is int and requested >= 0 else None,
            active_efficiency(active, values.bare() if values is not None else []),
            _resources(line, tag), _num(_one(line, "daily_output")), variant))
    return result
