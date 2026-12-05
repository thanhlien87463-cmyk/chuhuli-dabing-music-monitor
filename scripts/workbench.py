#!/usr/bin/env python3
"""Validate, archive, and render local hotspot workbench reports."""

import argparse
import base64
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from cabin import merge as merge_cabin, rank_key as cabin_rank_key, validate_entry as validate_cabin_entry


TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "workbench.html"
AI_TEMPLATE = TEMPLATE.with_name("ai-gallery.html")
TEMPLATE_MARKER = "__WORKBENCH_DATA__"
ARCHIVE_DIR = "日报归档"
THEME_FILE = "工作台风格.json"
TEMPLATE_FILE = "工作台模板.html"
OUTPUT_NAME = "热点监控工作台.html"
AI_OUTPUT = "AI热点资讯监视台.html"
BEIJING = ZoneInfo("Asia/Shanghai")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
METRIC_PATTERN = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?\s*(?:万|亿)?")
THEME_OPTIONS = {
    "preset": ("xiaowu", "paper"),
    "density": ("comfortable", "compact"),
    "layout": ("columns", "stacked"),
    "font": ("ink", "system"),
}


def object_at(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} 应为对象")
    return value


def list_at(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label} 应为列表")
    return value


def text_at(value, label, optional=False):
    if not isinstance(value, str) or (not optional and not value.strip()):
        raise ValueError(f"{label} 应为{'文本' if optional else '非空文本'}")
    return value


def positive_whole_at(value, label):
    if type(value) is not int or value < 1:
        raise ValueError(f"{label} 应为正整数")


def metric_at(value, label):
    if type(value) is int and value >= 0:
        return
    if isinstance(value, str) and METRIC_PATTERN.fullmatch(value.strip()):
        return
    raise ValueError(f"{label} 应为明确的互动数，例如 0、1,230 或 2.9 万")


def day_at(value, label):
    text_at(value, label)
    if not DATE_PATTERN.fullmatch(value):
        raise ValueError(f"{label} 应为 YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label} 不是有效日期") from exc


def timestamp_at(value, label):
    text_at(value, label)
    try:
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
        if parsed.utcoffset() is not None:
            return
    except ValueError:
        pass
    raise ValueError(f"{label} 应为带时区的时间，例如 2026-12-05T15:00:00+08:00")


def url_at(value, label):
    text_at(value, label)
    try:
        parts = urlsplit(value)
        if (
            value == value.strip()
            and not any(char.isspace() or ord(char) < 32 for char in value)
            and parts.scheme in {"http", "https"}
            and parts.hostname
            and parts.username is None
            and parts.password is None
        ):
            return
    except ValueError:
        pass
    raise ValueError(f"{label} 应为可点击的 http 或 https 网址")


def validate_music(music):
    music = object_at(music, "music")
    text_at(music.get("note"), "music.note", optional=True)
    groups = object_at(music.get("groups"), "music.groups")
    for key in ("multi", "rising", "bgm"):
        field = f"music.groups.{key}"
        for index, song in enumerate(list_at(groups.get(key), field), start=1):
            label = f"{field}[{index}]"
            song = object_at(song, label)
            for name in ("title", "artist", "summary", "action"):
                text_at(song.get(name), f"{label}.{name}")
            url_at(song.get("url"), f"{label}.url")
            if song.get("playback") not in ("verified", "earlier", "unchecked"):
                raise ValueError(f"{label}.playback 应为 verified、earlier 或 unchecked")
            ranks = list_at(song.get("ranks"), f"{label}.ranks")
            if not ranks:
                raise ValueError(f"{label}.ranks 需要至少一项榜位证据")
            for rank in ranks:
                rank = object_at(rank, f"{label}.ranks")
                text_at(rank.get("label"), f"{label}.ranks.label")
                positive_whole_at(rank.get("rank"), f"{label}.ranks.rank")
                url_at(rank.get("url"), f"{label}.ranks.url")

    for index, chart in enumerate(list_at(music.get("charts"), "music.charts"), start=1):
        label = f"music.charts[{index}]"
        chart = object_at(chart, label)
        text_at(chart.get("name"), f"{label}.name")
        url_at(chart.get("url"), f"{label}.url")
        timestamp_at(chart.get("captured_at"), f"{label}.captured_at")
        released = chart.get("released_at")
        if released is not None and released != "":
            if isinstance(released, str) and DATE_PATTERN.fullmatch(released):
                day_at(released, f"{label}.released_at")
            else:
                timestamp_at(released, f"{label}.released_at")
        for track in list_at(chart.get("tracks"), f"{label}.tracks"):
            track = object_at(track, f"{label}.tracks")
            positive_whole_at(track.get("rank"), f"{label}.tracks.rank")
            text_at(track.get("title"), f"{label}.tracks.title")
            for artist in list_at(track.get("artists"), f"{label}.tracks.artists"):
                text_at(artist, f"{label}.tracks.artists")


def validate_posts(section, kind):
    section = object_at(section, kind)
    text_at(section.get("note"), f"{kind}.note", optional=True)
    seen = set()
    for index, item in enumerate(list_at(section.get("items"), f"{kind}.items"), start=1):
        label = f"{kind}.items[{index}]"
        item = object_at(item, label)
        for key in ("title", "reason"):
            text_at(item.get(key), f"{label}.{key}")
        post_url = item.get("url")
        url_at(post_url, f"{label}.url")
        parts = urlsplit(post_url)
        post_key = (parts.hostname, parts.path.rstrip("/"))
        if post_key in seen:
            raise ValueError(f"{label}.url 与同栏另一条原帖重复")
        seen.add(post_key)
        for key in ("published_at", "checked_at"):
            timestamp_at(item.get(key), f"{label}.{key}")
        metric_at(item.get("likes"), f"{label}.likes")
        if kind == "topics":
            text_at(item.get("extra"), f"{label}.extra", optional=True)
        else:
            text_at(item.get("author"), f"{label}.author")
            for key in ("comments", "saves", "shares"):
                metric_at(item.get(key), f"{label}.{key}")
            if item.get("status") not in ("new", "reviewed"):
                raise ValueError(f"{label}.status 应为 new 或 reviewed")


def validate_daily(report):
    daily = object_at(report["daily"], "daily")
    day = date.fromisoformat(report["date"])

    def same_day(value):
        timestamp_at(value, "日内观测时间")
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(BEIJING)
        if stamp.date() != day:
            raise ValueError("当日变化不能使用其他日期的观测值")
        return stamp

    same_day(daily.get("as_of"))
    platforms = {"抖音", "汽水音乐", "网易云音乐"}
    for platform, board in object_at(daily.get("platforms"), "三平台热歌").items():
        if platform not in platforms:
            raise ValueError("热歌榜缺少已知平台")
        same_day(board.get("at"))
        url_at(board.get("url"), "平台榜链接")
        for track in list_at(board.get("rows"), "平台热歌"):
            text_at(track.get("title"), "歌名")
            text_at(track.get("artist"), "歌手")
            positive_whole_at(track.get("rank"), "榜位")
            url_at(track.get("url"), "曲目链接")
    for word in list_at(daily.get("words"), "当天热词"):
        if word.get("platform") not in platforms:
            raise ValueError("热词缺少已知平台")
        for key in ("word", "kind", "metric"):
            text_at(word.get(key), "热词 " + key)
        for key in ("url", "source"):
            url_at(word.get(key), "热词来源")
        same_day(word.get("at"))
    for rows in (list_at(daily.get("songs"), "当天升温曲目"), report["videos"]["items"]):
        if len(rows) > 10:
            raise ValueError("日榜每组最多 10 条")
        seen = set()
        for row in rows:
            name = text_at(row.get("song"), "曲名").strip().casefold()
            if name in seen:
                raise ValueError("日榜曲目重复")
            seen.add(name)
            url_at(row.get("url"), "原始来源")
            growth = object_at(row.get("growth"), "日内增长证据")
            if same_day(growth.get("start")) >= same_day(growth.get("end")):
                raise ValueError("后一次观测必须晚于基线")
            positive_whole_at(growth.get("delta"), "日内增量")
            if growth.get("unit") not in ("播放", "收藏", "榜位"):
                raise ValueError("日内变化缺少可识别的指标")
            if growth["unit"] in ("播放", "收藏") and growth.get("after", 0) - growth.get("before", 0) != growth["delta"]:
                raise ValueError("两次读数与增量不一致")


def validate_cabin(section):
    section = object_at(section, "热点音乐监视所（大冰的小屋）")
    day = day_at(section.get("date"), "小屋日期")
    timestamp_at(section.get("checked_at"), "小屋核对时间")
    for gid in list_at(section.get("watch_ids", []), "小屋作者复查入口"):
        if not isinstance(gid, str) or not re.fullmatch(r"[0-9]{16,20}", gid):
            raise ValueError("小屋作者复查入口需要有效的抖音作品编号")
    for key in ("pages_checked", "authors_checked", "failed", "search_hits", "supplied"):
        value = section.get(key)
        if type(value) is not int or value < 0:
            raise ValueError("小屋采集数量应为非负整数")
    seen = set()
    for entry in list_at(section.get("entries"), "小屋作品"):
        validate_cabin_entry(entry, day)
        if entry["id"] in seen:
            raise ValueError("小屋作品编号重复")
        seen.add(entry["id"])
    if section["entries"] != sorted(section["entries"], key=cabin_rank_key):
        raise ValueError("小屋作品应按公开点赞数降序排列")
    return section


def validate_report(report):
    report = object_at(report, "日报")
    day_at(report.get("date"), "date")
    timestamp_at(report.get("updated_at"), "updated_at")
    validate_music(report.get("music"))
    validate_posts(report.get("topics"), "topics")
    validate_posts(report.get("videos"), "videos")
    if "daily" in report:
        validate_daily(report)
    if "cabin" in report:
        if validate_cabin(report["cabin"])["date"] != report["date"]:
            raise ValueError("小屋日期与日报不一致")
    for source in list_at(report.get("sources"), "sources"):
        source = object_at(source, "sources")
        text_at(source.get("label"), "sources.label")
        url_at(source.get("url"), "sources.url")
    for note in list_at(report.get("notes"), "notes"):
        text_at(note, "notes")
    return report


def ai_window(report_day):
    return (
        datetime.combine(report_day - timedelta(days=1), time.min, BEIJING),
        datetime.combine(report_day, time(12), BEIJING),
    )


def validate_ai_report(report):
    report = object_at(report, "AI 日报")
    start, cutoff = ai_window(day_at(report.get("date"), "date"))
    timestamp_at(report.get("updated_at"), "updated_at")
    coverage = object_at(report.get("coverage"), "coverage")
    if coverage.get("status") not in {"complete", "partial", "unavailable"}:
        raise ValueError("coverage.status 缺少有效的采集状态")
    text_at(coverage.get("note"), "coverage.note")
    timestamp_at(coverage.get("checked_at"), "coverage.checked_at")
    seen = set()
    for index, row in enumerate(list_at(report.get("news"), "news"), 1):
        label = f"news[{index}]"
        row = object_at(row, label)
        for key in ("title", "source", "category"):
            text_at(row.get(key), f"{label}.{key}", optional=(key == "category"))
        url_at(row.get("url"), f"{label}.url")
        timestamp_at(row.get("published_at"), f"{label}.published_at")
        if not start <= datetime.fromisoformat(row["published_at"].replace("Z", "+00:00")) < cutoff:
            raise ValueError(f"{label} 超出该期资讯时间窗")
        if row["url"] in seen or type(row.get("selected")) is not bool:
            raise ValueError(f"{label} 链接重复或缺少精选标记")
        seen.add(row["url"])
    services = set()
    for index, monitor in enumerate(list_at(report.get("resets"), "resets"), 1):
        label = f"resets[{index}]"
        monitor = object_at(monitor, label)
        service = text_at(monitor.get("service"), f"{label}.service")
        if service in services or monitor.get("status") not in {"checked", "unavailable"}:
            raise ValueError(f"{label} 平台重复或缺少核对状态")
        services.add(service)
        text_at(monitor.get("notice"), f"{label}.notice")
        timestamp_at(monitor.get("checked_at"), f"{label}.checked_at")
        url_at(monitor.get("url"), f"{label}.url")
        for event in list_at(monitor.get("events"), f"{label}.events"):
            event = object_at(event, f"{label}.events")
            if event.get("kind") not in {"reset", "card"} or event.get("status") not in {"confirmed", "announced", "estimated"}:
                raise ValueError(f"{label} 事件类型或确认状态无效")
            for key in ("scope", "summary"):
                text_at(event.get(key), f"{label}.{key}")
            for key in ("announced_at", "effective_at", "expires_at"):
                if event.get(key):
                    timestamp_at(event[key], f"{label}.{key}")
            for key in ("original_url", "claim_url"):
                if event.get(key):
                    url_at(event[key], f"{label}.{key}")
    for source in list_at(report.get("sources"), "sources"):
        source = object_at(source, "sources")
        text_at(source.get("label"), "sources.label")
        url_at(source.get("url"), "sources.url")
    return report


def merge_ai_report(previous, incoming):
    if previous is None:
        return incoming
    news = {row["url"]: row for row in previous["news"]}
    news.update((row["url"], row) for row in incoming["news"])
    incoming["news"] = sorted(news.values(), key=lambda row: row["published_at"], reverse=True)
    old_monitors = {row["service"]: row for row in previous["resets"]}
    for monitor in incoming["resets"]:
        old = old_monitors.pop(monitor["service"], None)
        if old and monitor["status"] == "unavailable":
            monitor["events"] = old["events"]
            monitor["notice"] += f"。保留 {old['checked_at'][:16].replace('T', ' ')} 核对的记录"
            monitor["checked_at"] = old["checked_at"]
    incoming["resets"].extend(old_monitors.values())
    old_coverage = previous["coverage"]
    current = incoming["coverage"]
    if current["status"] != "complete" and old_coverage["status"] == "complete":
        incoming["coverage"] = dict(old_coverage, note=old_coverage["note"] + "。本次补查未完整，保留已归档资讯")
    return incoming


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 字段重复（{key}）")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"JSON 包含无效数值（{value}）")


def load_json(path):
    try:
        return json.loads(
            path.read_text(encoding="utf-8-sig"),
            object_pairs_hook=unique_fields,
            parse_constant=invalid_constant,
        )
    except (UnicodeError, ValueError) as exc:
        raise ValueError(f"{path.name} 读取失败（{exc}）") from exc


def read_report(path, validator=validate_report):
    try:
        return validator(load_json(path))
    except ValueError as exc:
        raise ValueError(f"{path.name} 的日报校验失败（{exc}）") from exc


def load_archive(path, validator=validate_report):
    if path.is_symlink():
        raise ValueError(f"{path.name} 应为工作区内的普通目录")
    reports = {}
    if not path.exists():
        return reports
    for file in sorted(path.iterdir()):
        if file.suffix != ".json" or not DATE_PATTERN.fullmatch(file.stem):
            continue
        if file.is_symlink() or not file.is_file():
            raise ValueError(f"{file.name} 应为工作区内的普通文件")
        report = read_report(file, validator)
        if report["date"] != file.stem:
            raise ValueError(f"{file.name} 与日报中的 date 不一致")
        reports[report["date"]] = report
    return reports


def load_theme(path):
    if path.is_symlink():
        raise ValueError(f"{path.name} 应为工作区内的普通文件")
    configured = object_at(load_json(path), path.name) if path.exists() else {}
    unknown = configured.keys() - THEME_OPTIONS.keys() - {"accent"}
    if unknown:
        raise ValueError(f"{path.name} 包含未知字段（{', '.join(sorted(unknown))}）")

    theme = {}
    for key, options in THEME_OPTIONS.items():
        value = configured.get(key, options[0])
        if value not in options:
            raise ValueError(f"风格字段 {key} 请选择 {' 或 '.join(options)}")
        theme[key] = value
    accent = configured.get("accent")
    if accent:
        if not isinstance(accent, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
            raise ValueError("accent 应为 #RRGGBB，例如 #FFC200")
        theme["accent"] = accent
    elif accent not in (None, ""):
        raise ValueError("accent 留空即可使用当前预设的颜色")
    return theme


def report_html(reports, theme, template_path, ai=False):
    template = template_path.read_text(encoding="utf-8-sig")
    if template.count(TEMPLATE_MARKER) != 1:
        raise ValueError(f"{template_path.name} 需要恰好一个日报数据入口")
    for cover in ("charts", "rising", "requests", "covers", "cabin", "cabin-logo"):
        filename = f"{cover}.jpg"
        reference = f'url("{filename}")'
        if ai:
            template = template.replace(reference, "none")
        elif reference in template:
            asset = template_path.parent / filename
            if not asset.is_file():
                asset = TEMPLATE.parent / filename
            encoded = base64.b64encode(asset.read_bytes()).decode("ascii")
            template = template.replace(reference, f'url("data:image/jpeg;base64,{encoded}")')
    data = {
        "reports": [reports[key] for key in sorted(reports, reverse=True)],
        "theme": theme,
    }
    if ai:
        data["edition"] = "ai"
        template = template.replace("弹唱热报 · 音乐热点监控", "AI 热点资讯监视台")
        for cover in ("ai-reset", "ai-today", "ai-yesterday"):
            filename = f"{cover}.jpg"
            reference = f'src="{filename}"'
            if reference not in template:
                continue
            asset = template_path.parent / filename
            if not asset.is_file():
                asset = AI_TEMPLATE.parent / filename
            encoded = base64.b64encode(asset.read_bytes()).decode("ascii")
            template = template.replace(reference, f'src="data:image/jpeg;base64,{encoded}"')
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    safe_payload = (
        payload.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return template.replace(TEMPLATE_MARKER, safe_payload)


def json_file(data):
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


@contextmanager
def workspace_lock(workspace):
    lock_path = workspace / ".music-hotspot-workbench.lock"
    if lock_path.is_symlink():
        raise ValueError(f"{lock_path.name} 应为工作区内的普通文件")
    with lock_path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def stage_bytes(path, content, temporary):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        staged = Path(stream.name)
        temporary.append(staged)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    return staged


def commit(changes):
    """Stage every file first and restore any earlier writes if a later rename fails."""
    temporary = []
    staged = []
    replaced = []
    try:
        for path, content in changes:
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError(f"{path.name} 应为工作区内的普通文件")
            backup = stage_bytes(path, path.read_bytes(), temporary) if path.exists() else None
            staged.append((path, stage_bytes(path, content.encode("utf-8"), temporary), backup))
        for path, fresh, backup in staged:
            os.replace(fresh, path)
            replaced.append((path, backup))
    except BaseException:
        for path, backup in reversed(replaced):
            if backup is not None:
                os.replace(backup, path)
            else:
                path.unlink(missing_ok=True)
        raise
    finally:
        for path in temporary:
            path.unlink(missing_ok=True)


def dashboard_name(value):
    if (
        not value.lower().endswith(".html")
        or not value[:-5].strip()
        or any(char in value for char in '/\\<>:"|?*')
        or any(ord(char) < 32 for char in value)
    ):
        raise argparse.ArgumentTypeError("请填工作区内的 .html 文件名")
    return value


def parser():
    cli = argparse.ArgumentParser(description="管理本地音乐热点日报和工作台")
    commands = cli.add_subparsers(dest="command", required=True)
    for name, purpose in (
        ("publish", "归档日报并更新工作台"),
        ("rebuild", "用已归档日报重新生成工作台"),
        ("list", "查看已归档日期"),
    ):
        command = commands.add_parser(name, help=purpose)
        command.add_argument("--workspace", required=True, type=Path, help="学员自己的工作区目录")
        command.add_argument("--ai", action="store_true", help="使用 AI 热点资讯日报")
        if name in ("publish", "rebuild"):
            command.add_argument("--output-name", type=dashboard_name)
            command.add_argument("--template", type=Path, help=f"可选的 HTML 模板，默认先读取工作区的 {TEMPLATE_FILE}")
        if name == "publish":
            command.add_argument("--input", type=Path, help="当日核验后的日报 JSON")
            command.add_argument("--cabin", type=Path, help="合入独立采集的热点音乐监视所（大冰的小屋），可单独更新已有日报")
    validation = commands.add_parser("validate", help="检查日报格式")
    validation.add_argument("--input", required=True, type=Path, help="待检查的日报 JSON")
    validation.add_argument("--ai", action="store_true", help="使用 AI 热点资讯日报")
    return cli


def run(args):
    validator = validate_ai_report if args.ai else validate_report
    incoming = read_report(args.input, validator) if getattr(args, "input", None) else None
    cabin = None
    if args.command == "publish":
        if args.cabin:
            if args.ai:
                raise ValueError("热点音乐监视所（大冰的小屋）属于音乐日报")
            cabin = validate_cabin(load_json(args.cabin))
            if incoming and cabin["date"] != incoming["date"]:
                raise ValueError("小屋日期与日报不一致")
        if incoming is None and cabin is None:
            raise ValueError("发布时需要日报或小屋采集文件")
    if args.command == "validate":
        print(f"{incoming['date']} 日报格式通过检查")
        return

    workspace = args.workspace.expanduser().resolve()
    archive = workspace / ARCHIVE_DIR
    if archive.is_symlink():
        raise ValueError(f"{archive.name} 应为工作区内的普通目录")
    if args.ai:
        archive /= "AI热点"
    if args.command == "list":
        print("\n".join(sorted(load_archive(archive, validator), reverse=True)))
        return

    if args.command == "publish":
        workspace.mkdir(parents=True, exist_ok=True)
    if not workspace.is_dir():
        raise ValueError("工作区目录不存在，请先发布一份日报")

    with workspace_lock(workspace):
        reports = load_archive(archive, validator)
        theme_path = workspace / THEME_FILE
        theme = load_theme(theme_path)
        changes = []
        if cabin and incoming is None:
            if cabin["date"] not in reports:
                raise ValueError("首次发布这一天时请同时提供音乐日报 --input")
            incoming = dict(reports[cabin["date"]])
        if incoming is not None:
            incoming_day = incoming["date"]
            if args.ai:
                incoming = merge_ai_report(reports.get(incoming_day), incoming)
            else:
                previous = reports.get(incoming_day, {}).get("cabin")
                combined = merge_cabin(merge_cabin(previous, incoming.get("cabin")), cabin)
                if combined:
                    incoming["cabin"] = combined
            reports[incoming_day] = incoming
            changes.append((archive / f"{incoming_day}.json", json_file(incoming)))
        if not reports:
            raise ValueError("该工作区还没有可生成的日报，请先发布一份")
        dashboard = workspace / (args.output_name or (AI_OUTPUT if args.ai else OUTPUT_NAME))
        workspace_template = workspace / TEMPLATE_FILE
        template_path = args.template.expanduser() if args.template else workspace_template
        if args.template is None and (args.ai or not workspace_template.exists()):
            template_path = AI_TEMPLATE if args.ai else TEMPLATE
        page = report_html(reports, theme, template_path, ai=args.ai)
        if not theme_path.exists():
            changes.append((theme_path, json_file(theme)))
        changes.append((dashboard, page))
        archive.mkdir(parents=True, exist_ok=True)
        commit(changes)
    print(dashboard)


def main():
    args = parser().parse_args()
    try:
        run(args)
    except (OSError, ValueError) as exc:
        print(f"未能完成。{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
