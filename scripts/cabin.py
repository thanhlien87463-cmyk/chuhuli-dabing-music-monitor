"""Collect public Douyin posts about 大冰的小屋 for one Beijing calendar day."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import quote, urljoin, urlsplit, parse_qs
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


BJ = ZoneInfo("Asia/Shanghai")
MOBILE = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36")
KEYWORDS = ("大冰的小屋", "大冰小屋")
SEARCH = "https://www.douyin.com/search/"
# Each public post leads to a live list of recent works by that author. Fresh keyword
# hits (including first-time visitors) enter through search and the --url input.
ENTRY_POSTS = (
    "7714986270388310694", "7693524753218490091", "7684990742699675539",
    "7057371527066537250", "7704038797806623078", "7715062313510483163",
    "7709887923373834982", "7708391735663696038", "7678504880395818112",
    "7710641307299511379", "7705100809469470434",
)
GID = re.compile(r"[0-9]{16,20}")
POST_PATH = re.compile(r"/(?:m/|share/)?(video|note)/(\d{16,20})/?")
UNRELATED = re.compile(r"直播切片|直播回放|连麦|减肥逆袭|育儿|家庭教育")
VENUE = re.compile(r"分舵|驻唱|店庆|巡演|民谣|酒馆|打卡|演出|小屋.{0,5}现场|弹唱")


def post_id(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in {
        "www.douyin.com", "douyin.com", "jingxuan.douyin.com", "m.douyin.com", "www.iesdouyin.com"
    }:
        return None
    path = POST_PATH.fullmatch(parts.path)
    if path:
        return path.group(2)
    modal = parse_qs(parts.query).get("modal_id", [""])[0]
    return modal if GID.fullmatch(modal) else None


class PostLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            url = urljoin(SEARCH, dict(attrs).get("href") or "")
            if post_id(url):
                self.urls.add(url)


def read_page(url):
    request = Request(url, headers={"User-Agent": MOBILE, "Accept-Language": "zh-CN,zh;q=0.9"})
    with urlopen(request, timeout=10) as response:
        return response.read(4_000_000).decode("utf-8")


def related(text, author):
    name = re.sub(r"\s+", "", author + " " + text)
    if not any(keyword in name for keyword in KEYWORDS):
        return False
    return not UNRELATED.search(text) or bool(VENUE.search(text + author))


def beijing_time(stamp):
    if type(stamp) is not int or stamp <= 0:
        raise ValueError("缺少原始发布时间")
    return datetime.fromtimestamp(stamp, BJ)


def parse_time(value):
    moment = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else None
    if moment is None or moment.utcoffset() is None:
        raise ValueError("小屋作品需要带时区的时间")
    return moment.astimezone(BJ)


def validate_entry(row, day):
    if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not GID.fullmatch(row["id"]):
        raise ValueError("无效的抖音作品编号")
    for key in ("author", "title"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError("小屋作品需要作者和标题")
    for key in ("url", "source"):
        if not isinstance(row.get(key), str) or post_id(row[key]) != row["id"]:
            raise ValueError("抖音原帖链接与作品编号不一致")
    if type(row.get("likes")) is not int or row["likes"] < 0:
        raise ValueError("小屋作品需要原帖的公开点赞数")
    published, checked = parse_time(row.get("published_at")), parse_time(row.get("checked_at"))
    if published.date() != day or published > checked:
        raise ValueError("小屋作品的发布时间超出当日或晚于核对时间")


def inspect_post(gid, day, kind):
    url = f"https://jingxuan.douyin.com/m/video/{gid}"
    page = read_page(url)
    checked = datetime.now(BJ)
    match = re.search(r'window\._SSR_DATA\s*=\s*', page)
    if not match:
        raise ValueError("原帖没有公开作品数据")
    data = json.JSONDecoder().raw_decode(page, match.end())[0]["data"]["storeState"]
    item = data["detail"]["videoData"]["result"]
    if not isinstance(item, dict) or str(item.get("gid")) != gid:
        raise ValueError("原帖标识不匹配")
    author = item["media_user"]["screen_name"].strip()
    title = (item.get("abstract") or item.get("title") or "").strip()
    published = beijing_time(item["publish_time"])
    relevant = bool(author and title and related(title, author))
    neighbors = set()
    if relevant:
        for row in data.get("user-page", {}).get("videoList", {}).get("result") or []:
            child = str(row.get("gid", ""))
            stamp = row.get("publishTime")
            if GID.fullmatch(child) and type(stamp) is int and beijing_time(stamp).date() == day:
                neighbors.add(child)
    likes = item.get("digg_count")
    entry = None
    if relevant and published.date() == day and published <= checked:
        if type(likes) is not int or likes < 0:
            raise ValueError("原帖未公开可比较的点赞数")
        entry = dict(id=gid, title=title, author=author, likes=likes, source=url,
                     url=f"https://www.douyin.com/{kind}/{gid}", published_at=published.isoformat(timespec="seconds"),
                     checked_at=checked.isoformat(timespec="seconds"))
    return entry, neighbors, str(item["media_user"].get("id") or author) if relevant else None


def discover():
    urls = set()
    for word in KEYWORDS:
        try:
            parser = PostLinks()
            parser.feed(read_page(SEARCH + quote(word)))
            urls.update(parser.urls)
        except (OSError, ValueError):
            continue
    return urls


def collect(day, urls, previous=None, watch=(), verified=()):
    started = datetime.now(BJ)
    if day > started.date():
        raise ValueError("不能核验未来日期")
    discovered = discover()
    supplied = {post_id(url) for url in urls}
    if None in supplied:
        raise ValueError("请输入抖音作品的完整链接")
    previous_ids = {row["id"] for row in (previous or {}).get("entries", [])}
    manual = {}
    for row in verified:
        validate_entry(row, day)
        if parse_time(row["checked_at"]) > started:
            raise ValueError("手工核对时间晚于本轮开始时间")
        if row["id"] not in manual or parse_time(row["checked_at"]) >= parse_time(manual[row["id"]]["checked_at"]):
            manual[row["id"]] = row
    notes = {post_id(url) for url in set(urls) | discovered if "/note/" in url}
    notes.update(gid for gid, row in manual.items() if "/note/" in row["url"])
    notes.update(row["id"] for row in (previous or {}).get("entries", []) if "/note/" in row["url"])
    pending = set(ENTRY_POSTS) | {post_id(url) for url in discovered} | supplied | previous_ids | set(watch) | set(manual)
    seen, authors, rows = set(), {}, []
    failures = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        while pending:
            seen.update(pending)
            jobs = {pool.submit(inspect_post, gid, day, "note" if gid in notes else "video"): gid for gid in sorted(pending)}
            pending = set()
            for job in as_completed(jobs):
                gid = jobs[job]
                try:
                    entry, neighbors, author = job.result()
                except (OSError, KeyError, IndexError, TypeError, ValueError, OverflowError):
                    if gid not in manual:
                        failures += 1
                        continue
                    entry, neighbors, author = None, set(), None
                if gid in manual and (not entry or parse_time(entry["checked_at"]) < parse_time(manual[gid]["checked_at"])):
                    entry = manual[gid]
                    author = author or entry["author"]
                if author:
                    authors[author] = max(gid, authors.get(author, ""))
                if entry:
                    rows.append(entry)
                pending.update(neighbors - seen)
    return dict(date=day.isoformat(), checked_at=datetime.now(BJ).isoformat(timespec="seconds"),
                entries=sorted(rows, key=rank_key), pages_checked=len(seen)-failures,
                authors_checked=len(authors), failed=failures, search_hits=len(discovered),
                supplied=len(supplied | set(manual)), watch_ids=sorted(authors.values()))


def rank_key(row):
    return -row["likes"], parse_time(row["published_at"]), row["id"]


def merge(previous, incoming):
    if not incoming:
        return previous
    if previous and previous["date"] != incoming["date"]:
        raise ValueError("不能合并不同日期的小屋作品")
    previous = previous or {}
    entries = {v["id"]: v for v in previous.get("entries", [])}
    for row in incoming["entries"]:
        old = entries.get(row["id"])
        if old is None or parse_time(row["checked_at"]) >= parse_time(old["checked_at"]):
            entries[row["id"]] = row
    latest = max(filter(None, (incoming, previous)), key=lambda s: parse_time(s["checked_at"]))
    return {**latest, "entries": sorted(entries.values(), key=rank_key),
            "watch_ids": sorted(set(previous.get("watch_ids", [])) | set(incoming.get("watch_ids", [])))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=datetime.now(BJ).date())
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--url", action="append", default=[], help="从公开搜索补充的抖音作品链接，可重复")
    parser.add_argument("--verified", type=Path, help="本轮从抖音作品页人工核实的补充记录 JSON 数组，支持图文和视频")
    args = parser.parse_args()
    archive = args.workspace / "日报归档" / f"{args.date}.json"
    prior = json.loads(archive.read_text(encoding="utf-8")).get("cabin") if archive.exists() else None
    watch = set()
    for filename in sorted(archive.parent.glob("????-??-??.json"), reverse=True):
        if filename.stem <= str(args.date):
            watch.update((json.loads(filename.read_text(encoding="utf-8")).get("cabin") or {}).get("watch_ids", []))
            if watch:
                break
    verified = json.loads(args.verified.read_text(encoding="utf-8")) if args.verified else []
    if not isinstance(verified, list):
        parser.error("--verified 需要作品数组")
    result = collect(args.date, args.url, prior, watch, verified)
    result["watch_ids"] = sorted(watch | set(result["watch_ids"]))
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
    print(f"核对 {result['pages_checked']} 个作品页，覆盖 {result['authors_checked']} 位小屋相关作者，"
          f"本轮核实当天作品 {len(result['entries'])} 条，未取到详情 {result['failed']} 个。")


if __name__ == "__main__":
    main()
