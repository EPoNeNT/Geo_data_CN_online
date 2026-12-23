"""Report scope, analysis groups, observation periods and labels."""
from datetime import date
from pathlib import Path

GREATER_CHINA_COUNTRIES = ("China", "Hong Kong", "Macao", "Taiwan")
PLAYER_ENGAGEMENT_LOG_TYPES = ("Found it", "Didn't find it", "Attended")
DEFAULT_OUTPUT_DIR = Path("analysis") / "cohort-dashboard"
DEFAULT_COHORT_START = date(2017, 1, 1)
CITY_COHORT_TOP_N = 15
MULTI_CITY_LABEL = "同日多城市"
UNKNOWN_CITY_LABEL = "未知城市"
NO_POST_REGISTRATION_ACTIVITY_LABEL = "注册后无有效活动"
CACHE_TYPE_LABELS = {
    2: "Traditional",
    3: "Multi-cache",
    4: "Virtual",
    5: "Letterbox Hybrid",
    6: "Event",
    8: "Mystery/Puzzle",
    11: "Webcam",
    12: "Locationless",
    13: "CITO",
    137: "EarthCache",
    1858: "Wherigo",
    3653: "Community Celebration Event",
}


VIDEO_PUBLICATIONS = (
    {
        "bvid": "BV1u14y1D7p6",
        "title": "我玩到了现实版塞尔达！34个宝藏在杭州山里没人挖？",
        "publishedAt": "2023-06-14",
        "views": 951000,
        "viewsAsOf": "2026-09-10",
        "url": "https://www.bilibili.com/video/BV1u14y1D7p6/",
        "creator": "2023年视频UP主",
    },
    {
        "bvid": "BV1wZ4RzjE2P",
        "title": "这片树林，藏着全东莞仅有的两个宝藏",
        "publishedAt": "2025-08-06 11:00:00",
        "views": 4260689,
        "viewsAsOf": "2026-09-11",
        "url": "https://www.bilibili.com/video/BV1wZ4RzjE2P/",
        "creator": "特能斯Terrence",
    },
    {
        "bvid": "BV1B1ttzYEv2",
        "title": "320万人看过，很多人说我错过了一个宝藏？！",
        "publishedAt": "2025-08-09 19:32:31",
        "views": 1461570,
        "viewsAsOf": "2026-09-11",
        "url": "https://www.bilibili.com/video/BV1B1ttzYEv2/",
        "creator": "特能斯Terrence",
    },
    {
        "bvid": "BV1ZivczgEvt",
        "title": "导航失灵+迷路：亲历最复杂的城中村",
        "publishedAt": "2025-08-26 11:09:42",
        "views": 64707,
        "viewsAsOf": "2026-09-11",
        "url": "https://www.bilibili.com/video/BV1ZivczgEvt/",
        "creator": "特能斯Terrence",
    },
    {
        "bvid": "BV1gMaAz4EfT",
        "title": "840万人看过的后续！高手剧透宝藏点！",
        "publishedAt": "2025-09-02 13:28:19",
        "views": 161146,
        "viewsAsOf": "2026-09-11",
        "url": "https://www.bilibili.com/video/BV1gMaAz4EfT/",
        "creator": "特能斯Terrence",
    },
    {
        "bvid": "BV1rxnMzFEZy",
        "title": "我在深圳藏了个大宝藏，看谁能找到…",
        "publishedAt": "2025-09-26 17:30:00",
        "views": 110796,
        "viewsAsOf": "2026-09-11",
        "url": "https://www.bilibili.com/video/BV1rxnMzFEZy/",
        "creator": "特能斯Terrence",
    },
    {
        "bvid": "BV1r2sozyEX5",
        "title": "都来看看是谁！",
        "publishedAt": "2025-10-25 15:49:33",
        "views": 8906,
        "viewsAsOf": "2026-09-11",
        "url": "https://www.bilibili.com/video/BV1r2sozyEX5/",
        "creator": "特能斯Terrence",
    },
    {
        "bvid": "BV1yMSMBXEJy",
        "title": "跑遍广州3个地方，终于解开谜题找到宝藏！",
        "publishedAt": "2025-11-27 19:00:00",
        "views": 30372,
        "viewsAsOf": "2026-09-11",
        "url": "https://www.bilibili.com/video/BV1yMSMBXEJy/",
        "creator": "特能斯Terrence",
    },
)


INSIGHT_RATE_FIELDS = {
    "firstFindD7Rate": ("firstFindD7", "eligibleD7"),
    "firstFindD30Rate": ("firstFindD30", "eligibleD30"),
    "firstFindD90Rate": ("firstFindD90", "eligibleD90"),
    "finds10D90Rate": ("finds10D90", "eligibleD90"),
    "activeD30Rate": ("activeD30", "eligibleActiveD30"),
    "activeD90Rate": ("activeD90", "eligibleActiveD90"),
    "activeM1Rate": ("activeM1", "eligibleActiveM1"),
    "activeM2Rate": ("activeM2", "eligibleActiveM2"),
    "activeM3Rate": ("activeM3", "eligibleActiveM3"),
    "activeM6Rate": ("activeM6", "eligibleActiveM6"),
    "activeM12Rate": ("activeM12", "eligibleActiveM12"),
    "activeLast30Rate": ("activeLast30", "validUsers"),
}


DT_BUCKETS = (
    ("1.0_1.5", "1.0–1.5", 1.0, 1.5),
    ("2.0_2.5", "2.0–2.5", 2.0, 2.5),
    ("3.0_3.5", "3.0–3.5", 3.0, 3.5),
    ("4.0_5.0", "4.0–5.0", 4.0, 5.0),
)


EARLY_PATHWAY_DEFINITIONS = (
    ("none", "30 天内无记录", False, False, False),
    ("dnf_only", "仅 DNF", False, True, False),
    ("attended_only", "仅 Attended", False, False, True),
    ("dnf_attended", "DNF + Attended，无找到", False, True, True),
    ("found_only", "仅找到", True, False, False),
    ("found_dnf", "找到 + DNF", True, True, False),
    ("found_attended", "找到 + Attended", True, False, True),
    ("found_dnf_attended", "找到 + DNF + Attended", True, True, True),
)


# Registration-relative end day, activity field and historical fallback.
MONTH_WINDOWS = {
    "M1": (60, "active_m1", "active_d30"),
    "M2": (90, "active_m2", None),
    "M3": (120, "active_m3", "active_d90"),
    "M6": (210, "active_m6", None),
    "M12": (390, "active_m12", None),
}
