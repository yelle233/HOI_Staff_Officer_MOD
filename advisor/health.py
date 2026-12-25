"""Desktop traffic-light health check, Paradox playset self-check, and Ironman detection."""

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .transport import loopback

_IRONMAN_RE = re.compile(r"\bironman\s*=\s*([01]|yes|no)\b", re.I)
_LAMP_ICON = {"green": "● 绿灯", "yellow": "▲ 黄灯", "red": "✖ 红灯"}


@dataclass(frozen=True)
class CheckItem:
    key: str
    level: str  # "green" | "yellow" | "red"
    label: str
    detail: str
    hint: str = ""


def _read_dlc_load(user_dir: Path) -> tuple[bool, bool]:
    """Return (file_exists, advisor_enabled) from dlc_load.json."""
    path = user_dir / "dlc_load.json"
    if not path.is_file():
        return False, False
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return False, False
    mods = data.get("enabled_mods") if isinstance(data, dict) else None
    if not isinstance(mods, list):
        return True, False
    enabled = any(
        isinstance(m, str) and m.replace("\\", "/").strip().lower().endswith("ai_advisor.mod")
        for m in mods
    )
    return True, enabled


def _read_sqlite_playset(user_dir: Path) -> tuple[bool, str, bool]:
    """Read active Paradox Launcher v2 playset strictly read-only. Returns (found, playset_name, advisor_enabled)."""
    db = user_dir / "launcher-v2.sqlite"
    if not db.is_file():
        return False, "", False
    con = None
    try:
        uri = db.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=1.0)
        cur = con.cursor()
        row = cur.execute("SELECT id, name FROM playsets WHERE isActive = 1 LIMIT 1").fetchone()
        if not row:
            return False, "", False
        pid, pname = row[0], str(row[1] or "当前播放集")
        rows = cur.execute(
            """
            SELECT m.gameRegistryId, m.dirPath, m.displayName, pm.enabled
            FROM playsets_mods pm
            JOIN mods m ON m.id = pm.modId
            WHERE pm.playsetId = ?
            """,
            (pid,),
        ).fetchall()
        for reg_id, dir_path, disp_name, enabled in rows:
            blob = " ".join(str(x or "") for x in (reg_id, dir_path, disp_name)).lower().replace("\\", "/")
            if "ai_advisor.mod" in blob or "ai_advisor" in blob or "随军参谋" in blob:
                return True, pname, bool(enabled)
        return True, pname, False
    except (OSError, sqlite3.Error, ValueError):
        return False, "", False
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def check_playset(user_dir: Path | None) -> CheckItem:
    """Verify whether Staff Officer mod is enabled in Paradox Launcher playset / dlc_load.json."""
    if user_dir is None or not Path(user_dir).is_dir():
        return CheckItem(
            "playset", "yellow", "播放集",
            "未找到 Paradox 用户目录，请先启动一次游戏或启动器",
            "启动器路径通常在 文档\\Paradox Interactive\\Hearts of Iron IV",
        )
    u = Path(user_dir)
    db_found, playset_name, db_enabled = _read_sqlite_playset(u)
    dlc_found, dlc_enabled = _read_dlc_load(u)

    if db_enabled or dlc_enabled:
        where = f"播放集「{playset_name}」" if db_enabled and playset_name else "dlc_load.json"
        return CheckItem(
            "playset", "green", "播放集",
            f"已在{where}中启用「随军参谋」",
        )
    if db_found:
        return CheckItem(
            "playset", "red", "播放集",
            f"当前播放集「{playset_name}」未启用「随军参谋」",
            "请打开 Paradox 启动器 → 播放集 → 勾选启用「随军参谋（Staff Officer）」",
        )
    if dlc_found:
        return CheckItem(
            "playset", "red", "播放集",
            "dlc_load.json 中未勾选「随军参谋」",
            "请打开 Paradox 启动器 → 播放集 → 勾选启用「随军参谋（Staff Officer）」",
        )
    return CheckItem(
        "playset", "yellow", "播放集",
        "未检测到启动器播放集记录",
        "安装模组后请打开 Paradox 启动器，在播放集中勾选「随军参谋」",
    )


def ironman_enabled(user_dir: Path | None) -> bool | None:
    """Return True if last gameplaysettings.txt had ironman enabled, False if disabled, None if unknown."""
    if user_dir is None:
        return None
    path = Path(user_dir) / "gameplaysettings.txt"
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _IRONMAN_RE.search(text)
    if not match:
        return None
    return match.group(1).lower() in ("1", "yes")


def check_ironman(user_dir: Path | None) -> CheckItem:
    state = ironman_enabled(user_dir)
    if state is False:
        return CheckItem("ironman", "green", "铁人模式", "上次开局为非铁人模式，面板可正常显示")
    if state is True:
        return CheckItem(
            "ironman", "red", "铁人模式",
            "检测到铁人模式已开启！铁人下面板会自动隐藏",
            "开新测试局时请取消勾选「铁人模式」",
        )
    return CheckItem(
        "ironman", "yellow", "铁人模式",
        "未检测到开局记录，开新局请确认关闭铁人模式",
    )


def check_install_item(installation) -> CheckItem:
    action = getattr(installation, "action", "blocked")
    detail = getattr(installation, "detail", "状态未知")
    if action == "start":
        return CheckItem("install", "green", "插件模组", detail or "已安装最新版本")
    if action in ("install", "update"):
        hint = "请点击上方「安装参谋」或「更新参谋」"
        return CheckItem("install", "yellow", "插件模组", detail or "需要安装或更新", hint)
    return CheckItem("install", "red", "插件模组", detail or "未就绪", "请点击「选择游戏目录」或查看冲突提示")


def check_model_item(active, unreadable: bool, *, store=None) -> CheckItem:
    if unreadable:
        return CheckItem("model", "red", "AI 模型", "设置文件无法读取，已退回离线", "请到「模型设置」重新保存配置")
    if active is None:
        return CheckItem(
            "model", "yellow", "AI 模型",
            "离线模式（本机规则/开局陪跑/抄作业可用）",
            "如需 AI 对话分析，请切到「模型设置」填写密钥",
        )
    is_local = False
    try:
        is_local = loopback(urlsplit(active.endpoint).hostname or "")
    except ValueError:
        is_local = False
    if not is_local and store is not None:
        try:
            key = store.key(active)
        except Exception:
            key = ""
        if not key:
            return CheckItem("model", "red", "AI 模型", f"{active.model} 缺少可用 API 密钥", "请在「模型设置」补填密钥并保存")
    return CheckItem("model", "green", "AI 模型", f"已启用 {active.model}" + ("（本机）" if is_local else ""))


def run_health_check(base, user_dir, game_dir, installation, active, unreadable,
                     *, store=None, running: bool = False, panel_size: str = "standard") -> dict:
    """Run all 4 traffic-light health checks and compute a summary verdict."""
    items = [
        check_install_item(installation),
        check_playset(user_dir),
        check_ironman(user_dir),
        check_model_item(active, unreadable, store=store),
    ]
    counts = {"green": 0, "yellow": 0, "red": 0}
    for item in items:
        counts[item.level] = counts.get(item.level, 0) + 1
    if counts["red"] > 0:
        verdict = "请先处理红灯项"
    elif counts["yellow"] > 0:
        verdict = "基础可用，建议看黄灯提示"
    else:
        verdict = "全部就绪，可以启动游戏！"
    summary = f"开局体检：{counts['green']}绿 {counts['yellow']}黄 {counts['red']}红 · {verdict}"
    return {
        "items": items,
        "counts": counts,
        "summary": summary,
        "running": running,
        "panel_size": panel_size,
    }


def format_cli_report(report: dict) -> str:
    """Format a health check report for terminal output (--health)."""
    lines = [report["summary"], "-" * 48]
    for item in report["items"]:
        badge = _LAMP_ICON.get(item.level, item.level)
        lines.append(f"{badge}  [{item.label}] {item.detail}")
        if item.hint:
            lines.append(f"        建议：{item.hint}")
    return "\n".join(lines)
