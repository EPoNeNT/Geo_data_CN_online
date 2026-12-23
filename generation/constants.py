"""Report scopes, SQL filters, display labels and avatar defaults."""
import os
import re

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHINA_CITIES_FILE = os.path.join(PROJECT_ROOT, "china_cities.json")

RANKING_LIMIT = 50
CITY_RANKING_LIMIT = 30
NEWBIE_RANKING_TYPES = ("finds", "hides")
EVENT_RANKING_TYPES = ("hosts", "participants")

REGIONS = [
    {"key": "china", "name": "中国大陆"},
    {"key": "taiwan", "name": "台湾"},
    {"key": "hong-kong", "name": "香港"},
    {"key": "macao", "name": "澳门"},
]

REGION_COUNTRY_MAP = {
    "china": "China",
    "taiwan": "Taiwan",
    "hong-kong": "Hong Kong",
    "macao": "Macao",
}

DT_VALUES = [1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5]
RANKING_TIME_RANGES = ["30d", "ytd", "active", "all"]
EXCLUDED_CACHE_TYPES = "6, 13, 3653"
EVENT_CACHE_TYPES = EXCLUDED_CACHE_TYPES
CACHE_TYPE_LABELS = {
    2: "Tradition",
    3: "Multi",
    4: "Virtual",
    5: "Letterbox",
    6: "Event",
    8: "Mystery",
    11: "Webcam",
    12: "Locationless",
    13: "CITO",
    137: "Earthcache",
    1858: "Wherigo",
    3653: "Community Celebration Event",
}
CACHE_TYPE_FILTERS = {
    "all": None,
    "tradition": 2,
    "multi": 3,
    "virtual": 4,
    "letterbox": 5,
    "mystery": 8,
    "webcam": 11,
    "locationless": 12,
    "earthcache": 137,
    "wherigo": 1858,
}

# Cache filters. Most statistics include archived caches, but D/T matrices and
# active yearly trend counts still exclude them. Deleted caches are excluded from
# every generated dataset.
CACHE_NOT_DELETED_WHERE = "COALESCE(c.cache_status, 0) != 404"
CACHE_NOT_DELETED_JOIN = CACHE_NOT_DELETED_WHERE
EXCLUDE_CACHE_WHERE = f"{CACHE_NOT_DELETED_WHERE} AND c.geocache_type NOT IN ({EXCLUDED_CACHE_TYPES})"
EXCLUDE_CACHE_JOIN = EXCLUDE_CACHE_WHERE
ACTIVE_CACHE_WHERE = f"COALESCE(c.cache_status, 0) NOT IN (2, 404) AND c.geocache_type NOT IN ({EXCLUDED_CACHE_TYPES})"
ACTIVE_CACHE_JOIN = ACTIVE_CACHE_WHERE
EVENT_CACHE_WHERE = f"{CACHE_NOT_DELETED_WHERE} AND c.geocache_type IN ({EVENT_CACHE_TYPES})"
EVENT_CACHE_JOIN = EVENT_CACHE_WHERE
OWNER_USERNAME_FILTER = (
    "c.owner_username IS NOT NULL AND c.owner_username <> '' "
    "AND c.owner_username <> '[DELETED_USER]'"
)
CACHE_RANKING_ENTRY_FILTER = (
    "c.code IS NOT NULL AND c.code <> '' "
    "AND c.name IS NOT NULL AND c.name <> '' "
    "AND c.owner_username IS NOT NULL AND c.owner_username <> '' "
    "AND COALESCE(c.cache_status, 0) != 404"
)
RANKING_LOG_TYPE_CONDITION = "l.log_type IN ('Found it', 'Attended')"
CITY_NAME_EXPR = "COALESCE(NULLIF(TRIM(c.city), ''), c.country)"
CITY_NAME_WHERE = f"{CITY_NAME_EXPR} IS NOT NULL"
COUNTRY_SUBTITLE_MAP = {
    "China": "中国",
    "Taiwan": "台湾",
    "Hong Kong": "香港",
    "Macao": "澳门",
}
PROVINCE_PREFIX_MAP = {
    "11": "北京市",
    "12": "天津市",
    "13": "河北省",
    "14": "山西省",
    "15": "内蒙古自治区",
    "21": "辽宁省",
    "22": "吉林省",
    "23": "黑龙江省",
    "31": "上海市",
    "32": "江苏省",
    "33": "浙江省",
    "34": "安徽省",
    "35": "福建省",
    "36": "江西省",
    "37": "山东省",
    "41": "河南省",
    "42": "湖北省",
    "43": "湖南省",
    "44": "广东省",
    "45": "广西壮族自治区",
    "46": "海南省",
    "50": "重庆市",
    "51": "四川省",
    "52": "贵州省",
    "53": "云南省",
    "54": "西藏自治区",
    "61": "陕西省",
    "62": "甘肃省",
    "63": "青海省",
    "64": "宁夏回族自治区",
    "65": "新疆维吾尔自治区",
}
DIRECT_ADMIN_CITY_SUBTITLES = {
    "北京市": "北京市",
    "北京": "北京市",
    "上海市": "上海市",
    "上海": "上海市",
    "天津市": "天津市",
    "天津": "天津市",
    "重庆市": "重庆市",
    "重庆": "重庆市",
}
DEFAULT_AVATAR_URL = "https://www.geocaching.com/images/default_avatar.png"
AVATAR_PROFILE_URL = "https://www.geocaching.com/p/default.aspx"
AVATAR_MAX_RETRIES = int(os.getenv("AVATAR_MAX_RETRIES", "3"))
AVATAR_FETCH_DELAY_SECONDS = float(os.getenv("AVATAR_FETCH_DELAY_SECONDS", "0.4"))
AVATAR_REQUEST_TIMEOUT_SECONDS = int(os.getenv("AVATAR_REQUEST_TIMEOUT_SECONDS", "45"))
AVATAR_STREAM_MAX_BYTES = int(os.getenv("AVATAR_STREAM_MAX_BYTES", "102400"))  # 100KB
AVATAR_UPSERT_BATCH_SIZE = int(os.getenv("AVATAR_UPSERT_BATCH_SIZE", "100"))
AVATAR_URL_PATTERNS = [
    re.compile(
        r"profile-image-wrapper.*?url\((?:'|\")?(https://img\.geocaching\.com/user/square250/[^'\")]+?\.(?:jpg|png)(?:\?[^'\")]*)?)(?:'|\")?\)",
        re.DOTALL | re.IGNORECASE,
    ),
    re.compile(
        r"https://img\.geocaching\.com/user/square250/[^'\"\s<>)]*?\.(?:jpg|png)(?:\?[^'\"\s<>)]*)?",
        re.IGNORECASE,
    ),
]
REAL_AVATAR_URL_PATTERN = re.compile(
    r"^https://img\.geocaching\.com/user/square250/.+\.(?:jpg|png)(?:\?.*)?$",
    re.IGNORECASE,
)
NEWBIE_REGISTRATION_FILTER = (
    "u.registration_date >= CURRENT_DATE - INTERVAL '1 year' "
    "AND u.registration_date <= CURRENT_DATE"
)
PREVIOUS_NEWBIE_REGISTRATION_FILTER = (
    "u.registration_date >= CURRENT_DATE - INTERVAL '2 years' "
    "AND u.registration_date < CURRENT_DATE - INTERVAL '1 year'"
)


def sql_literal(value: str) -> str:
    """Return a SQL string literal for trusted generator filters."""
    return "'" + str(value).replace("'", "''") + "'"
