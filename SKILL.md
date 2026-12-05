---
name: chuhuli-dabing-music-monitor
display_name: 热点音乐监视所（大冰的小屋）
display_name_en: Music Trend Monitor (Da Bing’s Cabin)
description: 面向音乐发烧友和音乐、翻唱、弹唱博主。输入「热点」或技能名，追踪抖音、汽水音乐和网易云音乐的热搜歌曲与音乐话题，比较曲目和现场视频的日内热度变化，查找全国大冰的小屋当天发布的抖音人气作品，生成可按日期回看的日报。
description_zh: 音乐热点工作台，适合音乐发烧友及音乐、翻唱、弹唱博主。每日汇总抖音、汽水音乐和网易云音乐的热搜歌曲、弹唱与翻唱话题、升温曲目和现场视频热度，按公开点赞数精选全国大冰的小屋门店、驻唱和观众当天发布的抖音作品。
description_en: A daily music trend dashboard for music enthusiasts, cover artists, and acoustic performers. Follow trending songs and topics on Douyin, Qishui Music, and NetEase Cloud Music, compare gains for songs and performance videos, and discover popular public Douyin posts from Da Bing’s Cabin venues, resident musicians, and audiences across China.
examples_zh:
  - 生成今天的音乐热点日报，看看哪些歌值得弹唱。
  - 查看今天大冰的小屋有哪些热门现场，附抖音原帖。
examples_en:
  - Find rising songs for an acoustic cover today.
  - Show today's most-liked verified public Douyin posts about Da Bing’s Cabin.
version: 1.0.0
author: 大冰的小屋楚狐狸
---


# 热点音乐监视所（大冰的小屋）

工作台使用一个 HTML 文件和按日期保存的日报。「弹唱热报」首页以立方体画廊呈现多榜热歌、飙升新声、当天热词与话题、弹唱现场、热点音乐监视所（大冰的小屋）。栏目配图内嵌在 HTML 中，标题和榜位取自所选日期。音乐、话题、弹唱现场和热点音乐监视所（大冰的小屋）四个详情栏保留原始来源和复核状态。

收到启动口令「热点」时，直接按下方流程生成或更新当天的日报，并打开生成的「热点监控工作台.html」。口令附带日期或其他要求时，按用户指定的内容执行。


面向希望扩大受众的弹唱创作者。热歌与话题并列展示抖音、汽水音乐和网易云音乐，B 站用于核实翻唱、原创和弹唱原帖。每轮先找能唱的起势新歌、近期翻红的老歌、观众主动求的歌，再找同类作品与可连续更新的栏目样本。按 [弹唱账号信源优先级](references/sources.md#弹唱账号信源优先级) 查证。声线、乐器和账号阶段以用户提供的信息为准。

## 跑日报

1. 在用户当前工作目录保存工作台和日报归档。命令中的 scripts/ 均指本技能目录下的脚本，从工作目录运行时请换成实际脚本路径。临时取数和草稿使用不同的新文件。脚本用本项目的 `scripts/`。
2. 开始时运行 `python3 -B scripts/daily_music.py sample --workspace .`，把当日本地快照保存在「监控采样/YYYY-MM-DD」。随后跑 `scripts/hotspots.py collect --music-support --bilibili-candidates --output <取数.json>`，再跑 `scripts/prepare.py --input <取数.json> --output <草稿.json>`。收集脚本需要联网；已有专用双榜或热梗进度时，按需通过 `--music-state`、`--meme-state` 只读使用。
3. 按下列标准编辑草稿。遇到平台缺数、未核准、无合格项，各写真实状态。已有同一天的归档时先比较新旧证据，尽量保留当天已核内容，按原帖或同一歌手的同版本去重。新取数失败时保留有效旧值和原时间，并标明本轮状态。
4. 发布前复采一次 `python3 -B scripts/daily_music.py sample --workspace .`。当天只有一次采样时，在首批原帖取数结束至少两分钟后复采；已有同日基线时可直接比较。用 `python3 -B scripts/daily_music.py enrich --workspace . --input <已核草稿.json> --output <日报.json>` 生成最终稿，再运行 `scripts/workbench.py validate --input <日报.json>` 和 `scripts/workbench.py publish --workspace <输出目录> --input <日报.json> --cabin <小屋.json>`。检查生成的「热点监控工作台.html」能显示当天画廊和四栏详情，视频四项和数据时间齐全。单改历史内容时可以编辑对应日期后用同一入口重新发布。查日期用 `list --workspace <输出目录>`。
5. 早晚播报都在当前聊天直接发布。标题写明日期、期别和本轮最值得听的一首歌或最有依据的一条线索。用带 Pillow 的 Python 运行 `scripts/edition_cover.py --report 日报归档/YYYY-MM-DD.json --section multi --position 1`，按头条实际所在栏目和顺序替换参数。当天十首选 `daily`，热词选 `words`，其余栏目可选 `multi`、`rising`、`bgm`、`topics`、`videos`、`cabin`，序号从 1 开始。聊天封面需要 Pillow 和已安装的中文字体。脚本根据该条记录和采集时间排版本期封面。用 Markdown 图片语法和脚本返回的绝对路径在聊天中展示封面。摘要给出实取榜数、本轮变化和可核验的榜位或原帖链接，末尾链接到「热点监控工作台.html」。如果所有栏目都没有可核实的头条，写明本轮状态和上次可用数据时间。

## 三平台与当天两份十条榜单

以北京时间自然日为窗口。热歌按抖音、汽水音乐、网易云音乐分列，标明观测时间和平台榜期。话题包含当天的抖音热搜与接唱挑战、网易云官方音乐热搜词、汽水公开曲评里的演唱需求，以及汽水热歌和网易云热搜交叉出现的歌曲选题。引用原帖或源榜；跨平台选题标明推导依据。

「当天升温曲目」每天目标 10 首不同的歌，收弹唱、翻唱或有创作署名的原创。分别核对同一原帖的播放增量、汽水同曲目的收藏增量和同平台同版本的榜位上升，各写原始单位和时间窗。各类信号分别排序后交替展示。「弹唱现场」每天另选 10 条增长靠前的演唱或原创原帖，用当天两个实测读数展示增量，注明原始发布日期和赞评藏转。两份榜单可以引用同一作品。早晚更新同一张日榜，保留当天已核资料及时间。证据不足时显示实收条数和缺数来源。

## 热点音乐监视所（大冰的小屋）

每轮同时查「大冰的小屋」「大冰小屋」，结合城市、分舵、驻唱、打卡与观众现场找新作者及视频、图文。把新发现的完整作品链接逐条用 `--url` 传给 `python3 -B scripts/cabin.py --workspace . --date YYYY-MM-DD --output <小屋.json>`。脚本也复查已知作者的近期作品。对于靠门店定位或现场画面确认的内容，以及需在抖音页面读取的图文，按[日报字段](references/workbench.md)通过 `--verified <手核作品数组.json>` 补录。在公开原帖核对作者、内容、发布时间与点赞数。旧帖可以帮助发现作者。入榜时间从所选日期北京时间零点起，同一抖音作品只计一次，在已核实的当日样本中取点赞最高的十条。

随主日报合并发布。单独更新已有日报时用 `python3 -B scripts/workbench.py publish --workspace . --cabin <小屋.json>`。早晚报写明小屋榜实收数，有入榜作品时附第一名和原帖链接。若公开搜索或原帖缺数，写明已核作者、作品页数和核对时间。

## 栏目选取

- **音乐。** 正文直接列多榜热门、飙升与新进、BGM 三组。优先看抖音原声、飙升榜和网易云实时分享榜，用听歌榜、Shazam 和新弹唱原帖核查。每首优先推荐曲写清起势、老歌翻红或点歌依据，以及听辨出的主歌、副歌或桥段。只在核查过时写演唱适配。匹配歌名、歌手、版本，再对比榜位。涨跌写明比较时间，同源镜像和同集团榜单按 [来源表](references/sources.md) 去重。网页进度推进才记为本轮实播。前次实播标出时间和版本。未实播的入口写「曲目页」或「原声页」。
- **话题。** 优先查评论区点歌、求完整版、求某版和能用弹唱接住的话题。保留近期代表原帖及同一时点的互动读数，写清跟进机会。通用热梗只在有演唱需求或可核实的弹唱样本时入选。大盘热度和原帖互动分别标注。
- **视频。** 先看同体量创作者的近期弹唱，再看连续有效的栏目样本。核对发布日期、作者近期同类作品基线和原帖赞评藏转。低粉榜只提供线索，公开互动用于判断作品表现。涨粉用有权限的账号后台数据或明确的账号涨粉榜周期数据，单帖归因需有单帖数据。原帖读数缺项时留在候选，缺项不填 0。优先单人可还原的演唱形式，依赖大场面、明星或团体的样本作为栏目参考。已报复核与本轮新入选分开。不给拍摄卡。

手查入口见[来源表](references/sources.md)。日报字段和风格设置见[工作台说明](references/workbench.md)。

## 改风格与看历史

同一工作台按日期切换当天内容。只改外观时，在输出目录调整「工作台风格.json」，再运行 `scripts/workbench.py rebuild --workspace <输出目录>`。可直接按自然语言要求改成浅色、换强调色、换字形、切紧凑或单列，归档继续按日期复用。需要更深入的排版修改时，编辑该项目自己的工作台模板副本，通过 `rebuild --template <模板路径>` 生成。
