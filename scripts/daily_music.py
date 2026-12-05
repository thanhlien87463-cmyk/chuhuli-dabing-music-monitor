"""Take dated public music observations and enrich the morning/evening workbench."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
from urllib.parse import quote
from urllib.request import Request, urlopen

from hotspots import BEIJING, CHART_URLS, netease_cover_chart


BILI_RANK = 'https://api.bilibili.com/x/web-interface/ranking/v2?rid=1003&type=all'
DY_WORDS = 'https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/'
NE_WORDS = 'https://music.163.com/api/search/hot?type=1111'
CHARTS = {
    ('douyin','music_hot'): ('抖音','热歌榜','https://xingyuan.beer/board/douyin/douyin-music-hot'),
    ('douyin','music_rise'): ('抖音','音乐飙升榜','https://xingyuan.beer/board/douyin/douyin-music-rise'),
    ('qishui','热歌榜'): ('汽水音乐','热歌榜','https://xingyuan.beer/board/qishui/qishui-hot'),
    ('qishui','新歌榜'): ('汽水音乐','新歌榜','https://xingyuan.beer/board/qishui/qishui-new'),
    ('netease','3778678'): ('网易云音乐','热歌榜','https://music.163.com/discover/toplist?id=3778678'),
    ('netease','19723756'): ('网易云音乐','飙升榜','https://music.163.com/discover/toplist?id=19723756'),
    ('netease','3779629'): ('网易云音乐','新歌榜','https://music.163.com/discover/toplist?id=3779629'),
}
SING = re.compile(r'弹唱|翻唱|清唱|合唱|接唱|串烧|演唱会|戏腔|和声|歌手|副歌|原创歌曲')
SKIP = re.compile(r'盘点|解析|歌单|混剪|鉴赏|锐评|采访|播客|音乐反应|教学|reaction|AI MV大赛',re.I)
TYPE = [('弹唱',r'弹唱'),('翻唱',r'翻唱|清唱|合唱|接唱|covered by|cover\b'),('原创',r'原创曲|原创歌曲|原创音乐|本家投稿|VOCALOID Original'),('演唱现场',r'演唱现场|演唱会|音乐现场|开麦|声生不息|舞台')]
BILI = 'https://www.bilibili.com/video/'


def moment():
    return datetime.now(BEIJING).isoformat(timespec='seconds')


def local_time(value):
    return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(BEIJING)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def fetch(url):
    request = Request(url, headers={'User-Agent':'Mozilla/5.0'})
    with urlopen(request,timeout=12) as response:
        return json.load(response)


def record(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8', delete=False) as stream:
        json.dump(obj, stream, ensure_ascii=False, separators=(',',':'))
    Path(stream.name).replace(path)


def collect_post(row):
    bv=row['bvid']
    if not re.fullmatch(r'BV[A-Za-z0-9]{10}',bv) or SKIP.search(row['title']):
        return None
    data=fetch('https://api.bilibili.com/x/web-interface/view/detail?bvid='+bv)
    if data.get('code') != 0:
        raise ValueError(str(data.get('message')))
    post=data['data']['View']
    if post['bvid']!=bv: raise ValueError('原帖编号不符')
    tags=[t['tag_name'] for t in (data['data'].get('Tags') or [])]
    if any(t in ('音乐考古学','音乐电台') for t in tags) or re.search(r'音乐会.*录播|演唱会.*vlog',post['title'],re.I):
        return None
    desc=' '.join([post['title'],*tags])
    kind=next((name for name,pattern in TYPE if re.search(pattern,desc,re.I)),None)
    if not kind: return None
    title=post['title']
    names=re.findall(r'《([^》]+)》',title)
    tagged=next((re.fullmatch(r'发现《(.+)》',t) for t in tags if t.startswith('发现《') and t.endswith('》')),None)
    song=(names[-1] if names else tagged.group(1) if tagged else '')
    if not song and re.search(r'翻唱|covered by|本家投稿|原创曲',title,re.I):
        song=re.sub(r'【[^】]*】|「翻唱」|(?i:covered by).*','',title).strip(' 「」') or title
    if not song: return None
    if '本家投稿' in title and ' / ' in song:
        song=song.split(' / ',1)[0]
    stats=post['stat']
    values={k:stats[k] for k in ('view','like','reply','favorite','share')}
    if any(type(v) is not int or v<0 for v in values.values()): return None
    return dict(bvid=bv,title=title,song=song,kind=kind,author=post['owner']['name'],
                published_at=datetime.fromtimestamp(post['pubdate'],BEIJING).isoformat(timespec='seconds'),
                checked_at=moment(),**values)


def qishui_track(row):
    url=row['url']
    if not url.startswith('https://music.douyin.com/qishui/share/track?track_id='):
        raise ValueError('缺少汽水曲目页')
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=10) as response:
        html=response.read().decode()
    payload=json.JSONDecoder().raw_decode(html.split('_ROUTER_DATA = ',1)[1])[0]
    data=payload['loaderData']['track_page']['audioWithLyricsOption']
    if str(data['track_id'])!=url.rsplit('=',1)[-1]:
        raise ValueError('汽水曲目编号不符')
    info=data['trackInfo']
    stats=info['stats']
    at=moment()
    topic_comments=[]
    for comment in data.get('commentsStruct',{}).get('comments',[]):
        pub=datetime.fromtimestamp(comment['time_created'],BEIJING).isoformat()
        signal=re.search(r'弹唱|翻唱|清唱|求完整版|求谱|合唱|接唱',comment['content'])
        if pub[:10]==at[:10] and signal:
            topic_comments.append((signal.group(),pub))
    return dict(title=data['trackName'],artist=data['artistName'],url=url,at=at,
                credits=[v['name'] for role in ('composers','lyricists') for v in (info.get('song_maker_team') or {}).get(role,[]) if v.get('name')],
                saves=stats['count_collected'],comments=stats['count_comment'],topics=topic_comments)


def sample(workspace):
    start=moment()
    result=dict(at=start,charts={},posts={},ineligible=[],qishui={},words=[],errors=[])
    def problem(source, exc):
        result['errors'].append(f'{source}：{exc}')
    try:
        boards=fetch(CHART_URLS[0])['boards']
        for b in boards:
            key=b['platform'],b['board']
            if key in CHARTS:
                platform,name,url=CHARTS[key]
                result['charts'][url]=dict(platform=platform,name=name,at=b['captured_at'],release=b.get('released_at') or '',
                    rows=[dict(title=s['title'],artist='、'.join(s['artists']),rank=s['rank'],url=s['url']) for s in b['tracks'] if s.get('url') and s.get('artists') and s.get('rank')])
            if key==('douyin','challenge'):
                for s in b['tracks']:
                    if SING.search(s['title']):
                        result['words'].append(dict(platform='抖音',word=s['title'],kind='挑战榜',metric=f"第 {s['rank']} 名",at=b['captured_at'],url=s.get('url') or 'https://xingyuan.beer/board/douyin/douyin-challenge',source='https://xingyuan.beer/board/douyin/douyin-challenge'))
    except (OSError,KeyError,ValueError,TypeError) as e: problem('三平台榜单快照',e)
    try:
        from datetime import timedelta
        now=datetime.now(BEIJING)
        board=netease_cover_chart(now,18176153161,'实时分享榜',timedelta(hours=4))
        if board['status']=='available':
            result['charts'][board['board_url']]=dict(platform='网易云音乐',name='实时分享榜',at=board['captured_at'],release=board['released_at'],
                rows=[dict(title=s['title'],artist='、'.join(s['artists']),rank=s['rank'],url=s['url']) for s in board['tracks']])
    except (OSError,KeyError,ValueError,TypeError) as e: problem('网易云实时分享榜',e)
    try:
        hot=fetch(DY_WORDS)
        asof=datetime.strptime(hot['active_time'],'%Y-%m-%d %H:%M:%S').replace(tzinfo=BEIJING).isoformat()
        for i,row in enumerate(hot['word_list'],1):
            if SING.search(row['word']):
                result['words'].append(dict(platform='抖音',word=row['word'],kind='热搜',metric=f"第 {i} 名 · 热度 {row['hot_value']:,}",at=asof,url='https://www.douyin.com/search/'+quote(row['word']),source=DY_WORDS))
    except (OSError,KeyError,ValueError,TypeError) as e: problem('抖音热搜',e)
    try:
        keys=fetch(NE_WORDS)['result']['hots']
        for s in keys:
            word=s['first']
            result['words'].append(dict(platform='网易云音乐',word=word,kind='热搜词',metric='出现在官方热搜词表',at=moment(),url='https://music.163.com/#/search/m/?s='+quote(word),source=NE_WORDS))
    except (OSError,KeyError,ValueError,TypeError) as e: problem('网易云热搜',e)
    tracks={s['url']:s for board in result['charts'].values() if board['platform']=='汽水音乐' for s in board['rows'][:8]}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(qishui_track,s) for s in tracks.values()]
        for job in jobs:
            try:
                track=job.result()
                result['qishui'][track['url']]=track
                for signal,pub in track['topics']:
                    result['words'].append(dict(platform='汽水音乐',word=track['title']+' · '+signal,kind='当天曲评',
                        metric='公开曲评提到'+signal,at=pub,url=track['url'],source=track['url']))
            except (OSError,KeyError,ValueError,IndexError,TypeError) as e: problem('汽水曲目页',e)
    try:
        listing=fetch(BILI_RANK)['data']['list']
        # The overall music chart includes commentary and compilations. Check original post tags.
        candidates=[r for r in listing if not SKIP.search(r['title']) and
                    (r.get('tid') in (28,29,30,31,59) or SING.search(r['title']) or '《' in r['title'] or 'covered' in r['title'].lower())][:65]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs=[pool.submit(collect_post,row) for row in candidates]
            errors=0
            for row,job in zip(candidates,jobs):
                try: post=job.result()
                except (OSError,ValueError,TypeError,KeyError): errors+=1;continue
                if post: result['posts'][post['bvid']]=post
                else: result['ineligible'].append(row['bvid'])
            if errors: problem('B站原帖',f'{errors} 条未返回完整数据')
    except (OSError,KeyError,TypeError,ValueError) as e: problem('B站音乐区榜',e)
    path=workspace/'监控采样'/start[:10]/(start[11:19].replace(':','')+'.json')
    record(path,result)
    print(path.resolve(),len(result['posts']),'条作品',len(result['words']),'条热词',result['errors'])
    return result


def normalized(value):
    return ''.join(unicodedata.normalize('NFKC',value).casefold().split())


def range_label(start,end):
    return start[11:19]+'–'+end[11:19]


def measurement(start,end,earlier,later,unit):
    seconds=(local_time(end)-local_time(start)).total_seconds()
    if start[:10]!=end[:10] or seconds<120 or later<=earlier: return None
    return dict(start=start,end=end,before=earlier,after=later,unit=unit,
                delta=later-earlier,per_hour=(later-earlier)*3600/seconds)


def observed(history, section, key, day, field, unit, date_field):
    rows=[s.get(section,{}).get(key) for s in history]
    rows=[v for v in rows if v and v[date_field][:10]==day]
    if len(rows)<2: return None
    # Prefer the longest observed interval; don't extrapolate a total for the whole day.
    last=rows[-1]
    for first in rows[:-1]:
        m=measurement(first[date_field],last[date_field],first[field],last[field],unit)
        if m: return m
    return None


def pick_songs(pools):
    selected=[]
    seen=set()
    while any(pools) and len(selected)<10:
        for pool in pools:
            while pool and len(selected)<10:
                row=pool.pop(0)
                key=normalized(row['song'])
                if key not in seen:
                    selected.append(row)
                    seen.add(key)
                    break
    return selected


def enrich(report,workspace):
    day=report['date']
    snapshots=[read(p) for p in sorted((workspace/'监控采样'/day).glob('*.json'))]
    if not snapshots: raise ValueError('请先运行当天采样')
    latest=snapshots[-1]
    prior_path=workspace/'日报归档'/(day+'.json')
    prior=read(prior_path) if prior_path.exists() else {}
    if prior.get('daily') and prior['daily']['as_of']>max([latest['at'],*[p['checked_at'] for p in latest['posts'].values()],*[t['at'] for t in latest.get('qishui',{}).values()]]):
        raise ValueError('工作台已有较新采样，请用新快照再生成')
    boards,words,posts,qtracks={},{},{},{}
    ineligible=set()
    for sample_ in snapshots:
        boards.update({k:v for k,v in sample_['charts'].items() if v['at'][:10]==day})
        for w in sample_['words']:
            if w['at'][:10]==day: words[(w['platform'],w['word'])]=w
        for key in sample_.get('ineligible',[]):
            posts.pop(key,None)
            ineligible.add(key)
        ineligible.difference_update(sample_['posts'])
        posts.update({k:v for k,v in sample_['posts'].items() if v['checked_at'][:10]==day})
        qtracks.update({k:v for k,v in sample_.get('qishui',{}).items() if v['at'][:10]==day})
    # A song in the official hot-search list is relevant when a music chart or a verified
    # performance independently identifies it. This removes artist-only and general queries.
    song_keys={normalized(row['title']) for b in boards.values() for row in b['rows']}
    song_keys.update(normalized(p['song']) for p in posts.values())
    words={k:w for k,w in words.items() if w['kind']!='热搜词' or normalized(w['word']) in song_keys}
    net_words={normalized(w['word']):w for w in words.values() if w['platform']=='网易云音乐'}
    platform_rows={}
    for url,b in boards.items():
        if b['name']!='热歌榜': continue
        platform_rows[b['platform']]=dict(url=url,at=b['at'],release=b['release'],rows=b['rows'][:5])
        if b['platform']!='汽水音乐': continue
        for s in b['rows'][:30]:
            same=net_words.get(normalized(s['title']))
            if same:
                words[('汽水音乐',s['title'])]=dict(platform='汽水音乐',word=s['title'],kind='跨平台选题词',
                    metric=f"汽水热歌第 {s['rank']} 名 · 网易云热搜词",at=b['at'],url=s['url'],source=same['source'],board=url)
    video_rows=[]
    previous_videos={v['url']:v for v in (
        prior.get('videos',{}).get('earlier',[]) + prior.get('videos',{}).get('items',[]) + report['videos']['items']
    )}
    for key,p in posts.items():
        if p['kind'] not in ('弹唱','翻唱','原创'): continue
        m=observed(snapshots,'posts',key,day,'view','播放','checked_at')
        if not m: continue
        url=BILI+key+'/'
        note=f"{p['kind']}《{p['song']}》 · {range_label(m['start'],m['end'])} 播放从 {m['before']:,} 到 {m['after']:,}，增加 {m['delta']:,}。"
        video_rows.append(dict(title=p['title'],author=p['author'],song=p['song'],kind=p['kind'],platform='B站',
            checked_at=p['checked_at'],published_at=p['published_at'],url=url,likes=p['like'],comments=p['reply'],
            saves=p['favorite'],shares=p['share'],reason=note,growth=m,status='reviewed' if url in previous_videos else 'new'))
    # Keep a verified earlier observation if the platform is unavailable in this pull.
    measured_urls={v['url'] for v in video_rows}
    video_rows.extend(v for url,v in previous_videos.items() if url not in measured_urls and url.rstrip('/').rsplit('/',1)[-1] not in ineligible and v.get('growth',{}).get('end','')[:10]==day)
    video_rows.sort(key=lambda v:-v['growth']['per_hour'])
    videos=pick_songs([list(video_rows)])
    qgains=[]
    for url,t in qtracks.items():
        m=observed(snapshots,'qishui',url,day,'saves','收藏','at')
        if not m: continue
        kind=next((k for k in ('弹唱','翻唱') if k in t['title']),None)
        if not kind and normalized(t['artist']) in {normalized(n) for n in t.get('credits',[])}: kind='原创'
        if not kind: continue
        qgains.append(dict(song=t['title'],artist=t['artist'],kind=kind,platform='汽水音乐',url=url,growth=m,
            detail=f"收藏从 {m['before']:,} 到 {m['after']:,}，增加 {m['delta']:,}"))
    qgains.sort(key=lambda s:-s['growth']['per_hour'])
    # Compare like-for-like chart positions only across different, same-day observations.
    rank_gains=[]
    by_version={(normalized(t['title']),normalized(t['artist'])):t for t in qtracks.values()}
    for url,b in boards.items():
        first=next((s['charts'][url] for s in snapshots if url in s['charts'] and
                    s['charts'][url]['at'][:10]==day and s['charts'][url]['at']<b['at']),None)
        if not first: continue
        ranks={r['url']:r for r in first['rows']}
        for r in b['rows']:
            before=ranks.get(r['url'])
            if not before or r['title']!=before['title'] or r['artist']!=before['artist'] or before['rank']<=r['rank']: continue
            kind=next((k for k in ('翻唱','弹唱') if k in r['title']),None)
            q=by_version.get((normalized(r['title']),normalized(r['artist'])))
            if not kind and q and normalized(r['artist']) in {normalized(n) for n in q.get('credits',[])}: kind='原创'
            if not kind: continue
            gain=before['rank']-r['rank']
            rank_gains.append(dict(song=r['title'],artist=r['artist'],kind=kind,platform=b['platform'],url=r['url'],
                source=url,growth=dict(start=first['at'],end=b['at'],delta=gain,unit='榜位'),
                detail=f"{b['name']}从第 {before['rank']} 到第 {r['rank']}，上升 {gain} 位"))
    rank_gains.sort(key=lambda s:-s['growth']['delta'])
    vsongs=[dict(song=v['song'],artist=v['author'],kind=v['kind'],platform=v['platform'],url=v['url'],growth=v['growth'],
                 detail=f"作品播放增加 {v['growth']['delta']:,}") for v in video_rows]
    songs=pick_songs([qgains,rank_gains,vsongs])
    for v in prior.get('daily',{}).get('songs',[]):
        if len(songs)>=10: break
        if v['growth']['end'][:10]==day and all(normalized(x['song'])!=normalized(v['song']) for x in songs): songs.append(v)
    asof=max([latest['at'],*[p['checked_at'] for p in posts.values()],*[t['at'] for t in qtracks.values()]])
    report['daily']=dict(as_of=asof,words=list(words.values()),songs=songs,platforms=platform_rows,errors=latest['errors'])
    report['updated_at']=max(report['updated_at'],asof)
    # Preserve manual verifications and their original timestamps across morning/evening runs.
    for group,entries in report['music']['groups'].items():
        old=prior.get('music',{}).get('groups',{}).get(group,[])
        verified={v['url']:v for v in old if v['playback'] in ('verified','earlier')}
        for item in entries:
            if item['url'] in verified:
                saved=verified.pop(item['url'])
                item.update(playback='earlier',action=saved['action'],summary=saved['summary'])
        entries.extend(verified.values())
    topic_posts={v['url']:v for v in prior.get('topics',{}).get('items',[])}
    topic_posts.update((v['url'],v) for v in report['topics']['items'])
    report['topics']['items']=list(topic_posts.values())
    sources={s['url']:s for s in prior.get('sources',[])}
    sources.update((s['url'],s) for s in report['sources'])
    report['sources']=list(sources.values())
    report['topics']['note']='热搜和挑战列出当天观察到的话题。跨平台选题词同时出现在汽水热歌榜和网易云热搜。'
    report['videos'].update(items=videos,note=f"已核 {len(videos)}/10 条。按当天同一原帖的实测播放增速排序，保留作品原始发布日期。")
    current_urls={v['url'] for v in videos}
    report['videos']['earlier']=[v for url,v in previous_videos.items() if url not in current_urls
        and url.rstrip('/').rsplit('/',1)[-1] not in ineligible]
    returned={c['url'] for c in report['music']['charts']}
    for c in prior.get('music',{}).get('charts',[]):
        if c['url'] not in returned:
            report['music']['charts'].append({**c,'name':c['name'].removesuffix('（上轮快照）')+'（上轮快照）'})
    return report


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action',choices=['sample','enrich'])
    cli.add_argument('--workspace',type=Path,default=Path('.'))
    cli.add_argument('--input',type=Path)
    cli.add_argument('--output',type=Path)
    args=cli.parse_args()
    if args.action=='sample': sample(args.workspace)
    else:
        if not args.input or not args.output: cli.error('enrich 需要 --input 和 --output')
        record(args.output,enrich(read(args.input),args.workspace))
        print(args.output)
