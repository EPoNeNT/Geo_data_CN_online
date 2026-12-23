"""Map item filtering, canonical field comparisons and detail page parsing."""
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

ALLOWED_COUNTRIES = ["China", "Hong Kong", "Taiwan", "Macao"]


def process_cache_item(
    item: dict,
    min_lat: Optional[float] = None,
    max_lat: Optional[float] = None,
    min_lng: Optional[float] = None,
    max_lng: Optional[float] = None,
    require_allowed_country: bool = True,
) -> Optional[dict]:
    """处理单个 cache 项"""
    cache_lat = item.get('postedCoordinates', {}).get('latitude')
    cache_lng = item.get('postedCoordinates', {}).get('longitude')
    code = item.get('code')
    country = item.get('country')

    # 必须有 code
    if not code:
        return None

    # 检查是否是 premium_only
    is_premium = item.get('premiumOnly') == True or item.get('premiumOnly') == 'TRUE'

    has_bounds = all(value is not None for value in (min_lat, max_lat, min_lng, max_lng))
    if has_bounds:
        # 如果不是 premium_only，必须有坐标
        if not is_premium and not all([cache_lat, cache_lng]):
            return None

        # 检查是否在框内或是 premium
        # premium_only 的 cache 没有坐标，所以跳过坐标检查
        if is_premium:
            is_in_box = False
        else:
            is_in_box = (min_lat <= cache_lat <= max_lat) and (min_lng <= cache_lng <= max_lng)

        if not (is_in_box or is_premium):
            return None

    if require_allowed_country and country not in ALLOWED_COUNTRIES:
        return None

    # 处理属性
    attr_list = item.get('attributes', [])
    filtered_attrs = [{"id": a['id'], "name": a['name']} for a in attr_list if a.get('isApplicable')]

    owner = item.get('owner', {}) or {}
    owner_guid = None  # map API does not expose owner GUID; backfilled from detail page

    return {
        'id': item.get('id'),
        'name': item.get('name'),
        'code': code,
        'premium_only': is_premium,
        'favorite_points': item.get('favoritePoints'),
        'geocache_type': item.get('geocacheType'),
        'container_type': item.get('containerType'),
        'difficulty': item.get('difficulty'),
        'terrain': item.get('terrain'),
        'cache_status': item.get('cacheStatus'),
        'latitude': cache_lat,
        'longitude': cache_lng,
        'details_url': item.get('detailsUrl'),
        'placed_date': item.get('placedDate'),
        'owner_username': owner.get('username'),
        'owner_guid': owner_guid,
        'last_found_date': item.get('lastFoundDate'),
        'trackable_count': item.get('trackableCount'),
        'region': item.get('region'),
        'country': country,
        'attributes': filtered_attrs
    }


def normalize_datetime_value(value) -> Optional[str]:
    """归一化时间值，避免数据库和 API 格式差异导致误判。"""
    if value is None:
        return None

    if isinstance(value, datetime):
        dt = value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
        return dt.isoformat(sep=' ', timespec='seconds')

    text = str(value).strip()
    if not text or text.lower() in {'none', 'nan'}:
        return None

    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if parsed.tzinfo:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed.isoformat(sep=' ', timespec='seconds')
    except ValueError:
        return text


def normalize_cache_field(field: str, value):
    """归一化字段值，稳定比较 API 返回值和数据库现有值。"""
    if field == 'attributes':
        raw = value
        if isinstance(raw, str):
            text = raw.strip()
            if text.lower() in {'', 'null', 'none'}:
                raw = []
            else:
                try:
                    raw = json.loads(text)
                except json.JSONDecodeError:
                    return text

        if raw is None:
            raw = []

        if isinstance(raw, list):
            normalized = []
            for item in raw:
                if isinstance(item, dict):
                    normalized.append({
                        'id': item.get('id'),
                        'name': item.get('name'),
                    })
                else:
                    normalized.append(item)
            normalized.sort(key=lambda item: (
                item.get('id') if isinstance(item, dict) else str(item),
                item.get('name') if isinstance(item, dict) else str(item),
            ))
            return json.dumps(normalized, ensure_ascii=False, sort_keys=True)

        return json.dumps(raw, ensure_ascii=False, sort_keys=True)

    if value is None:
        return None

    if field in {'latitude', 'longitude', 'difficulty', 'terrain'}:
        try:
            # 与数据库 numeric 列一致的舍入（ROUND_HALF_UP）。
            # Python round() 是银行家舍入，对 .5 边界向下取偶，会与数据库
            # 的四舍五入不一致，导致坐标值永不收敛、每次运行都被判定有更新。
            precision = 6 if field in {'latitude', 'longitude'} else 1
            return float(
                Decimal(str(value)).quantize(
                    Decimal('1e-%d' % precision), rounding=ROUND_HALF_UP
                )
            )
        except (TypeError, ValueError):
            return str(value).strip()

    if field in {'id', 'favorite_points', 'geocache_type', 'container_type', 'cache_status', 'trackable_count'}:
        try:
            return int(value)
        except (TypeError, ValueError):
            return str(value).strip()

    if field == 'premium_only':
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() == 'true'

    if field in {'placed_date', 'last_found_date'}:
        return normalize_datetime_value(value)

    return str(value).strip()


METADATA_FIELDS = (
    "id", "name", "code", "premium_only", "favorite_points", "geocache_type",
    "container_type", "difficulty", "terrain", "cache_status", "details_url",
    "placed_date", "owner_username", "last_found_date", "trackable_count",
    "region", "country", "attributes", "owner_guid",
)


def changed_fields(existing, latest):
    """Compare visible fields only. The map can hide Premium coordinates."""
    keys = METADATA_FIELDS
    if not latest.get("premium_only"):
        keys += ("latitude", "longitude")
    for key in keys:
        value = latest.get(key)
        if value is not None and normalize_cache_field(key, value) != normalize_cache_field(key, existing.get(key)):
            yield key


def cache_metadata_changed(existing: dict, latest: dict) -> bool:
    return next(changed_fields(existing, latest), None) is not None


def _extract_owner_guid_from_html(html: str) -> Optional[str]:
    """从详情页 HTML 中提取 owner 的 GUID（从 profile 链接）。"""
    m = re.search(r'/p/\?guid=([a-f0-9-]+)', html, re.IGNORECASE)
    return m.group(1) if m else None


def parse_coordinates(html):
    """Support both JSON-LD and legacy map variables."""
    jsonld_match = re.search(
        r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
        html, re.DOTALL | re.IGNORECASE,
    )
    if jsonld_match:
        ld = json.loads(jsonld_match.group(1))
        if isinstance(ld, dict) and isinstance(ld.get("location"), dict):
            ld.setdefault("owner_guid", _extract_owner_guid_from_html(html))
            return ld

    # 旧版 ASP.NET 页面：从 JS 变量提取坐标 (var lat=X, lng=Y)
    js_match = re.search(
        r"var\s+lat\s*=\s*([\d.]+)\s*,\s*lng\s*=\s*([\d.]+)",
        html, re.IGNORECASE,
    )
    if js_match:
        return {
            "name": "",
            "location": {
                "latitude": float(js_match.group(1)),
                "longitude": float(js_match.group(2)),
            },
            "owner_guid": _extract_owner_guid_from_html(html),
        }
    return None
