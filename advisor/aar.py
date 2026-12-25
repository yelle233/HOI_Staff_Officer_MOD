"""Campaign recorder and sanitized post-game AAR Markdown exporter."""

import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from .answer import clean, private_text

_HOI_MARKUP = re.compile(r"§[A-Za-z0-9!]|£[A-Za-z0-9_]+\s?|@[A-Z0-9]{3}\s?")
_METRIC_ROWS = (
    ("divisions", "师数", ""),
    ("active_mil", "在用军工", "厂"),
    ("active_docks", "在用船坞", "坞"),
    ("equipment_deficit", "装备缺口", ""),
    ("fuel_pct", "燃料储备", "%"),
    ("stability_pct", "稳定度", "%"),
    ("war_support_pct", "战争支持度", "%"),
    ("political_power", "政治点", ""),
    ("completed_focus_count", "已完成国策", "个"),
)


def _strip_hoi(text: str) -> str:
    return _HOI_MARKUP.sub("", text or "").strip()


def _sanitize_text(text: str, secret_key: str = "") -> str:
    if not isinstance(text, str):
        return ""
    stripped = _strip_hoi(text)
    if secret_key and secret_key in stripped:
        return "[已隐藏敏感内容]"
    if private_text(stripped):
        return "[已隐藏路径或凭据]"
    return clean(stripped)


def _extract_metrics(facts: dict) -> dict:
    snap = {}
    for key, _, _ in _METRIC_ROWS:
        v = facts.get(key)
        if type(v) in (int, float):
            snap[key] = v
    if "completed_focus_count" not in snap and isinstance(facts.get("completed"), list):
        snap["completed_focus_count"] = len(facts["completed"])
    return snap


def _fmt_val(value, unit: str) -> str:
    if value is None:
        return "—"
    if type(value) is float and value.is_integer():
        value = int(value)
    return f"{value}{unit}"


class CampaignRecorder:
    """In-memory recorder for one campaign session. Cleared on new game, country switch, or reset."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.tag = None
        self.country_name = ""
        self.start_date = ""
        self.last_date = ""
        self.at_war = False
        self.route = ""
        self.start_snapshot = {}
        self.latest_snapshot = {}
        self.milestones = []
        self.alerts_seen = []
        self.rounds = []

    def has_data(self) -> bool:
        return bool(self.tag or self.start_snapshot or self.latest_snapshot or self.rounds or self.alerts_seen)

    def observe(self, tag: str | None, country_name: str, facts: dict,
                *, alerts=(), route: str | None = None):
        if not facts and not tag:
            return
        if tag and self.tag and tag != self.tag:
            self.reset()
        if tag:
            self.tag = tag
        if country_name:
            self.country_name = _sanitize_text(country_name)
        if route:
            self.route = _sanitize_text(route)[:32]

        gdate = facts.get("game_date") or ""
        if not gdate and type(facts.get("game_year")) in (int, float):
            gdate = f"{int(facts['game_year'])}"
        if gdate:
            if not self.start_date:
                self.start_date = gdate
            prev_year = self.last_date[:4] if len(self.last_date) >= 4 else ""
            cur_year = gdate[:4] if len(gdate) >= 4 else ""
            if prev_year and cur_year and cur_year != prev_year:
                self._add_milestone(f"{gdate} 进入 {cur_year} 年")
            self.last_date = gdate

        if facts.get("at_war") is True and not self.at_war:
            self.at_war = True
            self._add_milestone(f"{gdate or '对局中'} 进入全面交战状态")

        snap = _extract_metrics(facts)
        if snap:
            if not self.start_snapshot:
                self.start_snapshot = dict(snap)
            self.latest_snapshot.update(snap)

        for alert in alerts or ():
            body = alert[1] if isinstance(alert, tuple) and len(alert) == 2 else alert
            cleaned = _sanitize_text(str(body))
            if cleaned and cleaned not in self.alerts_seen:
                self.alerts_seen.append(cleaned)
                if len(self.alerts_seen) > 30:
                    del self.alerts_seen[0]

    def _add_milestone(self, text: str):
        cleaned = _sanitize_text(text)
        if cleaned and cleaned not in self.milestones:
            self.milestones.append(cleaned)
            if len(self.milestones) > 24:
                del self.milestones[0]

    def record_round(self, question: str, rendered_lines, *, game_date: str | None = None,
                     secret_key: str = ""):
        q = _sanitize_text(question, secret_key=secret_key)
        if not q:
            return
        lines = []
        for raw in rendered_lines or ():
            text = _strip_hoi(raw) if isinstance(raw, str) else ""
            if not text or text.startswith("——"):
                continue
            if secret_key and secret_key in text:
                lines.append("[已隐藏敏感内容]")
            elif re.search(r"sk-[a-z0-9_./+=-]{8,}|(?:password|passwd|api[\s_-]*key|token|密钥|密码)\s*[:=]", text, re.I):
                lines.append("[已隐藏凭据]")
            elif re.search(r"(?<![a-z])[a-z]:[\\/]|\\\\|/(?:home|users)/|~/", text, re.I):
                lines.append("[已隐藏本地路径]")
            else:
                lines.append(clean(text))
        stamp = game_date or self.last_date or ""
        self.rounds.append((stamp, q, lines))
        if len(self.rounds) > 60:
            del self.rounds[0]

    def render_markdown(self, *, leaks=(), checklist=(), opener_summary: str = "") -> str:
        title_country = self.country_name or self.tag or "未知国家"
        if self.country_name and self.tag and self.tag not in self.country_name:
            title_country = f"{self.country_name} ({self.tag})"
        span = (
            f"{self.start_date} → {self.last_date}"
            if self.start_date and self.last_date and self.start_date != self.last_date
            else (self.last_date or self.start_date or "未记录")
        )
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

        parts = [
            f"# 随军参谋战后复盘报告 · {title_country}",
            "",
            f"- 导出时间：{now_str}",
            f"- 对局时间跨度：{span}",
            f"- 交战状态：{'交战中' if self.at_war else '和平/未记录'}",
            f"- 记录路线：{self.route or '未设定'}",
            f"- 问答轮次：{len(self.rounds)} 轮",
            "",
            "## 一、国力变化对比",
            "",
            "| 指标 | 开局/首次记录 | 最新记录 | 变化 |",
            "| --- | --- | --- | --- |",
        ]
        for key, label, unit in _METRIC_ROWS:
            s_val = self.start_snapshot.get(key)
            e_val = self.latest_snapshot.get(key)
            if s_val is not None and e_val is not None:
                delta = e_val - s_val
                if type(delta) is float:
                    delta = round(delta, 1)
                    if delta.is_integer():
                        delta = int(delta)
                diff = f"{delta:+}{unit}" if delta != 0 else "0"
            else:
                diff = "—"
            parts.append(f"| {label} | {_fmt_val(s_val, unit)} | {_fmt_val(e_val, unit)} | {diff} |")

        parts.extend(["", "## 二、阶段清单与改进建议", ""])
        if opener_summary:
            parts.append(f"- {_sanitize_text(opener_summary)}")
        for item in checklist or ():
            parts.append(f"- {_sanitize_text(str(item))}")
        for leak in leaks or ():
            parts.append(f"- 待改进：{_sanitize_text(str(leak))}")
        if not opener_summary and not checklist and not leaks:
            parts.append("- 暂无额外改进项记录。")

        parts.extend(["", "## 三、关键节点与提醒记录", ""])
        if self.milestones:
            for ms in self.milestones:
                parts.append(f"- [节点] {ms}")
        if self.alerts_seen:
            for al in self.alerts_seen:
                parts.append(f"- [提醒] {al}")
        if not self.milestones and not self.alerts_seen:
            parts.append("- 暂无节点或紧急提醒记录。")

        parts.extend(["", "## 四、问答记录（已脱敏）", ""])
        if self.rounds:
            for idx, (stamp, q, lines) in enumerate(self.rounds, 1):
                head = f"### 第 {idx} 轮" + (f"（{stamp}）" if stamp else "")
                parts.append(head)
                parts.append(f"**你**：{q}")
                parts.append("")
                for line in lines:
                    parts.append(f"- {line}")
                parts.append("")
        else:
            parts.append("暂无问答记录。")
        parts.append("---")
        parts.append("*由随军参谋（Staff Officer）本地生成，不含 API 密钥与本地隐私路径。*")
        return "\n".join(parts) + "\n"


def fallback_markdown_from_chat(chat_text: str) -> str:
    """Build a valid Markdown AAR from the desktop chat history string when no recorder exists."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    safe_body = _sanitize_text(chat_text).replace("\r\n", "\n") if chat_text else "暂无对话记录。"
    return "\n".join([
        "# 随军参谋战后复盘报告",
        "",
        f"- 导出时间：{now_str}",
        "- 说明：来自桌面端已同步对话记录（已脱敏）。",
        "",
        "## 对话摘录",
        "",
        safe_body,
        "",
        "---",
        "*由随军参谋（Staff Officer）本地生成，不含 API 密钥与本地隐私路径。*",
        "",
    ])


def default_export_dir(documents: Path | None = None) -> Path:
    if documents is None:
        try:
            import modinstall
            documents = modinstall.documents_dir()
        except Exception:
            documents = Path.home() / "Documents"
    return Path(documents) / "HOI4StaffOfficer_Reports"


def export_markdown(markdown_text: str, *, tag: str | None = None,
                    out_dir: Path | None = None, now: datetime | None = None) -> Path:
    """Atomically write an AAR Markdown report to disk and return its path."""
    target_dir = Path(out_dir) if out_dir is not None else default_export_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_tag = re.sub(r"[^A-Z0-9]", "", (tag or "AAR").upper())[:8] or "AAR"
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    dest = target_dir / f"AAR_{safe_tag}_{stamp}.md"
    data = markdown_text.encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=target_dir, delete=False, suffix=".tmp") as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)
    try:
        os.replace(tmp_path, dest)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest
