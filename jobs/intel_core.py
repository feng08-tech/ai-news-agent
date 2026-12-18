import os
import re
import io
import json
import math
import time
import html
import hashlib
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from collections import Counter
import requests
import pandas as pd
import trafilatura
from openai import OpenAI

SESSION = requests.Session()
BASE_URL = ""
HEADERS = {}
WECOM_WEBHOOK = ""
DEEPSEEK_API_KEY = ""
SITE_URL = "https://feng-aieditor.streamlit.app"
_EMBED_MODEL = None


def init_runtime():
    global BASE_URL, HEADERS, WECOM_WEBHOOK, DEEPSEEK_API_KEY, SITE_URL
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_KEY", "").strip()
    WECOM_WEBHOOK = os.environ.get("WECOM_WEBHOOK", "").strip()
    DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    SITE_URL = os.environ.get("SITE_URL", "https://feng-aieditor.streamlit.app").strip() or "https://feng-aieditor.streamlit.app"
    if DEEPSEEK_API_KEY:
        os.environ["DEEPSEEK_API_KEY"] = DEEPSEEK_API_KEY
    domain = url.replace("https://", "").replace("http://", "").split("/")[0] if url else ""
    BASE_URL = f"https://{domain}/rest/v1" if domain else ""
    HEADERS = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Prefer": "return=representation"
    }


def stable_key(text):
    return hashlib.md5(str(text).encode("utf-8")).hexdigest()[:16]


NOISE_WORDS = [
    "football", "nfl", "nba", "mlb", "nhl", "army navy game", "army-navy", "army navy",
    "ncaa", "espn", "cbs sports", "olympic", "soccer", "basketball", "baseball", "hockey",
    "tennis", "golf", "橄榄球", "足球", "篮球", "网球", "高尔夫", "棒球", "奥运", "娱乐", "明星", "综艺"
]


def is_noise_title(title):
    lower = str(title).lower()
    return any(w in lower for w in NOISE_WORDS)


def parse_entities(val):
    if not val:
        return []
    try:
        ents = val if isinstance(val, list) else json.loads(val)
        return [e for e in ents if isinstance(e, dict) and e.get("text")] if isinstance(ents, list) else []
    except Exception:
        return []


def parse_time(val):
    if not val:
        return None
    try:
        dt = pd.to_datetime(val, errors="coerce", utc=True)
        return None if pd.isna(dt) else dt.to_pydatetime()
    except Exception:
        return None


def item_time(item):
    return parse_time(item.get("published_at") or item.get("seendate") or item.get("time"))


def clean_query_for_supabase(q):
    return re.sub(r'[,()"\\]', " ", str(q)).strip()


OFFICIAL_KEYS = ["gov", "mil", "mod", "whitehouse", "un.org", "nato", "defense.gov", "mfa", "新华社", "新华网", "人民网", "央视", "国防部", "外交部", "国务院", "中国政府网"]
WIRE_KEYS = ["reuters", "apnews", "afp", "bloomberg", "xinhua", "路透", "美联社", "法新社", "彭博"]
MAINSTREAM_KEYS = ["nytimes", "wsj", "bbc", "cnn", "theguardian", "economist", "ft.com", "usni", "defensenews", "cnbc", "aljazeera", "环球", "观察者", "财新", "澎湃", "上观", "第一财经", "纽约时报", "华尔街日报", "经济学人", "金融时报"]

SOURCE_ZH_MAP = {
    "Google News": "谷歌新闻",
    "Google News Global": "谷歌新闻（全球）",
    "国内综合资讯": "国内综合资讯",
    "日本动态-中文": "日本动态（中文）",
    "日本动态-英文": "日本动态（英文）",
    "官方/智库": "官方/智库",
    "军事装备-中文": "军事装备（中文）",
    "军事装备-英文": "军事装备（英文）"
}


def extract_media(title, source=""):
    t = str(title or "")
    if " - " in t:
        tail = t.split(" - ")[-1].strip()
        if 1 < len(tail) < 50:
            return tail
    return str(source or "未知信源")


def zh_source_name(name):
    s = str(name).strip()
    return SOURCE_ZH_MAP.get(s, s.replace("日本-", "日本专题·"))


def get_source_level(title, source=""):
    media = extract_media(title, source)
    text = f"{source} {media}".lower()
    if any(k in text for k in OFFICIAL_KEYS):
        return {"label": "官方信源", "rank": 4, "media": media, "css": "badge-src-lv4"}
    if any(k in text for k in WIRE_KEYS):
        return {"label": "通讯社", "rank": 3, "media": media, "css": "badge-src-lv3"}
    if any(k in text for k in MAINSTREAM_KEYS):
        return {"label": "主流媒体", "rank": 2, "media": media, "css": "badge-src-lv2"}
    return {"label": "聚合/其他", "rank": 1, "media": media, "css": "badge-src-lv1"}


def get_embedding_model():
    """延迟加载 fastembed，避免登录前卡死。"""
    global _EMBED_MODEL
    if _EMBED_MODEL is None:
        try:
            from fastembed import TextEmbedding
            _EMBED_MODEL = TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
        except Exception as e:
            print(f"fastembed 加载失败: {e}", flush=True)
            _EMBED_MODEL = None
    return _EMBED_MODEL


def get_ai_client():
    key = os.environ.get("DEEPSEEK_API_KEY", DEEPSEEK_API_KEY)
    return OpenAI(api_key=key, base_url="https://api.deepseek.com") if key else None


def get_model_name():
    return "deepseek-chat"


def fetch_all_news(limit=200):
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/news?select=*&order=published_at.desc&limit={limit}", headers=HEADERS, timeout=12)
        return r.json() if r.status_code == 200 else []
    except Exception:
        return []


def fetch_recent_news(limit=40):
    return fetch_all_news(limit)


def fetch_history():
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/history?select=*&order=time.desc", headers=HEADERS, timeout=10)
        return r.json() if r.status_code == 200 else []
    except Exception:
        return []


def fetch_ledger(limit=100):
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/assessment_ledger?select=*&order=created_at.desc&limit={limit}", headers=HEADERS, timeout=10)
        return r.json() if r.status_code == 200 else []
    except Exception:
        return []


def fetch_subscriptions():
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/subscriptions?select=*&order=created_at.desc&limit=100", headers=HEADERS, timeout=10)
        return r.json() if r.status_code == 200 else []
    except Exception:
        return []


def save_subscription(name, keywords="", topic_tags="", region_tags="", min_level_rank=1, push_enabled=True, enabled=True):
    if not BASE_URL:
        return False
    payload = {
        "name": str(name).strip(),
        "keywords": keywords,
        "topic_tags": topic_tags,
        "region_tags": region_tags,
        "min_level_rank": int(min_level_rank),
        "push_enabled": bool(push_enabled),
        "enabled": bool(enabled),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    try:
        return SESSION.post(f"{BASE_URL}/subscriptions", headers=HEADERS, json=payload, timeout=10).status_code in [200, 201]
    except Exception:
        return False


def delete_subscription(sub_id):
    try:
        return SESSION.delete(f"{BASE_URL}/subscriptions?id=eq.{sub_id}", headers=HEADERS, timeout=10).status_code in [200, 204]
    except Exception:
        return False


def was_pushed(item_key):
    try:
        r = SESSION.get(f"{BASE_URL}/push_logs?item_key=eq.{urllib.parse.quote(str(item_key))}", headers=HEADERS, timeout=8)
        return r.status_code == 200 and bool(r.json())
    except Exception:
        return False


def log_push(item_key, title, push_type):
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=merge-duplicates"
        SESSION.post(
            f"{BASE_URL}/push_logs",
            headers=h,
            json={"item_key": str(item_key), "title": str(title)[:300], "push_type": str(push_type)},
            timeout=10
        )
    except Exception:
        pass


def get_gh_status():
    try:
        r = SESSION.get("https://api.github.com/repos/feng08-tech/ai-news-agent/actions/runs?per_page=1", timeout=8)
        if r.status_code == 200 and r.json().get("workflow_runs"):
            run = r.json()["workflow_runs"][0]
            return {
                "conclusion": run.get("conclusion") or run.get("status") or "unknown",
                "updated_at": str(run.get("updated_at", ""))[:16].replace("T", " "),
                "url": run.get("html_url", "")
            }
    except Exception:
        pass
    return None


def fetch_fulltext_raw(url):
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    real_url = url
    try:
        if "news.google.com" in url:
            r = SESSION.get(url, headers=headers, timeout=10)
            m = re.search(r'data-n-au="([^"]+)"', r.text)
            if m:
                real_url = m.group(1)
    except Exception:
        pass
    try:
        r = SESSION.get(real_url, headers=headers, timeout=12)
        if r.status_code == 200:
            txt = trafilatura.extract(r.text)
            if txt and len(txt) > 150:
                return txt[:6000], "ok"
    except Exception:
        pass
    return "", "paywall"


def fetch_article_content_with_cache(url, title=""):
    if not url:
        return "", "no_url"
    if not BASE_URL:
        return "", "no_supabase"
    try:
        r = SESSION.get(f"{BASE_URL}/article_cache?url=eq.{urllib.parse.quote(url)}", headers=HEADERS, timeout=8)
        if r.status_code == 200 and r.json():
            row = r.json()[0]
            if row.get("status") == "ok" and row.get("content"):
                return row["content"], "cache"
            if row.get("status") == "paywall":
                return "", "paywall"
    except Exception:
        pass
    content, status = fetch_fulltext_raw(url)
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=merge-duplicates"
        SESSION.post(
            f"{BASE_URL}/article_cache",
            headers=h,
            json={"url": url, "title": str(title)[:300], "content": content, "status": status, "fetched_at": datetime.now().isoformat(), "error": ""},
            timeout=10
        )
    except Exception:
        pass
    return content, status


def fetch_google_rss(query, is_cn=True, max_records=10, source_name=None):
    try:
        url = (
            f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
            if is_cn
            else f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        )
        r = SESSION.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        if r.status_code != 200:
            return []
        root = ET.fromstring(r.content)
        arts = []
        for item in root.findall(".//item")[:max_records]:
            title = (item.findtext("title") or "").replace("\n", " ").strip()
            if not title or is_noise_title(title):
                continue
            pub_raw = item.findtext("pubDate") or ""
            try:
                pub_fmt = datetime.strptime(pub_raw, "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d %H:%M")
            except Exception:
                pub_fmt = pub_raw or datetime.now().strftime("%Y-%m-%d %H:%M")
            arts.append({
                "title": title,
                "content": title,
                "summary": "",
                "source": source_name or ("国内综合资讯" if is_cn else "Google News"),
                "url": item.findtext("link") or "",
                "published_at": pub_fmt,
                "seendate": pub_fmt,
                "entities": []
            })
        return arts
    except Exception:
        return []


def fetch_domestic_news_now():
    return fetch_google_rss(
        "中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会)",
        is_cn=True, max_records=12, source_name="国内综合资讯"
    )


MILITARY_QUERIES = [
    ("军事装备-中文", "全球 (航母 OR 舰艇 OR 驱逐舰 OR 巡洋舰 OR 潜艇 OR 战机 OR 战斗机 OR 导弹 OR 军演 OR 军事部署 OR 军事调动 OR 部队调动 OR 武器交付 OR 驻军 OR 航母位置 OR 航母打击群) when:2d", True),
    ("军事装备-英文", '(aircraft carrier OR carrier strike group OR warship OR destroyer OR submarine OR fighter jet OR missile OR missile launch OR troop deployment OR military movement OR arms transfer OR naval exercise OR carrier location) when:2d', False)
]


def fetch_military_equipment_news():
    merged = {}
    for src_name, q, is_cn in MILITARY_QUERIES:
        for a in fetch_google_rss(q, is_cn=is_cn, max_records=12, source_name=src_name):
            k = str(a.get("url") or a.get("title")).strip()
            if k and k not in merged:
                merged[k] = a
    out = list(merged.values())
    out.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    return out


JAPAN_SECTIONS = {
    "🏛️ 首相与内阁": ("日本 (首相 OR 内阁 OR 自民党 OR 官房长官 OR 内阁支持率) when:3d", '(Japan OR "Japanese PM" OR "Prime Minister" OR cabinet OR LDP) when:3d'),
    "🛡️ 防卫省与自卫队": ("日本 (防卫省 OR 自卫队 OR 安保三文件 OR 军费 OR 武器出口 OR 反击能力) when:3d", '(Japan "Ministry of Defense" OR "Self-Defense Forces" OR "defense budget" OR "weapons export") when:3d'),
    "🤝 日美同盟": ("日本 (日美同盟 OR 驻日美军 OR 冲绳 OR 联合演习 OR 美国防长) when:3d", '(Japan US alliance OR "US Forces Japan" OR Okinawa OR "joint drill") when:3d'),
    "🇨🇳 中日关系": ("日本 (中日关系 OR 中国外交部 OR 钓鱼岛 OR 台海 OR 历史问题) when:3d", '(Japan China relations OR Diaoyu OR Taiwan OR "Chinese Foreign Ministry") when:3d'),
    "🏦 日本央行与经济": ("日本 (日本央行 OR BOJ OR 日元 OR 通胀 OR 加息 OR GDP OR 经济) when:3d", '(Japan "Bank of Japan" OR BOJ OR yen OR inflation OR "rate hike" OR GDP) when:3d'),
    "💻 科技与产业": ("日本 (半导体 OR 芯片 OR 丰田 OR 索尼 OR 人工智能 OR 机器人 OR 产业) when:3d", '(Japan semiconductor OR chip OR Toyota OR Sony OR AI OR robotics) when:3d'),
}


def fetch_japan_section(section_key):
    if section_key not in JAPAN_SECTIONS:
        return []
    q_cn, q_en = JAPAN_SECTIONS[section_key]
    merged = {}
    for a in fetch_google_rss(q_cn, True, 10, f"日本-{section_key}") + fetch_google_rss(q_en, False, 8, f"日本-{section_key}"):
        k = str(a.get("url") or a.get("title")).strip()
        if k and k not in merged:
            merged[k] = a
    out = list(merged.values())
    out.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    return out


def fetch_japan_comprehensive():
    merged, seen = [], set()
    for sec in JAPAN_SECTIONS:
        for a in fetch_japan_section(sec):
            k = str(a.get("url") or a.get("title")).strip()
            if k and k not in seen:
                seen.add(k)
                merged.append(a)
    return merged


MIL_LOCATION_COORDS = {
    "南海": ("南海", 12.0, 114.0), "south china sea": ("南海", 12.0, 114.0),
    "东海": ("东海", 28.0, 125.0), "east china sea": ("东海", 28.0, 125.0),
    "台海": ("台海", 24.0, 119.5), "台湾海峡": ("台海", 24.0, 119.5), "taiwan strait": ("台海", 24.0, 119.5),
    "菲律宾海": ("菲律宾海", 20.0, 130.0), "philippine sea": ("菲律宾海", 20.0, 130.0),
    "西太平洋": ("西太平洋", 20.0, 135.0), "western pacific": ("西太平洋", 20.0, 135.0),
    "日本海": ("日本海", 40.0, 135.0), "sea of japan": ("日本海", 40.0, 135.0),
    "黄海": ("黄海", 35.0, 123.0), "yellow sea": ("黄海", 35.0, 123.0),
    "波斯湾": ("波斯湾", 27.0, 51.0), "persian gulf": ("波斯湾", 27.0, 51.0),
    "霍尔木兹海峡": ("霍尔木兹海峡", 26.5, 56.5), "strait of hormuz": ("霍尔木兹海峡", 26.5, 56.5),
    "红海": ("红海", 20.0, 38.0), "red sea": ("红海", 20.0, 38.0),
    "亚丁湾": ("亚丁湾", 12.5, 47.0), "gulf of aden": ("亚丁湾", 12.5, 47.0),
    "地中海": ("地中海", 35.0, 18.0), "mediterranean": ("地中海", 35.0, 18.0),
    "黑海": ("黑海", 43.0, 34.0), "black sea": ("黑海", 43.0, 34.0),
    "波罗的海": ("波罗的海", 58.0, 20.0), "baltic sea": ("波罗的海", 58.0, 20.0),
    "北大西洋": ("北大西洋", 45.0, -30.0), "north atlantic": ("北大西洋", 45.0, -30.0),
    "关岛": ("关岛", 13.45, 144.79), "guam": ("关岛", 13.45, 144.79),
    "冲绳": ("冲绳", 26.3, 127.8), "okinawa": ("冲绳", 26.3, 127.8),
    "横须贺": ("横须贺", 35.28, 139.67), "yokosuka": ("横须贺", 35.28, 139.67),
    "佐世保": ("佐世保", 33.16, 129.72), "sasebo": ("佐世保", 33.16, 129.72),
    "釜山": ("釜山", 35.18, 129.07), "busan": ("釜山", 35.18, 129.07),
    "新加坡": ("新加坡", 1.35, 103.82), "singapore": ("新加坡", 1.35, 103.82),
    "马六甲海峡": ("马六甲海峡", 2.5, 101.0), "malacca": ("马六甲海峡", 2.5, 101.0),
    "菲律宾": ("菲律宾", 12.9, 121.8), "philippines": ("菲律宾", 12.9, 121.8),
    "印度洋": ("印度洋", -10.0, 75.0), "indian ocean": ("印度洋", -10.0, 75.0),
    "阿拉伯海": ("阿拉伯海", 15.0, 65.0), "arabian sea": ("阿拉伯海", 15.0, 65.0),
    "台湾": ("台湾", 23.7, 121.0), "taiwan": ("台湾", 23.7, 121.0),
    "朝鲜半岛": ("朝鲜半岛", 38.0, 127.0), "korea": ("朝鲜半岛", 38.0, 127.0),
    "日本": ("日本", 36.0, 138.0), "japan": ("日本", 36.0, 138.0),
    "中国": ("中国", 35.0, 105.0), "china": ("中国", 35.0, 105.0),
    "美国": ("美国", 38.0, -97.0), "united states": ("美国", 38.0, -97.0),
    "俄罗斯": ("俄罗斯", 60.0, 90.0), "russia": ("俄罗斯", 60.0, 90.0),
    "乌克兰": ("乌克兰", 49.0, 32.0), "ukraine": ("乌克兰", 49.0, 32.0),
    "伊朗": ("伊朗", 32.0, 53.0), "iran": ("伊朗", 32.0, 53.0),
    "以色列": ("以色列", 31.0, 34.8), "israel": ("以色列", 31.0, 34.8),
    "中东": ("中东", 30.0, 45.0), "middle east": ("中东", 30.0, 45.0),
    "欧洲": ("欧洲", 50.0, 10.0), "europe": ("欧洲", 50.0, 10.0),
    "北约": ("北约", 50.8, 4.4), "nato": ("北约", 50.8, 4.4),
    "叙利亚": ("叙利亚", 34.8, 38.9), "syria": ("叙利亚", 34.8, 38.9),
    "也门": ("也门", 15.5, 47.0), "yemen": ("也门", 15.5, 47.0),
    "胡塞": ("胡塞控制区", 15.5, 47.0), "houthi": ("胡塞控制区", 15.5, 47.0),
    "沙特": ("沙特", 24.0, 45.0), "saudi": ("沙特", 24.0, 45.0),
    "土耳其": ("土耳其", 39.0, 35.0), "turkey": ("土耳其", 39.0, 35.0),
    "印度": ("印度", 21.0, 78.0), "india": ("印度", 21.0, 78.0),
    "巴基斯坦": ("巴基斯坦", 30.0, 70.0), "pakistan": ("巴基斯坦", 30.0, 70.0),
    "澳大利亚": ("澳大利亚", -25.0, 134.0), "australia": ("澳大利亚", -25.0, 134.0),
}


def infer_mil_location(title, summary=""):
    text = f"{title} {summary}".lower()
    for k, (name, lat, lon) in MIL_LOCATION_COORDS.items():
        if k in text:
            return name, lat, lon
    if "carrier" in text or "航母" in text:
        return "西太平洋(推定)", 20.0, 135.0
    return "全球(未知)", 0.0, 0.0


def infer_equip_type(title):
    t = str(title).lower()
    if any(k in t for k in ["航母", "carrier", "carrier strike group"]):
        return "航母"
    if any(k in t for k in ["驱逐舰", "destroyer", "巡洋舰", "cruiser", "护卫舰", "frigate", "舰艇", "warship", "navy ship"]):
        return "舰艇"
    if any(k in t for k in ["潜艇", "submarine"]):
        return "潜艇"
    if any(k in t for k in ["战机", "战斗机", "fighter", "jet", "aircraft", "bomber", "轰炸机"]):
        return "战机"
    if any(k in t for k in ["导弹", "missile", "hypersonic", "高超音速"]):
        return "导弹"
    if any(k in t for k in ["部队", "troop", "deployment", "调动", "驻军", "军演", "exercise", "weapons", "武器"]):
        return "部队/调动"
    return "其他"


def infer_equip_name(title):
    t = str(title)
    patterns = [
        r"(USS\s+[A-Z][A-Za-z0-9\-\s]{2,30})",
        r"((?:山东|辽宁|福建|福建舰|山东舰|辽宁舰|南昌舰|无锡舰|拉萨舰|航母编队|打击群)[A-Za-z0-9\u4e00-\u9fff]*)",
        r"([A-Za-z\-]+\s*(?:航母|驱逐舰|潜艇|战机|导弹))",
    ]
    for p in patterns:
        m = re.search(p, t)
        if m:
            return m.group(1).strip()
    return infer_equip_type(t)


def build_mil_map_items(items):
    rows = []
    for it in items:
        lat = it.get("mil_lat")
        lon = it.get("mil_lon")
        loc = it.get("mil_location") or ""
        if lat is None or lon is None or (abs(float(lat)) < 0.01 and abs(float(lon)) < 0.01):
            lname, llat, llon = infer_mil_location(it.get("title_zh") or it.get("title", ""), it.get("summary", ""))
            lat, lon, loc = llat, llon, loc or lname
        lat, lon = float(lat), float(lon)
        if abs(lat) < 0.01 and abs(lon) < 0.01:
            continue
        rows.append({
            "title": it.get("title_zh") or it.get("title", ""),
            "equip_type": it.get("mil_equip_type") or infer_equip_type(it.get("title", "")),
            "equip_name": it.get("mil_equip_name") or infer_equip_name(it.get("title", "")),
            "location": loc,
            "lat": lat,
            "lon": lon,
            "next_move": it.get("mil_next_move") or "",
            "target": it.get("mil_target") or "",
            "summary": it.get("summary", ""),
            "source": it.get("source", ""),
            "time": str(it.get("published_at") or "")[:16],
            "url": it.get("url", "")
        })
    return rows


def infer_tags(title, is_cn=True):
    text = str(title).lower()
    mil_keys = ["航母", "舰艇", "驱逐舰", "潜艇", "战机", "战斗机", "导弹", "军演", "军事部署", "军事调动", "部队调动", "武器交付", "驻军", "carrier", "warship", "destroyer", "submarine", "fighter", "missile", "troop deployment", "military movement", "naval exercise"]
    if any(k in text for k in mil_keys):
        return "军事装备与调动", "全球"
    if any(k in text for k in ["外交部", "例行记者会", "发言人", "访问", "驻华大使", "会见", "会谈"]):
        return "外交与高层", "中国"
    if any(k in text for k in ["日本", "japan", "tokyo", "首相", "自民党", "防卫省", "自卫队", "日本央行", "日美", "中日"]):
        return "日本动态", "日本"
    if any(k in text for k in ["美国", "白宫", "特朗普", "trump", "white house", "pentagon", "五角大楼", "拜登", "nato", "北约", "欧盟", "european union"]):
        return "大国与欧美", "欧美"
    if any(k in text for k in ["中国", "国内", "解放军", "台海", "台湾", "南海", "北京", "上海", "国务院", "发改委"]):
        return "国内政经", "中国"
    if any(k in text for k in ["伊朗", "以色列", "加沙", "中东", "红海", "叙利亚", "沙特", "胡塞"]):
        return "中东局势", "中东"
    if any(k in text for k in ["俄罗斯", "乌克兰", "普京", "russia", "ukraine", "putin", "kremlin"]):
        return "俄乌与俄罗斯", "俄罗斯/乌克兰"
    if any(k in text for k in ["ai", "芯片", "半导体", "算力", "nvidia", "人工智能", "robot", "机器人"]):
        return "AI与科技", "全球"
    if any(k in text for k in ["经济", "通胀", "利率", "gdp", "economy", "inflation", "oil", "opec", "金融", "央行"]):
        return "全球经济", "全球"
    return ("国内政经", "中国") if is_cn else ("其他", "全球")


def analyze_with_ai(title, is_cn):
    topic_g, region_g = infer_tags(title, is_cn)
    client = get_ai_client()
    loc_name, lat, lon = infer_mil_location(title)
    equip_type = infer_equip_type(title)
    equip_name = infer_equip_name(title)
    if not client:
        summary = f"核心摘要：{title[:60]} | 下一步动向预测：待研判 | 针对目标：待研判 | 置信度：低"
        return summary, [], topic_g, region_g, title, {
            "mil_equip_type": equip_type, "mil_equip_name": equip_name,
            "mil_location": loc_name, "mil_lat": lat, "mil_lon": lon,
            "mil_next_move": "待研判", "mil_target": "待研判"
        }

    prompt = f"""你是开源军事情报与装备调动分析助手。请分析以下新闻标题：
"{title}"

严格输出纯 JSON：
{{
  "title_zh": "中文标题（英文则翻译，中文原样）",
  "summary": "核心摘要 | 下一步动向预测 | 针对目标 | 置信度（高/中/低），180字以内",
  "entities": [{{"text": "实体", "label": "ORG/PERSON/LOC"}}],
  "topic_tag": "军事装备与调动/日本动态/大国与欧美/国内政经/外交与高层/中东局势/俄乌与俄罗斯/AI与科技/全球经济/其他",
  "region_tag": "日本/欧美/中国/中东/俄罗斯/乌克兰/全球",
  "mil_equip_type": "航母/舰艇/潜艇/战机/导弹/部队/调动/其他",
  "mil_equip_name": "装备或部队具体名称，没有则填类型",
  "mil_location": "当前所在海域/基地/区域（如南海、地中海、横须贺、关岛、波斯湾等）",
  "mil_lat": 0.0,
  "mil_lon": 0.0,
  "mil_next_move": "下一步动向预测（1-7天/1-3月）",
  "mil_target": "针对的国家/地区/组织/目标"
}}
注意：如果新闻未明确给出经纬度，请根据 mil_location 估计一个合理经纬度。"""
    try:
        resp = client.chat.completions.create(model="deepseek-chat", messages=[{"role": "user", "content": prompt}], temperature=0.2, timeout=25)
        content = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "").strip()
        data = json.loads(content)
        mil_info = {
            "mil_equip_type": data.get("mil_equip_type", equip_type),
            "mil_equip_name": data.get("mil_equip_name", equip_name),
            "mil_location": data.get("mil_location", loc_name),
            "mil_lat": float(data.get("mil_lat") or lat),
            "mil_lon": float(data.get("mil_lon") or lon),
            "mil_next_move": data.get("mil_next_move", "待研判"),
            "mil_target": data.get("mil_target", "待研判")
        }
        return (
            data.get("summary", title[:80]),
            data.get("entities", []),
            data.get("topic_tag", topic_g),
            data.get("region_tag", region_g),
            data.get("title_zh", title),
            mil_info
        )
    except Exception as e:
        print(f"⚠️ AI 分析失败: {e}", flush=True)
        summary = f"核心摘要：{title[:60]} | 下一步动向预测：待研判 | 针对目标：待研判 | 置信度：低"
        return summary, [], topic_g, region_g, title, {
            "mil_equip_type": equip_type, "mil_equip_name": equip_name,
            "mil_location": loc_name, "mil_lat": lat, "mil_lon": lon,
            "mil_next_move": "待研判", "mil_target": "待研判"
        }


def translate_titles(titles_tuple):
    if not titles_tuple:
        return []
    cleaned = [str(t).replace("\n", " ").strip() for t in titles_tuple]
    result = list(cleaned)
    need_idx = [i for i, t in enumerate(cleaned) if t and not re.search(r"[\u4e00-\u9fff]", t)]
    if not need_idx:
        return result
    to_tr = [cleaned[i] for i in need_idx]
    prompt = "请将以下英文新闻标题翻译成简体中文。严格按输入顺序，每条译文占一行，只输出中文译文，不要编号和解释：\n\n" + "\n".join(to_tr)
    try:
        client = get_ai_client()
        if not client:
            return result
        resp = client.chat.completions.create(model="deepseek-chat", messages=[{"role": "system", "content": "你是一名专业翻译。"}, {"role": "user", "content": prompt}], temperature=0.1, timeout=25)
        lines = [re.sub(r"^\d+[\.、\)\s]+", "", x).strip().strip('"“”') for x in resp.choices[0].message.content.strip().split("\n") if x.strip()]
        if len(lines) == len(to_tr):
            for idx, tr in zip(need_idx, lines):
                if tr:
                    result[idx] = tr
        return result
    except Exception:
        return result


def generate_smart_assessment(title, content="", source="", url=""):
    if not str(title).strip():
        return "⚠️ 缺少原文内容。"
    try:
        client = get_ai_client()
        if not client:
            return "未配置 DEEPSEEK_API_KEY。"
        prompt = f"""你是一名资深开源情报（OSINT）与军事装备调动研判专家。请严格基于以下原文进行智能研判，禁止编造。

【原文标题】{title}
【原文内容/摘要】{content if content else title}
【来源】{source or "未知信源"}
【原文链接】{url or "无"}

请严格按以下结构输出中文研判：
### 🧠 结构化智能研判
- **装备/航母/舰艇/战机/导弹/部队当前位置**：具体装备名称 + 当前海域/基地/位置（如有经纬度请标注）。
- **下一步动向预测**：明确预测 1-7天 / 1-3月 可能的调动、演训、部署或打击动作。
- **针对目标研判**：明确可能针对的国家/地区/组织/目标设施。
- **装备与调动事实证据链**：标注 `[依据1] 原文/来源`。
- **信源等级与可信度**：说明信源等级与验证缺口。
- **影响与趋势判断**：明确结论，标注 `置信度：高/中/低`、`紧迫度：立即关注/持续观察/低`、`时间窗口：1-7天/1-3月/长期`。
- **情景推演（A/B/C）**：A基准情景、B升级情景（含触发条件）、C缓和情景（含触发条件）。
- **后续关键观察指标**：2-3 个可验证信号。
"""
        resp = client.chat.completions.create(model="deepseek-chat", messages=[{"role": "system", "content": "你是一名严谨、结论明确的情报研判专家。"}, {"role": "user", "content": prompt}], temperature=0.3, timeout=35)
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 智能研判失败: {e}"


def analyze_multi_source(topic, titles_tuple):
    if not titles_tuple:
        return "⚠️ 未找到足够报道。"
    prompt = f"你是一名开源情报分析师。对《{topic}》进行多源交叉验证。标题：\n\n" + "\n".join([f"{i}. {t}" for i, t in enumerate(titles_tuple[:6], 1)]) + "\n\n请输出：1.共识点；2.分歧与细节差异；3.舆论/信息战倾向；4.装备当前位置与下一步动向预测；5.针对目标；6.综合置信度。"
    try:
        client = get_ai_client()
        if not client:
            return "未配置 DEEPSEEK_API_KEY。"
        resp = client.chat.completions.create(model="deepseek-chat", messages=[{"role": "system", "content": "你是资深情报研判专家。"}, {"role": "user", "content": prompt}], temperature=0.2, timeout=30)
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 多源研判失败: {e}"


def parse_assessment_meta(text):
    conf = re.search(r"置信度[：:]\s*(高|中|低)", text)
    urg = re.search(r"紧迫度[：:]\s*([^\n；;]+)", text)
    win = re.search(r"时间窗口[：:]\s*([^\n；;]+)", text)
    return {
        "confidence": conf.group(1) if conf else "",
        "urgency": urg.group(1).strip() if urg else "",
        "time_window": win.group(1).strip() if win else ""
    }


def save_assessment_to_ledger(item, assess_text, status="待验证"):
    if not BASE_URL:
        return False
    meta = parse_assessment_meta(assess_text)
    payload = {
        "title": str(item.get("title", ""))[:300],
        "source": item.get("source", ""),
        "url": item.get("url", ""),
        "topic_tag": item.get("topic_tag", ""),
        "region_tag": item.get("region_tag", ""),
        "assessment": assess_text[:6000],
        "confidence": meta["confidence"],
        "urgency": meta["urgency"],
        "time_window": meta["time_window"],
        "status": status,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    try:
        return SESSION.post(f"{BASE_URL}/assessment_ledger", headers=HEADERS, json=payload, timeout=12).status_code in [200, 201]
    except Exception:
        return False


def update_ledger_status(ledger_id, new_status):
    try:
        return SESSION.patch(f"{BASE_URL}/assessment_ledger?id=eq.{ledger_id}", headers=HEADERS, json={"status": new_status, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}, timeout=10).status_code in [200, 204]
    except Exception:
        return False


def snooze_ledger(ledger_id, days=7):
    new_dt = (datetime.now() + timedelta(days=days)).isoformat()
    try:
        return SESSION.patch(f"{BASE_URL}/assessment_ledger?id=eq.{ledger_id}", headers=HEADERS, json={"remind_after": new_dt, "notified_due": False}, timeout=10).status_code in [200, 204]
    except Exception:
        return False


def mark_ledger_notified(ledger_id):
    try:
        return SESSION.patch(f"{BASE_URL}/assessment_ledger?id=eq.{ledger_id}", headers=HEADERS, json={"notified_due": True}, timeout=10).status_code in [200, 204]
    except Exception:
        return False


def get_due_ledger_summary(notified_only=False):
    rows = fetch_ledger(100)
    now = datetime.now()
    due, pending_cnt = [], 0
    for r in rows:
        if r.get("status") != "待验证":
            continue
        pending_cnt += 1
        if notified_only and r.get("notified_due"):
            continue
        remind_after = parse_time(r.get("remind_after"))
        if remind_after:
            if (datetime.now(remind_after.tzinfo) if remind_after.tzinfo else now) >= remind_after:
                due.append(r)
            continue
        created = parse_time(r.get("created_at"))
        if not created:
            continue
        tw = str(r.get("time_window", ""))
        days = 90 if "1-3" in tw else (365 if "长期" in tw else 7)
        if (datetime.now(created.tzinfo) if created.tzinfo else now) >= created + timedelta(days=days):
            due.append(r)
    return due, pending_cnt


def classify_push_level(item):
    text = f"{item.get('title', '')} {item.get('title_zh', '')} {item.get('summary', '')}".lower()
    lvl = get_source_level(item.get("title", ""), item.get("source", ""))
    burst_kw = ["袭击", "导弹", "战争", "开战", "制裁", "军演", "突发", "政变", "爆炸", "空袭", "航母", "attack", "strike", "war", "sanction", "missile", "carrier"]
    return "burst" if any(k in text for k in burst_kw) and lvl["rank"] >= 2 else "normal"


def item_matches_subscription(item, sub):
    if not sub.get("enabled", True) or not sub.get("push_enabled", True):
        return False
    if get_source_level(item.get("title", ""), item.get("source", ""))["rank"] < int(sub.get("min_level_rank", 1) or 1):
        return False
    topic, region = str(item.get("topic_tag", "")).strip(), str(item.get("region_tag", "")).strip()
    sub_topics = [x.strip() for x in str(sub.get("topic_tags", "")).split(",") if x.strip()]
    sub_regions = [x.strip() for x in str(sub.get("region_tags", "")).split(",") if x.strip()]
    if sub_topics and topic not in sub_topics:
        return False
    if sub_regions and region not in sub_regions:
        return False
    kws = [x.strip().lower() for x in str(sub.get("keywords", "")).split(",") if x.strip()]
    if kws and not any(k in f"{item.get('title', '')} {item.get('title_zh', '')} {item.get('summary', '')}".lower() for k in kws):
        return False
    return True


def push_burst_and_subscription_alerts(items):
    subs = fetch_subscriptions()
    burst_sent, sub_sent = 0, 0
    for it in items[:30]:
        key = stable_key(f"{it.get('title', '')}|{it.get('url', '')}")
        if was_pushed(key):
            continue
        t_zh = it.get("title_zh") or it.get("title", "")
        raw, url, summary = it.get("title", ""), it.get("url", ""), str(it.get("summary", ""))[:180]
        level = classify_push_level(it)
        matched = [s for s in subs if item_matches_subscription(it, s)]
        if level == "burst":
            res = send_to_wecom(f"### ⚡ 突发军事/装备警报\n> **中文：** {t_zh}\n> **原文：** {raw[:120]}\n> **摘要与预测：** {summary}\n\n[原文]({url})\n[指挥中心]({SITE_URL})")
            if res == "success":
                log_push(key, t_zh, "burst")
                burst_sent += 1
            continue
        if matched:
            names = "、".join([s.get("name", "") for s in matched[:3]])
            res = send_to_wecom(f"### 📨 订阅命中：{names}\n> **中文：** {t_zh}\n> **摘要与预测：** {summary}\n\n[原文]({url})\n[指挥中心]({SITE_URL})")
            if res == "success":
                log_push(key, t_zh, f"sub:{names}")
                sub_sent += 1
    return burst_sent, sub_sent


def hybrid_search(query):
    if not BASE_URL:
        return [], "未配置 Supabase"
    kw = clean_query_for_supabase(query)
    kw_res, sem_res, merged = [], [], {}
    if kw:
        try:
            r = SESSION.get(
                f"{BASE_URL}/news?select=*&or=(title.ilike.*{kw}*,title_zh.ilike.*{kw}*,content.ilike.*{kw}*,summary.ilike.*{kw}*)&limit=30",
                headers=HEADERS, timeout=12
            )
            if r.status_code == 200:
                kw_res = r.json()
        except Exception:
            pass
    model = get_embedding_model()
    if model:
        try:
            emb = list(model.embed([query]))[0].tolist()
            r = SESSION.post(
                f"{BASE_URL}/rpc/match_news",
                headers=HEADERS,
                json={"query_embedding": emb, "match_threshold": 0.12, "match_count": 25},
                timeout=12
            )
            if r.status_code == 200:
                sem_res = r.json()
        except Exception:
            pass
    for it in kw_res:
        k = str(it.get("id") or it.get("title"))
        it["hit_type"] = "关键词命中"
        it["score"] = 0.75
        merged[k] = it
    for it in sem_res:
        k = str(it.get("id") or it.get("title"))
        sim = float(it.get("similarity", 0) or 0)
        if k in merged:
            merged[k]["similarity"] = sim
            merged[k]["hit_type"] = "关键词+语义命中"
            merged[k]["score"] = max(0.75, sim + 0.25)
        else:
            it["hit_type"] = "语义命中"
            it["score"] = sim
            merged[k] = it
    results = list(merged.values())
    results.sort(key=lambda x: float(x.get("score", 0) or 0), reverse=True)
    return results, ("" if results else "未精确命中，展示库中最新 10 条供参考。")


def rag_answer(query, chat_history=None):
    results, fallback = hybrid_search(query)
    if not results:
        return {"answer": "情报库暂未检索到相关信息。", "citations": [], "fallback": fallback}
    picked, seen, citations, lines = [], set(), [], []
    for it in results:
        k = str(it.get("id") or it.get("title"))
        if k in seen:
            continue
        seen.add(k)
        picked.append(it)
        if len(picked) >= 6:
            break
    for idx, it in enumerate(picked, 1):
        t_zh = it.get("title_zh") or it.get("title", "")
        loc = it.get("mil_location") or ""
        lines.append(f"[{idx}] 标题：{t_zh} | 来源：{it.get('source')} | 位置：{loc} | 摘要与预测：{it.get('summary', '')} | 链接：{it.get('url')}")
        citations.append({"idx": idx, "title": t_zh, "source": it.get("source", ""), "time": str(it.get("published_at"))[:16], "url": it.get("url", "")})
    prompt = f"你是情报参谋。基于参考资料回答问题，必须用 [1][2] 引用，并给出装备当前位置、下一步动向预测和针对目标。\n\n资料：\n" + "\n".join(lines) + f"\n\n问题：{query}\n\n输出：### 研判结论（含置信度）\n### 当前装备位置与下一步动向\n### 针对目标\n### 关键依据（带引用编号）"
    try:
        client = get_ai_client()
        if not client:
            return {"answer": "未配置 DeepSeek API Key。", "citations": citations, "fallback": fallback}
        resp = client.chat.completions.create(model="deepseek-chat", messages=[{"role": "system", "content": "你是严谨的情报参谋。"}, {"role": "user", "content": prompt}], temperature=0.25, timeout=35)
        return {"answer": resp.choices[0].message.content, "citations": citations, "fallback": fallback}
    except Exception as e:
        return {"answer": f"生成失败: {e}", "citations": citations, "fallback": fallback}


def apply_filters(items, filter_days=0, selected_sources=None, min_level_rank=0, sort_by="最新优先"):
    out, now, selected_sources = [], datetime.now().astimezone(), selected_sources or []
    for it in items:
        if is_noise_title(it.get("title", "")):
            continue
        dt = item_time(it)
        if filter_days > 0:
            if dt is None or (now - dt).days > filter_days:
                continue
        if selected_sources and str(it.get("source", "")) not in selected_sources:
            continue
        if min_level_rank > 0 and get_source_level(it.get("title", ""), it.get("source", ""))["rank"] < min_level_rank:
            continue
        out.append(it)
    if sort_by == "热度优先":
        out.sort(key=lambda x: len(parse_entities(x.get("entities"))), reverse=True)
    elif sort_by == "相关性优先":
        out.sort(key=lambda x: float(x.get("score", x.get("similarity", 0)) or 0), reverse=True)
    else:
        out.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    return out


def cluster_news(items, max_clusters=10):
    clusters = []
    for it in items[:150]:
        if is_noise_title(it.get("title", "")):
            continue
        ents = {e.get("text", "").lower() for e in parse_entities(it.get("entities")) if e.get("text")}
        placed = False
        for cl in clusters:
            if len(ents & cl["ents"]) >= 2:
                cl["items"].append(it)
                cl["ents"] |= ents
                placed = True
                break
        if not placed:
            clusters.append({"items": [it], "ents": set(ents)})
    clusters.sort(key=lambda c: len(c["items"]), reverse=True)
    return clusters[:max_clusters]


def generate_deep_daily_report(news_list, scope="🌍 全球+国内综合"):
    if not news_list:
        return "⚠️ 无数据。"
    client = get_ai_client()
    if not client:
        return "未配置 DEEPSEEK_API_KEY。"
    lines = []
    for i, it in enumerate(news_list[:28], 1):
        loc = it.get("mil_location") or ""
        equip = it.get("mil_equip_name") or ""
        lines.append(f"{i}. [{str(it.get('published_at'))[:16]}] {it.get('title_zh') or it.get('title')} | 装备:{equip} 位置:{loc} | 摘要:{it.get('summary', '')}")
    prompt = f"""你是顶级开源情报首席分析师。基于以下情报撰写{scope}深度内参：
1. 核心研判与明确判断（标注置信度）
2. 全球航母/舰艇/导弹/战机当前位置与装备调动重点梳理
3. 下一步动向预测与针对目标
4. 多源对比与趋势预警
5. 关键观察指标

{chr(10).join(lines)}"""
    try:
        return client.chat.completions.create(model="deepseek-chat", messages=[{"role": "user", "content": prompt}], temperature=0.3, timeout=45).choices[0].message.content
    except Exception as e:
        return f"内参生成失败: {e}"


def generate_japan_report(items):
    client = get_ai_client()
    if not client or not items:
        return "⚠️ 无日本情报或未配置 Key。"
    lines = [f"{i}. {it.get('title_zh') or it.get('title')} | {it.get('summary', '')}" for i, it in enumerate(items[:25], 1)]
    prompt = "你是日本问题与亚太战略研究员。基于以下情报撰写《日本全动态深度专题内参》，按六大板块梳理，并给出下一步动向预测与针对目标。\n\n" + "\n".join(lines)
    try:
        return client.chat.completions.create(model="deepseek-chat", messages=[{"role": "user", "content": prompt}], temperature=0.3, timeout=45).choices[0].message.content
    except Exception as e:
        return f"日本专题内参失败: {e}"


def save_deep_report_to_history(report_text, scope="🌍 全球+国内综合"):
    try:
        return SESSION.post(
            f"{BASE_URL}/history",
            headers=HEADERS,
            json={"topic": f"[每日内参][{scope}] {datetime.now().strftime('%Y-%m-%d')}", "time": datetime.now().strftime("%Y-%m-%d %H:%M"), "summary": report_text},
            timeout=15
        ).status_code in [200, 201]
    except Exception:
        return False


def send_to_wecom(markdown_content):
    if not WECOM_WEBHOOK:
        return "no_webhook"
    content = str(markdown_content)
    b = content.encode("utf-8")
    if len(b) > 1800:
        content = b[:1800].decode("utf-8", errors="ignore") + "\n...(截断)"
    time.sleep(3.2)
    for attempt in range(2):
        try:
            r = SESSION.post(WECOM_WEBHOOK, json={"msgtype": "markdown", "markdown": {"content": content}}, timeout=12)
            data = r.json() if r.text else {}
            if r.status_code == 200 and data.get("errcode") == 0:
                return "success"
            if data.get("errcode") in [45009, 45015, -1]:
                time.sleep(8 if attempt == 0 else 15)
                continue
            return "fail"
        except Exception:
            time.sleep(3)
    return "fail"


def make_brief_markdown(title, items, report_text=""):
    lines = [f"# {title}", "", f"- 时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}", "", "## 核心研判", report_text or "无", "", "## 情报列表"]
    for i, it in enumerate(items[:30], 1):
        lines.append(f"{i}. [{get_source_level(it.get('title', ''), it.get('source', ''))['label']}] {it.get('title_zh') or it.get('title')} | 位置:{it.get('mil_location', '')} | {it.get('summary', '')} | {it.get('url', '')}")
    return "\n".join(lines)


def make_docx_bytes(title, items, report_text=""):
    from docx import Document
    doc = Document()
    doc.add_heading(title, 0)
    doc.add_paragraph(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}")
    doc.add_heading("核心研判", 1)
    doc.add_paragraph(report_text or "无")
    doc.add_heading("情报列表", 1)
    for i, it in enumerate(items[:30], 1):
        doc.add_paragraph(f"{i}. {it.get('title_zh') or it.get('title')} | 位置:{it.get('mil_location', '')} | {it.get('summary', '')} | {it.get('url', '')}")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_excel_bytes(title, items, report_text="", ledger_rows=None):
    buf = io.BytesIO()
    rows = [
        {
            "序号": i,
            "时间": str(it.get("published_at"))[:16],
            "主题": it.get("topic_tag", ""),
            "区域": it.get("region_tag", ""),
            "装备类型": it.get("mil_equip_type", ""),
            "装备名称": it.get("mil_equip_name", ""),
            "位置": it.get("mil_location", ""),
            "纬度": it.get("mil_lat"),
            "经度": it.get("mil_lon"),
            "下一步预测": it.get("mil_next_move", ""),
            "针对目标": it.get("mil_target", ""),
            "中文标题": it.get("title_zh") or it.get("title", ""),
            "摘要": it.get("summary", ""),
            "来源": it.get("source", ""),
            "链接": it.get("url", "")
        }
        for i, it in enumerate(items[:100], 1)
    ]
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(rows or [{"提示": "无情报"}]).to_excel(writer, sheet_name="情报条目", index=False)
        pd.DataFrame([{"核心研判": l} for l in str(report_text or "无").split("\n") if l.strip()]).to_excel(writer, sheet_name="核心研判", index=False)
        if ledger_rows:
            lrows = [{"标题": r.get("title", ""), "状态": r.get("status", ""), "置信度": r.get("confidence", ""), "研判": str(r.get("assessment", ""))[:500]} for r in ledger_rows[:100]]
            pd.DataFrame(lrows).to_excel(writer, sheet_name="判断台账", index=False)
    return buf.getvalue()


def make_formal_html_report(title, items, report_text="", author="首席分析师团队"):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    rows = []
    for i, it in enumerate(items[:30], 1):
        t_zh = it.get("title_zh") or it.get("title", "")
        lvl = get_source_level(it.get("title", ""), it.get("source", ""))["label"]
        loc = it.get("mil_location") or ""
        rows.append(f"<tr><td>{i}</td><td>{str(it.get('published_at'))[:16]}</td><td>{html.escape(lvl)}</td><td>{html.escape(str(it.get('source')))}</td><td><b>{html.escape(str(t_zh))}</b><div class='muted'>位置：{html.escape(str(loc))} | {html.escape(str(it.get('summary', '')))}</div></td><td><a href='{html.escape(str(it.get('url', '')))}'>链接</a></td></tr>")
    rep = "".join([f"<p>{html.escape(l)}</p>" for l in str(report_text or "无").split("\n") if l.strip()])
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>{html.escape(title)}</title><style>body{{font-family:sans-serif;line-height:1.6;padding:24px;color:#0f172a}}h1{{color:#1e3a8a}}table{{width:100%;border-collapse:collapse;font-size:12px}}td,th{{border:1px solid #cbd5e1;padding:6px}}.muted{{color:#64748b;font-size:12px}}@media print{{.no-print{{display:none}}}}</style></head><body><div class="no-print"><button onclick="window.print()">🖨️ 打印 / 另存 PDF</button></div><h1>{html.escape(title)}</h1><p>密级：内部研判 | 生成时间：{now} | 编制：{html.escape(author)} | 条目：{len(items)}</p><h2>一、核心研判</h2>{rep}<h2>二、情报证据链</h2><table><thead><tr><th>#</th><th>时间</th><th>等级</th><th>来源</th><th>标题/位置/摘要与预测</th><th>原文</th></tr></thead><tbody>{''.join(rows)}</tbody></table></body></html>"""
