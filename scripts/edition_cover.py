"""Render the selected archived headline as a shareable issue cover."""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from workbench import read_report


SECTIONS = {
    "multi": ("多榜热歌", "charts"),
    "rising": ("飙升新声", "rising"),
    "bgm": ("配乐 BGM", "rising"),
    "topics": ("热词与话题", "requests"),
    "words": ("热词与话题", "requests"),
    "daily": ("当天升温曲目", "rising"),
    "videos": ("弹唱现场", "covers"),
    "cabin": ("热点音乐监视所（大冰的小屋）", "cabin"),
}
GALLERY = Path(__file__).resolve().parents[1] / "assets"
FONT = next((str(path) for path in map(Path, (
    "/System/Library/Fonts/Hiragino Sans GB.ttc", "C:/Windows/Fonts/msyh.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)) if path.is_file()), "NotoSansCJK-Regular.ttc")
BOLD_INDEX = 2 if FONT.endswith("Hiragino Sans GB.ttc") else 0


def fit_lines(draw, text, width, max_lines, size, bold=False):
    font = ImageFont.truetype(FONT, size, index=BOLD_INDEX if bold else 0)
    lines, word = [], ""
    for char in text:
        if word and draw.textlength(word + char, font=font) > width:
            lines.append(word.rstrip())
            word = ""
        word += char
    if word:
        lines.append(word.strip())
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return font, lines


def create_cover(report, section, position, output):
    caption, photo = SECTIONS[section]
    is_music = section in report["music"]["groups"]
    if section in ("daily", "words"):
        key = "songs" if section == "daily" else "words"
        entries = report.get("daily", {}).get(key, [])
    elif section == "cabin":
        entries = report.get("cabin", {}).get("entries", [])[:10]
    else:
        entries = report["music"]["groups"][section] if is_music else report[section]["items"]
    if not 1 <= position <= len(entries):
        raise ValueError(f"{caption}有 {len(entries)} 条入选记录，无法取第 {position} 条")
    lead = entries[position - 1]
    updated_at = report["cabin"]["checked_at"] if section == "cabin" else report["updated_at"]
    moment = datetime.fromisoformat(updated_at.replace("Z", "+00:00")).astimezone(
        timezone(timedelta(hours=8))
    )
    edition = "早报" if moment.hour < 12 else "晚报" if moment.hour >= 18 else "日间版"
    headline = lead.get("title") or lead.get("song") or lead.get("word")
    if section == "daily":
        evidence = [lead["detail"], lead["growth"]["start"][11:19] + "–" + lead["growth"]["end"][11:19]]
        byline = lead["artist"] + " · " + lead["platform"]
    elif section == "words":
        evidence = [lead["metric"]]
        byline = lead["platform"] + " · " + lead["kind"]
    elif section == "cabin":
        evidence = [f"公开点赞 {lead['likes']:,} · 当日已核作品第 {position} 名"]
        byline = lead["author"] + " · 抖音"
    elif is_music:
        evidence = [f"{rank['label']}  #{rank['rank']}" for rank in lead["ranks"][:2]]
        byline = lead["artist"]
    else:
        evidence = [lead["reason"]]
        byline = lead.get("author", "")

    cover = Image.new("RGB", (1120, 600), "#171818")
    with Image.open(GALLERY / f"{photo}.jpg") as art:
        cover.paste(art.resize((476, 476), Image.Resampling.LANCZOS), (604, 65))
    draw = ImageDraw.Draw(cover)
    ink, quiet, accent = "#f5efe2", "#c6c4bd", "#f7b960"
    body = ImageFont.truetype(FONT, 22)
    small = ImageFont.truetype(FONT, 18)
    draw.text((40, 24), "弹唱热报", font=ImageFont.truetype(FONT, 25, index=BOLD_INDEX), fill=ink)
    draw.text((1080, 24), f"{moment:%Y.%m.%d}  /  {edition}", font=body, fill=quiet, anchor="rt")
    draw.line((40, 60, 1080, 60), fill="#454441")
    draw.text((40, 99), caption, font=body, fill=accent)
    title_size = 63 if len(headline) <= 18 else 48
    font, lines = fit_lines(draw, headline, 530, 3, title_size, bold=True)
    y = 153
    for line in lines:
        draw.text((38, y), line, font=font, fill=ink, anchor="lt")
        y += title_size + 9
    artist_font, artist = fit_lines(draw, byline, 530, 1, 26)
    if artist:
        draw.text((40, y + 9), artist[0], font=artist_font, fill=quiet, anchor="lt")
    y = 414
    for entry in evidence:
        evidence_font, lines = fit_lines(draw, entry, 535, 1 if is_music else 3, 23)
        for line in lines:
            draw.text((40, y), line, font=evidence_font, fill=ink, anchor="lt")
            y += 34
    draw.line((40, 548, 1080, 548), fill="#454441")
    draw.text((40, 564), f"数据更新  {moment:%H:%M} 北京时间", font=small, fill=quiet)
    draw.text((1080, 564), "栏目配图", font=small, fill=quiet, anchor="rt")
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"{moment:%Y-%m-%d_%H%M%S}_{section}_{position}.jpg"
    cover.save(path, quality=89, optimize=True)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="用已核日报中的一条记录生成聊天封面")
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--section", choices=SECTIONS, default="multi")
    parser.add_argument("--position", type=int, default=1, help="该栏从 1 开始的顺序")
    parser.add_argument("--output", type=Path, default=Path("播报封面"))
    args = parser.parse_args()
    try:
        print(create_cover(read_report(args.report), args.section, args.position, args.output).resolve())
    except (ValueError, OSError) as error:
        parser.exit(1, f"封面未能生成。{error}\n")
