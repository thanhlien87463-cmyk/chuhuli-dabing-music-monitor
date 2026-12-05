#!/usr/bin/env python3
"""Read public hotspot sources and leave editorial verification to the report."""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


BEIJING = timezone(timedelta(hours=8))
CHART_URLS = (
    'https://xingyuan.beer/charts.json',
    'https://raw.githubusercontent.com/gezhongjian/xingyuan-charts-data/main/data/latest.json',
)
MUSIC_BOARDS = {
    'hot': ('douyin', 'music_hot', '抖音热歌榜'),
    'rise': ('douyin', 'music_rise', '抖音音乐飙升榜'),
}
SUPPORTING_MUSIC_BOARDS = {
    'qishui_hot': ('qishui', '热歌榜', '汽水热歌榜'),
    'qishui_new': ('qishui', '新歌榜', '汽水新歌榜'),
    'netease_hot': ('netease', '3778678', '网易云热歌榜'),
    'netease_new': ('netease', '3779629', '网易云新歌榜'),
    'netease_rise': ('netease', '19723756', '网易云飙升榜'),
    'qq_hot': ('qq', '26', 'QQ 音乐热歌榜'),
    'qq_new': ('qq', '4', 'QQ 音乐新歌榜'),
    'qq_rise': ('qq', '62', 'QQ 音乐飙升榜'),
    'kugou_hot': ('kugou', '8888', '酷狗 TOP500'),
    'kugou_new': ('kugou', '74534', '酷狗新歌榜'),
    'kugou_rise': ('kugou', '6666', '酷狗飙升榜'),
    'kuwo_hot': ('kuwo', '16', '酷我热歌榜'),
    'kuwo_new': ('kuwo', '17', '酷我新歌榜'),
    'kuwo_rise': ('kuwo', '93', '酷我飙升榜'),
    'apple_hot': ('apple', '热门歌曲排行', 'Apple Music 中国大陆热门歌曲'),
}
QQ_DOUYIN = 'https://y.qq.com/n/ryqq_v2/toplist/60'
QQ_DOUYIN_NAME = 'QQ 音乐抖音热歌榜'
QQ_HOT = 'https://y.qq.com/n/ryqq_v2/toplist/26'
KUGOU_RISE = 'https://www.kugou.com/yy/html/rank.html'
SHAZAM_CHINA = 'https://www.shazam.com/charts/top-200/china'
SHAZAM_CHINA_NAME = 'Shazam 中国识曲榜'
NETEASE_COVER_BOARDS = {
    'netease_share': (18176153161, '实时分享榜', timedelta(hours=4)),
    'netease_potential': (5338990334, '潜力爆款榜', timedelta(days=10)),
}
MEME_WEEKLY = (
    'https://api.bilibili.com/x/polymer/web-space/seasons_archives_list'
    '?mid=646732586&season_id=1737772&sort_reverse=true&page_num=1&page_size=10'
)
MEME_DAILY = 'https://www.gengbook.com/feed.php'
MEME_STATE_KEYS = {'weekly': '断网补全计划', 'daily': '梗Book'}
FEIGUA_MUSIC = 'https://bz.feigua.cn/ranking/DailyHotVideoV2'
COVER_SUPPORT_VIDEO = re.compile(r'独奏|指弹|乐器|合奏|音乐创意')
COVER_VIDEO = re.compile(r'弹唱|翻唱|清唱|点歌|一人多声部|一人乐队|网友大合唱')
CONTENT_ERRORS = (ValueError, TypeError, KeyError, OverflowError, ET.ParseError)


def download(url, user_agent='HotspotTrial/1.0'):
    request = Request(url, headers={'User-Agent': user_agent})
    with urlopen(request, timeout=12) as response:
        return response.read().decode('utf-8')


def error_details(source, error):
    if isinstance(error, HTTPError):
        code = f'http_{error.code}'
    elif isinstance(error, OSError):
        code = 'network_error'
    else:
        code = 'invalid_source_data'
    return {'source': source, 'code': code, 'message': str(error)}


def track_key(track):
    return track.get('url') or ' / '.join([track['title'], *track['artists']])


def music_board_changes(tracks, previous_ranks):
    # Compare only tracks present in both snapshots so a new entry cannot make every lower track look cooler.
    surviving = [track_key(track) for track in tracks if track_key(track) in previous_ranks]
    old_order = sorted(surviving, key=previous_ranks.get)
    old_positions = {key: i for i, key in enumerate(old_order)}
    current_positions = {key: i for i, key in enumerate(surviving)}
    changes = []
    for track in tracks:
        key = track_key(track)
        previous_rank = previous_ranks.get(key)
        if previous_rank is None:
            changes.append({**track, 'change': '新进榜', 'previous_rank': None})
        elif abs(old_positions[key] - current_positions[key]) >= 5:
            changes.append({**track, 'change': '名次明显变化', 'previous_rank': previous_rank})
    return changes


def chart_capture(board):
    captured = datetime.fromisoformat(board['captured_at'])
    if captured.tzinfo is None:
        raise ValueError('榜单采集时间没有时区')
    return captured


def snapshot_error(captured, now, previous, board):
    if now - captured > timedelta(hours=14):
        return 'snapshot_too_old'
    if previous.get('captured_at') and captured < chart_capture(previous):
        return 'older_than_baseline'
    if board.get('released_at'):
        release = datetime.fromisoformat(board['released_at'])
        if release.tzinfo:
            release = release.astimezone(BEIJING)
        age = (now.date() - release.date()).days
        if age < 0 or age > (10 if board.get('cadence') == 'weekly' else 3):
            return 'release_outside_freshness_window'
    return None


def valid_tracks(board):
    tracks = board['tracks']
    if not isinstance(tracks, list) or not tracks:
        raise ValueError('榜单曲目为空或格式异常')
    positions = set()
    for track in tracks:
        rank = track['rank']
        artists = track['artists']
        if (
            type(rank) is not int or rank < 1 or rank in positions
            or not isinstance(track['title'], str) or not track['title'].strip()
            or not isinstance(artists, list) or not all(isinstance(artist, str) for artist in artists)
            or (track.get('url') and not isinstance(track['url'], str))
        ):
            raise ValueError('榜单曲目缺少有效名次、歌名或歌手字段')
        positions.add(rank)
    return sorted(tracks, key=lambda track: track['rank'])


def collect_music(now, state, include_supporting=False):
    requested_boards = dict(MUSIC_BOARDS)
    if include_supporting:
        requested_boards.update(SUPPORTING_MUSIC_BOARDS)
    selected = {}
    errors = []
    for url in CHART_URLS:
        try:
            payload = json.loads(download(url))
            if not payload['ok'] or not isinstance(payload['boards'], list):
                raise ValueError('没有取得有效的榜单列表')
        except (OSError, *CONTENT_ERRORS) as error:
            errors.append(error_details(url, error))
            continue

        for key, (platform, source_key, name) in requested_boards.items():
            try:
                board = next(
                    (item for item in payload['boards'] if isinstance(item, dict)
                     and item.get('platform') == platform and item.get('board') == source_key),
                    None,
                )
                if board is None:
                    raise ValueError('该地址暂未返回此榜')
                captured = chart_capture(board)
                if captured > now + timedelta(minutes=10):
                    raise ValueError('采集时间晚于当前时间')
                if board.get('released_at'):
                    datetime.fromisoformat(board['released_at'])
                tracks = valid_tracks(board)
                if key not in selected or captured > selected[key][0]:
                    selected[key] = (captured, url, board, tracks)
            except CONTENT_ERRORS as error:
                details = error_details(url, error)
                errors.append({**details, 'board': name})

        if len(selected) == len(requested_boards) and all(
            not snapshot_error(selected[key][0], now, state.get(source_key, {}), selected[key][2])
            for key, (_, source_key, _) in requested_boards.items()
        ):
            break

    reports = {}
    for key, (_, source_key, name) in requested_boards.items():
        report = {
            'name': name, 'key': source_key, 'status': 'unavailable',
            'comparison': 'unavailable', 'tracks': [], 'changes': [],
        }
        item = selected.get(key)
        if item is None:
            reports[key] = {**report, 'error_code': 'no_usable_snapshot'}
            continue

        captured, url, board, tracks = item
        previous = state.get(source_key, {})
        previous_ranks = previous.get('ranks')
        current_ranks = {track_key(track): track['rank'] for track in tracks}
        status = 'available'
        comparison = 'unavailable'
        unusable = snapshot_error(captured, now, previous, board)
        if unusable:
            status = 'stale'
            report['error_code'] = unusable
        elif not previous_ranks:
            comparison = 'no_baseline'
        else:
            unchanged = current_ranks == previous_ranks
            if unchanged:
                status = 'unchanged'
            if captured == chart_capture(previous):
                comparison = 'same_snapshot' if unchanged else 'same_timestamp_changed'
            else:
                comparison = 'newer_snapshot'
        changes = music_board_changes(tracks, previous_ranks) if status == 'available' and comparison == 'newer_snapshot' else []
        reports[key] = {
            **report, 'status': status, 'comparison': comparison, 'source': url, 'captured_at': captured.isoformat(),
            'cadence': board.get('cadence'),
            'released_at': board.get('released_at'), 'compared_at': board.get('compared_at'),
            'baseline_captured_at': previous.get('captured_at'), 'tracks': tracks,
            'changes': changes,
        }
    return reports, errors


def qq_web_chart(now, url, board_name, name):
    page = download(url, user_agent='Mozilla/5.0')
    scripts = re.findall(r'<script\b[^>]*\btype=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S)
    for script in scripts:
        graph = json.loads(script).get('@graph', [])
        chart = next(
            (item for item in graph if item.get('@type') == 'ItemList'
             and item.get('name') == board_name and item.get('url') == url),
            None,
        )
        if chart is None:
            continue
        songs = [
            {'rank': row['position'], 'title': row['item']['name'], 'url': row['item']['url'],
             'artists': [artist['name'] for artist in row['item']['byArtist']]}
            for row in chart['itemListElement']
        ]
        return {
            'name': name, 'status': 'available', 'source': url, 'board_url': url,
            'captured_at': now.isoformat(), 'released_at': chart['dateModified'],
            'scope': 'public_web_preview', 'reported_total': chart.get('numberOfItems'),
            'tracks': valid_tracks({'tracks': songs}),
        }
    raise ValueError('QQ 音乐官网未提供已核对榜名和榜号的公开曲目')


def qq_douyin_chart(now):
    return qq_web_chart(now, QQ_DOUYIN, '抖音热歌榜', QQ_DOUYIN_NAME)


def kugou_rise_chart(now):
    page = download(KUGOU_RISE, user_agent='Mozilla/5.0')
    if not re.search(r"\brankid:\s*['\"]6666['\"]", page):
        raise ValueError('酷狗官网未返回飙升榜')
    release = re.search(r'class="rank_update">\s*(\d{4}-\d{2}-\d{2})', page)
    data = re.search(r'global\.features\s*=\s*(?=\[)', page)
    if not release or not data:
        raise ValueError('酷狗官网未返回榜期或公开曲目')
    rows, _ = json.JSONDecoder().raw_decode(page, data.end())
    tracks = []
    for rank, row in enumerate(rows, 1):
        _, separator, title = row['FileName'].partition(' - ')
        if not separator or not re.fullmatch(r'[\da-fA-F]{32}', row['Hash']):
            raise ValueError('酷狗榜单曲目字段缺失')
        tracks.append({
            'rank': rank, 'title': title, 'artists': row['author_name'].split('、'),
            'url': f'https://www.kugou.com/song/#hash={row["Hash"]}',
        })
    return {
        'name': SUPPORTING_MUSIC_BOARDS['kugou_rise'][2], 'status': 'available',
        'source': KUGOU_RISE, 'board_url': KUGOU_RISE, 'captured_at': now.isoformat(),
        'released_at': release.group(1), 'scope': 'public_web_preview',
        'tracks': valid_tracks({'tracks': tracks}),
    }


class ShazamChartParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = None
        self.tracks = []
        self.track = None
        self.read_rank = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonical = attrs.get('href')
        if tag == 'div' and attrs.get('data-test-id') == 'songItem':
            self.track = {'artists': []}
            self.tracks.append(self.track)
        if self.track is None:
            return
        if tag == 'span' and any(name.endswith('_rankingNumber') for name in (attrs.get('class') or '').split()):
            self.read_rank = True
        if tag != 'a' or 'rank' not in self.track:
            return
        kind = attrs.get('data-test-id')
        label = (attrs.get('aria-label') or '').strip()
        path = attrs.get('href') or ''
        if kind == 'charts_userevent_list_songTitle' and label and path.startswith('/song/'):
            self.track.update(title=label, url=f'https://www.shazam.com{path}')
        elif kind == 'charts_userevent_list_artistName' and label and path.startswith('/artist/'):
            self.track['artists'].append(label)

    def handle_endtag(self, tag):
        if tag == 'span':
            self.read_rank = False

    def handle_data(self, data):
        if self.read_rank and data.strip().isdigit():
            self.track['rank'] = int(data)
            self.read_rank = False


def shazam_china_chart(now):
    parser = ShazamChartParser()
    parser.feed(download(SHAZAM_CHINA, user_agent='Mozilla/5.0'))
    if parser.canonical != SHAZAM_CHINA or len(parser.tracks) != 200:
        raise ValueError('Shazam 官网未返回完整中国识曲榜')
    tracks = valid_tracks({'tracks': parser.tracks})
    if [track['rank'] for track in tracks] != list(range(1, 201)) or any(not row['artists'] for row in tracks):
        raise ValueError('Shazam 榜位或歌手字段不完整')
    return {
        'name': SHAZAM_CHINA_NAME, 'status': 'available', 'source': SHAZAM_CHINA,
        'board_url': SHAZAM_CHINA, 'captured_at': now.isoformat(), 'tracks': tracks,
        'cadence': 'weekly_window',
    }


def netease_cover_chart(now, playlist_id, name, max_age):
    source = f'https://music.163.com/api/v6/playlist/detail?id={playlist_id}'
    payload = json.loads(download(source, user_agent='Mozilla/5.0'))
    board = payload['playlist']
    if payload['code'] != 200 or board['id'] != playlist_id or board['name'] != name:
        raise ValueError('网易云未返回预期榜单')
    released = datetime.fromtimestamp(board['updateTime'] / 1000, BEIJING)
    age = now - released
    if age < -timedelta(minutes=10):
        raise ValueError('网易云榜期晚于当前时间')
    rows = board['tracks']
    listed_ids = [row['id'] for row in board['trackIds']]
    if [row['id'] for row in rows] != listed_ids[:len(rows)] or len(set(listed_ids)) != len(listed_ids):
        raise ValueError('网易云榜位与公开曲目顺序不一致')
    tracks = [
        {'rank': rank, 'title': row['name'], 'artists': [artist['name'] for artist in row['ar']],
         'url': f'https://music.163.com/song?id={row["id"]}'}
        for rank, row in enumerate(rows, 1)
    ]
    return {
        'name': f'网易云{name}', 'status': 'stale' if age > max_age else 'available',
        'source': source, 'board_url': f'https://music.163.com/discover/toplist?id={playlist_id}',
        'captured_at': now.isoformat(), 'released_at': released.isoformat(),
        'scope': 'public_web_preview', 'reported_total': len(listed_ids), 'tracks': valid_tracks({'tracks': tracks}),
    }


def weekly_memes():
    data = json.loads(download(MEME_WEEKLY, user_agent='Mozilla/5.0'))
    if data['code'] != 0:
        raise ValueError(f'B 站栏目暂不可用（{data["code"]}）')
    archives = data['data']['archives']
    if not isinstance(archives, list):
        raise ValueError('B 站栏目未返回有效的视频列表')
    entries = []
    for episode in archives:
        match = re.match(r'^[【〖]断网补全计划\s*\d+[】〗]\s*(.+)', episode['title'])
        if not match:
            continue
        entries.append({
            'id': episode['bvid'], 'title': episode['title'],
            'date': datetime.fromtimestamp(episode['pubdate'], BEIJING).isoformat(),
            'url': f'https://www.bilibili.com/video/{episode["bvid"]}/',
            'candidates': [item.strip() for item in re.split(r'[，、,]', match[1]) if item.strip()],
        })
    if archives and not entries:
        raise ValueError('栏目有作品，但未识别到带编号和梗名的正片')
    return entries


def daily_memes():
    feed = ET.fromstring(download(MEME_DAILY))
    channel = feed.find('channel')
    if channel is None:
        raise ValueError('梗 Book 未返回有效的 RSS 订阅')
    items = channel.findall('item')
    entries = []
    for item in items:
        title = item.findtext('title') or ''
        url = item.findtext('link')
        published = item.findtext('pubDate')
        match = re.match(r'^(.+?)(?:是什么梗|是什么意思)[？?]', title)
        if not (match and url and published):
            continue
        date = parsedate_to_datetime(published)
        if date.tzinfo is None:
            date = date.replace(tzinfo=BEIJING)
        parsed_url = urlsplit(url.strip())
        if parsed_url.scheme not in ('https', 'http') or parsed_url.hostname not in ('gengbook.com', 'www.gengbook.com'):
            continue
        key = 'https://www.gengbook.com' + parsed_url.path
        entries.append({
            'id': key, 'title': title, 'url': key, 'candidates': [match[1].strip()],
            'date': date.astimezone(BEIJING).isoformat(),
        })
    if items and not entries:
        raise ValueError('梗 Book 有文章，但未识别到带梗名和发布时间的条目')
    return entries


def collect_memes(key, source, read, state):
    state_key = MEME_STATE_KEYS[key]
    seen = set(state.get(state_key, []))
    entries = []
    ids = set()
    for row in read():
        if row['id'] in ids:
            continue
        ids.add(row['id'])
        entries.append({**row, 'seen': row['id'] in seen})
    if not entries and seen:
        raise ValueError('订阅结果为空，无法与已有订阅记录比较')
    return {
        'name': state_key, 'source': source,
        'status': 'available' if any(not row['seen'] for row in entries) else 'no_new',
        'comparison': 'seen_ids' if state_key in state else 'no_baseline',
        'entries': entries,
    }


def bilibili_music_candidates(day):
    url = f'{FEIGUA_MUSIC}/{day:%Y%m%d}/1/8.html'
    page = download(url, user_agent='Mozilla/5.0')
    captured = re.search(r'更新时间[：:]\s*(\d{4}-\d{2}-\d{2} [\d:]+)', page)
    if not captured or '新增播放' not in page or f'/{day:%Y%m%d}/' not in page:
        raise ValueError('无法确认音乐日榜时间或新增播放的口径')
    rows = re.split(r'<div\s+class="list-row"[^>]*>', page)[1:]
    if not rows:
        raise ValueError('榜页可访问，但未识别到作品列表')
    entries = []
    for row in rows:
        title = re.search(r'<a class="title rankjump\s*"[^>]*data-title="([^"]+)"', row)
        tags = re.search(r'\.data\("data",\s*(\[[^\n]*\])\)', row)
        if not title:
            continue
        visible_title = unescape(title[1])
        searchable = f'{visible_title} {tags[1] if tags else ""}'
        cover_candidate = bool(COVER_VIDEO.search(searchable))
        if not cover_candidate and not COVER_SUPPORT_VIDEO.search(searchable):
            continue
        rank = re.search(r'<span class="rank_index">\s*(\d+)\s*</span>', row)
        author = re.search(r'<span class="blogger-name">([^<]+)</span>', row)
        published = re.search(r'<span class="video-time">([^<]+)</span>', row)
        views = re.search(r'<div class="col-item import_red"[^>]*>\s*([\d.w万]+)\s*</div>', row)
        if not all((rank, author, published, views)):
            continue
        bvid = re.search(r'(?:bilibili\.com/video/|[?&]bvid=)(BV[A-Za-z0-9]{10})', row)
        visible_author = unescape(author[1])
        query = urlencode({'keyword': f'{visible_title} {visible_author}'})
        entries.append({
            'rank': int(rank[1]), 'title': visible_title, 'author': visible_author,
            'published': published[1], 'views_added': views[1].replace('w', '万'),
            'url': f'https://www.bilibili.com/video/{bvid[1]}/' if bvid else None,
            'search_url': f'https://search.bilibili.com/all?{query}',
            'cover_candidate': cover_candidate,
        })
    entries.sort(key=lambda entry: (not entry['cover_candidate'], entry['rank']))
    return {
        'status': 'available' if entries else 'no_candidates',
        'source': url, 'captured_at': captured[1], 'entries': entries[:8],
    }


def collect(now, meme_state, music_state, include_bilibili=False, include_supporting=False):
    day = now.date() - timedelta(days=1)
    meme_sources = {
        'weekly': (MEME_WEEKLY, weekly_memes),
        'daily': (MEME_DAILY, daily_memes),
    }
    memes = {'seen_names': meme_state.get('已给过的梗', [])}
    video = {
        'status': 'manual_review', 'platform': '抖音',
        'reason': '需要打开原帖核对画面、发布时间及赞评藏转，批量自动取数未经验证。',
        'bilibili_fallback': {'status': 'not_requested', 'entries': []},
    }
    public_music = {
        'qq_douyin': (QQ_DOUYIN, QQ_DOUYIN_NAME, qq_douyin_chart, (now,)),
        'shazam_china': (SHAZAM_CHINA, SHAZAM_CHINA_NAME, shazam_china_chart, (now,)),
        **{key: (f'https://music.163.com/discover/toplist?id={spec[0]}', f'网易云{spec[1]}',
                 netease_cover_chart, (now, *spec)) for key, spec in NETEASE_COVER_BOARDS.items()},
    }
    fallbacks = {
        'qq_hot': (QQ_HOT, SUPPORTING_MUSIC_BOARDS['qq_hot'][2], qq_web_chart,
                   (now, QQ_HOT, '热歌榜', SUPPORTING_MUSIC_BOARDS['qq_hot'][2])),
        'kugou_rise': (KUGOU_RISE, SUPPORTING_MUSIC_BOARDS['kugou_rise'][2], kugou_rise_chart, (now,)),
    }
    with ThreadPoolExecutor(max_workers=6) as pool:
        music_job = pool.submit(collect_music, now, music_state, include_supporting)
        meme_jobs = {key: pool.submit(collect_memes, key, *spec, meme_state) for key, spec in meme_sources.items()}
        video_job = pool.submit(bilibili_music_candidates, day) if include_bilibili else None
        music_jobs = {key: pool.submit(read, *args) for key, (_, _, read, args) in public_music.items()} if include_supporting else {}
        music, errors = music_job.result()
        if include_supporting:
            for key, (source, name, read, args) in fallbacks.items():
                if music[key]['status'] in {'unavailable', 'stale'}:
                    music_jobs[key] = pool.submit(read, *args)
        for key, job in meme_jobs.items():
            source = meme_sources[key][0]
            try:
                memes[key] = job.result()
            except (OSError, *CONTENT_ERRORS) as error:
                detail = error_details(source, error)
                errors.append(detail)
                memes[key] = {
                    'name': MEME_STATE_KEYS[key], 'status': 'unavailable', 'source': source,
                    'comparison': 'unavailable', 'error_code': detail['code'], 'entries': [],
                }
        if video_job is not None:
            source = f'{FEIGUA_MUSIC}/{day:%Y%m%d}/1/8.html'
            try:
                video['bilibili_fallback'] = video_job.result()
            except (OSError, *CONTENT_ERRORS) as error:
                detail = error_details(source, error)
                errors.append(detail)
                video['bilibili_fallback'] = {
                    'status': 'unavailable', 'source': source, 'error_code': detail['code'], 'entries': [],
                }
        for key, job in music_jobs.items():
            source, name, _, _ = (fallbacks if key in fallbacks else public_music)[key]
            try:
                board = job.result()
                if key in fallbacks or key == 'qq_douyin':
                    release = datetime.fromisoformat(board['released_at']).date()
                    age = (now.date() - release).days
                    if age < 0 or age > (7 if key == 'qq_douyin' else 2):
                        raise ValueError(f'官网榜期超出有效范围：{release}')
                music[key] = board
            except (OSError, *CONTENT_ERRORS) as error:
                detail = error_details(source, error)
                errors.append(detail)
                music.setdefault(key, {
                    'name': name, 'status': 'unavailable', 'source': source,
                    'error_code': detail['code'], 'tracks': [],
                })

    result = {'collected_at': now.isoformat(), 'music': music, 'memes': memes, 'video': video, 'errors': errors}
    if include_supporting:
        result['music'] = {key: music[key] for key in MUSIC_BOARDS}
        result['music_support'] = {key: tracklist for key, tracklist in music.items() if key not in MUSIC_BOARDS}
    return result


def read_state(path):
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError(f'状态文件应为 JSON 对象：{path}')
    return data


def main():
    parser = argparse.ArgumentParser(description='采集抖音音乐双榜与热梗订阅，提供待人工核对的视频线索。')
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('collect', help='读取公开数据并写一份独立 JSON')
    command.add_argument('--output', type=Path, required=True, help='新输出文件，已有文件不会覆盖')
    command.add_argument('--meme-state', type=Path, help='可选，只读热梗订阅进度')
    command.add_argument('--music-state', type=Path, help='可选，只读抖音双榜监控进度')
    command.add_argument('--music-support', action='store_true', help='附读国内听歌、分享、潜力榜及 Shazam 中国识曲榜')
    command.add_argument('--bilibili-candidates', action='store_true', help='附查昨日 B 站音乐日榜候选')
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f'输出路径已存在，请另选新路径：{args.output}')
    try:
        meme_state = read_state(args.meme_state)
        for key in [*MEME_STATE_KEYS.values(), '已给过的梗']:
            values = meme_state.get(key, [])
            if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
                raise ValueError(f'热梗订阅进度字段应为字符串列表：{key}')
        music_state = read_state(args.music_state)
        for _, source_key, _ in MUSIC_BOARDS.values():
            if source_key not in music_state:
                continue
            baseline = music_state[source_key]
            chart_capture(baseline)
            if not isinstance(baseline['ranks'], dict) or not all(
                type(rank) is int and rank > 0 for rank in baseline['ranks'].values()
            ):
                raise ValueError(f'双榜进度缺少名次映射：{source_key}')
        result = collect(
            datetime.now(BEIJING), meme_state, music_state, args.bilibili_candidates, args.music_support,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as out:
            json.dump(result, out, ensure_ascii=False, indent=2)
            out.write('\n')
    except (OSError, *CONTENT_ERRORS) as error:
        parser.error(str(error))
    print(args.output.absolute())


if __name__ == '__main__':
    main()
