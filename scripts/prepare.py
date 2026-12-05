#!/usr/bin/env python3
"""Turn public snapshots into an editable, conservatively labeled report."""
import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from pathlib import Path
from urllib.parse import urlsplit

from hotspots import NETEASE_COVER_BOARDS, QQ_DOUYIN, SHAZAM_CHINA


BEIJING = timezone(timedelta(hours=8))
BOARDS = {
    'hot': ('抖音热歌', 'https://xingyuan.beer/board/douyin/douyin-music-hot'),
    'rise': ('抖音飙升', 'https://xingyuan.beer/board/douyin/douyin-music-rise'),
    'qishui_hot': ('汽水热歌', 'https://xingyuan.beer/board/qishui/qishui-hot'),
    'qishui_new': ('汽水新歌', 'https://xingyuan.beer/board/qishui/qishui-new'),
    'qq_douyin': ('QQ 抖音热歌', QQ_DOUYIN),
    'netease_hot': ('网易云热歌', 'https://xingyuan.beer/board/netease/netease-hot'),
    'netease_new': ('网易云新歌', 'https://xingyuan.beer/board/netease/netease-new'),
    'netease_rise': ('网易云飙升', 'https://xingyuan.beer/board/netease/netease-rise'),
    **{key: (f'网易云{name}', f'https://music.163.com/discover/toplist?id={playlist_id}')
       for key, (playlist_id, name, _) in NETEASE_COVER_BOARDS.items()},
    'qq_hot': ('QQ 热歌', 'https://xingyuan.beer/board/qq/qq-hot'),
    'qq_new': ('QQ 新歌', 'https://xingyuan.beer/board/qq/qq-new'),
    'qq_rise': ('QQ 飙升', 'https://xingyuan.beer/board/qq/qq-rise'),
    'kugou_hot': ('酷狗 TOP500', 'https://xingyuan.beer/board/kugou/kugou-hot'),
    'kugou_new': ('酷狗新歌', 'https://xingyuan.beer/board/kugou/kugou-new'),
    'kugou_rise': ('酷狗飙升', 'https://xingyuan.beer/board/kugou/kugou-rise'),
    'kuwo_hot': ('酷我热歌', 'https://xingyuan.beer/board/kuwo/kuwo-hot'),
    'kuwo_new': ('酷我新歌', 'https://xingyuan.beer/board/kuwo/kuwo-new'),
    'kuwo_rise': ('酷我飙升', 'https://xingyuan.beer/board/kuwo/kuwo-rise'),
    'apple_hot': ('Apple Music 热门', 'https://xingyuan.beer/board/apple/apple-hot'),
    'shazam_china': ('Shazam 中国识曲', SHAZAM_CHINA),
}
BGM = re.compile(r'伴奏|纯音乐|纯音|氛围|剪辑|降速|变速|加速|纯享|(?<![a-z])(?:bgm|dj|remix|slowed|sped[ -]?up)(?![a-z])', re.I)
EVIDENCE_GROUP = {
    'hot': '抖音系', 'rise': '抖音系', 'qishui': '抖音系',
    'netease': '网易云', 'qq': '腾讯音乐系', 'kugou': '腾讯音乐系', 'kuwo': '腾讯音乐系',
    'apple': 'Apple 系', 'shazam': 'Apple 系',
}
RISING_BOARDS = {'rise': 3, 'netease_rise': 2, 'kugou_rise': 1, 'qq_rise': 1, 'kuwo_rise': 1}
NEW_BOARDS = ('qishui_new', 'netease_new', 'qq_new', 'kugou_new', 'kuwo_new')
COVER_DISCOVERY = {
    'netease_share': (2, '近一小时站内分享排名，待核弹唱版本和片段。'),
    'netease_potential': (1, '潜力榜候选，待回查短视频和弹唱样本。'),
}


def identity(song):
    def normalized(text):
        value = unicodedata.normalize('NFKC', text).casefold()
        return ' '.join(value.split())

    return normalized(song['title']), tuple(sorted(normalized(artist) for artist in song['artists']))


def playable_rows(board):
    for song in board.get('tracks', []):
        url = song.get('url')
        if not isinstance(url, str):
            continue
        parsed = urlsplit(url)
        if parsed.scheme in {'http', 'https'} and parsed.hostname and song.get('artists'):
            yield song


def board_link(key, board):
    label, url = BOARDS[key]
    if board.get('scope') == 'public_web_preview':
        label += '（官网前段）'
    return label, board.get('board_url') or url


def make_song(records, boards, summary):
    links = []
    for key, song in records:
        label, url = board_link(key, boards[key])
        links.append({'label': label, 'rank': song['rank'], 'url': url})
    _, first = records[0]
    return {
        'title': first['title'], 'artist': '、'.join(first['artists']), 'ranks': links,
        'summary': summary, 'url': first['url'], 'playback': 'unchecked',
        'action': '原声页' if urlsplit(first['url']).path.startswith('/music/') else '曲目页',
    }


def evidence_groups(entries):
    return list(dict.fromkeys(EVIDENCE_GROUP[key.split('_')[0]] for key in entries
                              if key not in {'qq_douyin', 'netease_potential'}))


def change_signal(song, board):
    age_limit = timedelta(days=10 if board.get('cadence') == 'weekly' else 3)
    baseline = board.get('compared_at')
    if baseline:
        try:
            before, after = (datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                             for stamp in (baseline, board['captured_at']))
            if before.tzinfo is None or after.tzinfo is None or not timedelta(0) < after - before <= age_limit:
                return None
        except (TypeError, ValueError):
            return None
        previous = song.get('prev_rank')
        if type(previous) is int and previous > song['rank']:
            return ('gain', previous - song['rank'], before)
        if song.get('is_new') is True and previous is None:
            return ('new', 0, before)
    return None


def rising_summary(label, song, signal):
    prefix = f'{label}第 {song["rank"]} 名。'
    if signal:
        kind, magnitude, baseline = signal
        before = baseline.astimezone(BEIJING).strftime('%m-%d %H:%M')
        movement = f'上升 {magnitude} 位' if kind == 'gain' else '新进榜'
        return f'{prefix}较 {before} 快照{movement}。'
    return prefix


def prepare(raw):
    when = datetime.fromisoformat(raw['collected_at'].replace('Z', '+00:00'))
    if when.tzinfo is None:
        raise ValueError('取数记录缺少时区')
    original = {**raw['music'], **raw.get('music_support', {})}
    collected = {key: original[key] for key in BOARDS if original.get(key, {}).get('tracks')}
    charts, grouped = [], {}
    for key, board in collected.items():
        _, url = board_link(key, board)
        stale = board.get('status') == 'stale'
        name = board['name']
        if stale:
            name += '（旧快照）'
        elif board.get('scope') == 'public_web_preview':
            name += '（官网前段）'
        charts.append({
            'name': name, 'url': url, 'captured_at': board['captured_at'],
            'released_at': board.get('released_at') or '',
            'tracks': [{k: song[k] for k in ('rank', 'title', 'artists')} for song in board['tracks']],
        })
        if stale:
            continue
        for song in playable_rows(board):
            grouped.setdefault(identity(song), {}).setdefault(key, song)

    current = {key: board for key, board in collected.items() if board.get('status') != 'stale'}

    multi = []
    available = [(key, entries, evidence_groups(entries)) for key, entries in grouped.items() if not BGM.search(key[0])]
    available = [row for row in available if len(row[2]) >= 2]
    available.sort(key=lambda row: (
        not any(key in {'hot', 'rise', 'netease_share'} and song['rank'] <= 30 for key, song in row[1].items()),
        -len(row[2]), min(song['rank'] for song in row[1].values()),
    ))
    occupied = set()
    for song_id, entries, groups in available[:8]:
        ordered = sorted(entries.items(), key=lambda pair: (pair[0] in {'hot', 'rise', 'shazam_china'}, pair[1]['rank']))
        multi.append(make_song(ordered, current, f'同歌名、同歌手见于 {"、".join(groups)}。'))
        occupied.add(song_id)

    rising = []
    for key, limit in RISING_BOARDS.items():
        board = current.get(key, {})
        candidates = [(song, change_signal(song, board)) for song in playable_rows(board)
                      if identity(song) not in occupied and not BGM.search(song['title'])]
        candidates.sort(key=lambda row: (
            not (row[0]['rank'] <= 30 and row[1] and (row[1][0] == 'new' or row[1][1] >= 5)),
            row[0]['rank'],
        ))
        for song, signal in candidates[:limit]:
            rising.append(make_song([(key, song)], current, rising_summary(board['name'], song, signal)))
            occupied.add(identity(song))

    for key, (limit, reason) in COVER_DISCOVERY.items():
        candidates = [song for song in playable_rows(current.get(key, {}))
                      if identity(song) not in occupied and not BGM.search(song['title'])]
        for song in candidates[:limit]:
            rising.append(make_song([(key, song)], current, reason))
            occupied.add(identity(song))

    new_candidates = []
    for key in NEW_BOARDS:
        board = current.get(key, {})
        for song in playable_rows(board):
            if song['rank'] > 20 or identity(song) in occupied or BGM.search(song['title']):
                continue
            signal = change_signal(song, board)
            if signal and signal[0] == 'new':
                new_candidates.append((key, song, signal))
    new_count = 0
    for key, song, signal in sorted(new_candidates, key=lambda row: row[1]['rank']):
        song_id = identity(song)
        if song_id in occupied:
            continue
        rising.append(make_song([(key, song)], current, rising_summary(current[key]['name'], song, signal)))
        occupied.add(song_id)
        new_count += 1
        if new_count == 2:
            break

    bgm = []
    bgm_lists = [[(key, song) for song in playable_rows(current.get(key, {})) if BGM.search(song['title'])]
                 for key in ('rise', 'hot', 'qishui_hot', 'shazam_china', 'qishui_new')]
    for candidates in zip_longest(*bgm_lists):
        for key, song in (pair for pair in candidates if pair is not None):
            song_id = identity(song)
            if song_id not in occupied and len(bgm) < 7:
                bgm.append(make_song([(key, song)], current, '上榜名称带有配乐或剪辑版提示，可先试听核对。'))
                occupied.add(song_id)
        if len(bgm) == 7:
            break

    meme = raw.get('memes', {})
    sources = [{'label': '抖音弹唱搜索', 'url': 'https://www.douyin.com/search/%E5%BC%B9%E5%94%B1'},
               {'label': 'B 站音乐二创榜', 'url': 'https://www.bilibili.com/v/popular/music'},
               {'label': '抖音低粉作品线索', 'url': 'https://okdata.online/zh/tools/hot-search/douyin/videos-low-fan/'},
               {'label': '抖音创作者中心', 'url': 'https://creator.douyin.com/'},
               {'label': '抖音热榜', 'url': 'https://www.douyin.com/share/billboard'},
               {'label': '抖音挑战榜', 'url': 'https://xingyuan.beer/board/douyin/douyin-challenge'}]
    notes = []
    for kind in ('weekly', 'daily'):
        source = meme.get(kind, {})
        if not source:
            continue
        name = source['name']
        value = {'unavailable': '暂未取到', 'no_new': '已读取，本轮无新增'}.get(source['status'], '已读取，待核原帖')
        notes.append(f'{name}：{value}。')
        sources.append({'label': name, 'url': source['source']})
    unavailable = [BOARDS[k][0] for k in original if k in BOARDS and k not in collected]
    music_note = f'本轮可用 {len(current)} 张音乐榜。试听状态等待实查。' if current else '本轮暂未取得可用音乐榜。'
    stale = [BOARDS[key][0] for key in collected if key not in current]
    if stale:
        music_note += '旧快照仅供回看：' + '、'.join(stale) + '。'
    if unavailable:
        music_note += '缺数：' + '、'.join(unavailable) + '。'
    video_note = '优先核对弹唱原帖、作者近期同类作品及点歌评论，并记录同一时点的赞评藏转。'
    video_board = raw.get('video', {}).get('bilibili_fallback', {})
    if video_board.get('entries'):
        sources.append({'label': '飞瓜 B 站音乐日榜线索', 'url': video_board['source']})
        covers = sum(bool(row.get('cover_candidate')) for row in video_board['entries'])
        if covers:
            video_note += f'本轮 B 站日榜有 {covers} 条演唱类线索待核。'
    return {
        'date': when.astimezone(BEIJING).date().isoformat(), 'updated_at': when.isoformat(),
        'music': {'groups': {'multi': multi, 'rising': rising, 'bgm': bgm}, 'charts': charts, 'note': music_note},
        'topics': {'items': [], 'note': '候选等待核对原帖、近期热度和跟进理由。'},
        'videos': {'items': [], 'note': video_note},
        'sources': sources, 'notes': notes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        report = prepare(json.loads(args.input.read_text(encoding='utf-8')))
        with args.output.open('x', encoding='utf-8') as file:
            print(json.dumps(report, ensure_ascii=False, indent=2), file=file)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f'准备日报草稿失败：{error}', file=sys.stderr)
        return 1
    print(args.output.resolve())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
