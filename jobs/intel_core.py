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
import plotly.graph_objects as go
from openai import OpenAI
from fastembed import TextEmbedding
from docx import Document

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
    return hashlib.md5(str(text).encode("utf-8")).hexdigest()[:12]

NOISE_WORDS = [
    "football", "nfl", "nba", "mlb", "nhl", "army navy game", "army-navy",
    "army navy", "army beats navy", "navy beats army", "ncaa", "espn",
    "cbs sports", "olympic", "soccer", "basketball", "baseball", "hockey",
    "tennis", "golf", "橄榄球", "足球", "篮球", "网球", "高尔夫", "棒球",
    "冰球", "排球", "乒乓", "羽毛", "奥运", "金牌", "夺冠", "季后赛",
    "总决赛", "娱乐", "明星", "综艺"
]

def is_noise_title(title):
    lower = str(title).lower()
    return any(w in lower for w in NOISE_WORDS)

def parse_entities(val):
    if not val:
        return []
    try:
        ents = val if isinstance(val, list) else json.loads(val)
        if isinstance(ents, list):
            return [e for e in ents if isinstance(e, dict) and e.get("text")]
    except Exception:
        pass
    return []

def clean_query_for_supabase(q):
    return re.sub(r'[,()"\\]', " ", str(q)).strip()

def parse_time(val):
    if not val:
        return None
    try:
        dt = pd.to_datetime(val, errors="coerce", utc=True)
        if pd.isna(dt):
            return None
        return dt.to_pydatetime()
    except Exception:
        return None

OFFICIAL_KEYS = ["gov", "mil", "mod", "whitehouse", "un.org", "nato", "defense.gov", "mfa", "新华社", "新华网", "人民网", "央视", "国防部", "外交部", "国务院", "中国政府网"]
WIRE_KEYS = ["reuters", "apnews", "afp", "bloomberg", "xinhua", "路透", "美联社", "法新社", "彭博"]
MAINSTREAM_KEYS = ["nytimes", "wsj", "bbc", "cnn", "theguardian", "economist", "ft.com", "usni", "defensenews", "cnbc", "aljazeera", "环球", "观察者", "财新", "澎湃", "上观", "第一财经", "纽约时报", "华尔街日报", "经济学人", "金融时报"]

SOURCE_ZH_MAP = {
    "Google News": "谷歌新闻",
    "Google News Global": "谷歌新闻（全球）",
    "Google News 中文国际": "谷歌新闻（中文国际）",
    "国内综合资讯": "国内综合资讯",
    "日本动态-中文": "日本动态（中文）",
    "日本动态-英文": "日本动态（英文）",
    "官方/智库": "官方/智库"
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
    if s in SOURCE_ZH_MAP:
        return SOURCE_ZH_MAP[s]
    if s.startswith("日本-"):
        return s.replace("日本-", "日本专题·")
    return s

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
    global _EMBED_MODEL
    if _EMBED_MODEL is None:
        try:
            _EMBED_MODEL = TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
        except Exception:
            _EMBED_MODEL = None
    return _EMBED_MODEL

def get_ai_client():
    key = os.environ.get("DEEPSEEK_API_KEY", DEEPSEEK_API_KEY)
    if key:
        return OpenAI(api_key=key, base_url="https://api.deepseek.com")
    return OpenAI(api_key="ollama", base_url="http://127.0.0.1:11434/v1")

def get_model_name():
    return "deepseek-chat" if os.environ.get("DEEPSEEK_API_KEY", DEEPSEEK_API_KEY) else "qwen2.5"

def fetch_all_news(limit=200):
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/news?select=*&order=published_at.desc&limit={limit}", headers=HEADERS, timeout=12)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def fetch_recent_news(limit=40):
    return fetch_all_news(limit)

def fetch_history():
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/history?select=*&order=time.desc", headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def fetch_ledger(limit=100):
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/assessment_ledger?select=*&order=created_at.desc&limit={limit}", headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def fetch_subscriptions():
    if not BASE_URL:
        return []
    try:
        r = SESSION.get(f"{BASE_URL}/subscriptions?select=*&order=created_at.desc&limit=100", headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def save_subscription(name, keywords="", topic_tags="", region_tags="", min_level_rank=1, push_enabled=True, enabled=True):
    if not BASE_URL:
        return False
    payload = {
        "name": str(name).strip(),
        "keywords": str(keywords).strip(),
        "topic_tags": str(topic_tags).strip(),
        "region_tags": str(region_tags).strip(),
        "min_level_rank": int(min_level_rank),
        "push_enabled": bool(push_enabled),
        "enabled": bool(enabled),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    try:
        r = SESSION.post(f"{BASE_URL}/subscriptions", headers=HEADERS, json=payload, timeout=10)
        return r.status_code in [200, 201]
    except Exception:
        return False

def delete_subscription(sub_id):
    if not BASE_URL:
        return False
    try:
        r = SESSION.delete(f"{BASE_URL}/subscriptions?id=eq.{sub_id}", headers=HEADERS, timeout=10)
        return r.status_code in [200, 204]
    except Exception:
        return False

def was_pushed(item_key):
    if not BASE_URL:
        return False
    try:
        r = SESSION.get(f"{BASE_URL}/push_logs?item_key=eq.{urllib.parse.quote(str(item_key))}", headers=HEADERS, timeout=8)
        if r.status_code == 200 and r.json():
            return True
    except Exception:
        pass
    return False

def log_push(item_key, title, push_type):
    if not BASE_URL:
        return
    payload = {"item_key": str(item_key), "title": str(title)[:300], "push_type": str(push_type)}
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=merge-duplicates"
        SESSION.post(f"{BASE_URL}/push_logs", headers=h, json=payload, timeout=10)
    except Exception:
        pass

def get_gh_status():
    try:
        r = SESSION.get("https://api.github.com/repos/feng08-tech/ai-news-agent/actions/runs?per_page=1", timeout=8)
        if r.status_code == 200:
            runs = r.json().get("workflow_runs", [])
            if runs:
                run = runs[0]
                return {
                    "conclusion": run.get("conclusion") or run.get("status") or "unknown",
                    "updated_at": str(run.get("updated_at", ""))[:16].replace("T", " "),
                    "url": run.get("html_url", "")
                }
    except Exception:
        pass
    return None

def fetch_fulltext_raw(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"
    }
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
            text = trafilatura.extract(r.text)
            if text and len(text) > 150:
                return text[:6000], "ok"
    except Exception:
        pass
    try:
        jina = f"https://r.jina.ai/{real_url}"
        r2 = SESSION.get(jina, timeout=18)
        if r2.status_code == 200 and len(r2.text) > 150:
            return r2.text[:6000], "ok"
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
    payload = {
        "url": url, "title": str(title)[:300], "content": content,
        "status": status, "fetched_at": datetime.now().isoformat(), "error": ""
    }
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=merge-duplicates"
        SESSION.post(f"{BASE_URL}/article_cache", headers=h, json=payload, timeout=10)
    except Exception:
        pass
    return content, status

def fetch_google_rss(query, is_cn=True, max_records=10, source_name=None):
    try:
        if is_cn:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
        else:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        r = SESSION.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        if r.status_code != 200:
            return []
        root = ET.fromstring(r.content)
        articles = []
        for item in root.findall(".//item")[:max_records]:
            title = (item.findtext("title") or "").replace("\n", " ").strip()
            if not title or is_noise_title(title):
                continue
            pub_raw = item.findtext("pubDate") or ""
            try:
                pub_dt = datetime.strptime(pub_raw, "%a, %d %b %Y %H:%M:%S %Z")
                pub_fmt = pub_dt.strftime("%Y-%m-%d %H:%M")
            except Exception:
                pub_fmt = pub_raw or datetime.now().strftime("%Y-%m-%d %H:%M")
            articles.append({
                "title": title, "content": title, "summary": "",
                "source": source_name or ("国内综合资讯" if is_cn else "Google News"),
                "url": item.findtext("link") or "",
                "published_at": pub_fmt, "seendate": pub_fmt, "entities": []
            })
        return articles
    except Exception:
        return []

def fetch_domestic_news_now():
    return fetch_google_rss("中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会)", is_cn=True, max_records=12, source_name="国内综合资讯")

JAPAN_SECTIONS = {
    "🏛️ 首相与内阁": ("日本 (首相 OR 内阁 OR 自民党 OR 官房长官 OR 内阁支持率) when:3d",
                    '(Japan OR "Japanese PM" OR "Prime Minister" OR cabinet OR LDP) when:3d'),
    "🛡️ 防卫省与自卫队": ("日本 (防卫省 OR 自卫队 OR 安保三文件 OR 军费 OR 武器出口 OR 反击能力) when:3d",
                      '(Japan "Ministry of Defense" OR "Self-Defense Forces" OR "defense budget" OR "weapons export") when:3d'),
    "🤝 日美同盟": ("日本 (日美同盟 OR 驻日美军 OR 冲绳 OR 联合演习 OR 美国防长) when:3d",
                '(Japan US alliance OR "US Forces Japan" OR Okinawa OR "joint drill") when:3d'),
    "🇨🇳 中日关系": ("日本 (中日关系 OR 中国外交部 OR 钓鱼岛 OR 台海 OR 历史问题) when:3d",
                  '(Japan China relations OR Diaoyu OR Taiwan OR "Chinese Foreign Ministry" OR Japan-China) when:3d'),
    "🏦 日本央行与经济": ("日本 (日本央行 OR BOJ OR 日元 OR 通胀 OR 加息 OR GDP OR 经济) when:3d",
                    '(Japan "Bank of Japan" OR BOJ OR yen OR inflation OR "rate hike" OR GDP) when:3d'),
    "💻 科技与产业": ("日本 (半导体 OR 芯片 OR 丰田 OR 索尼 OR 人工智能 OR 机器人 OR 产业) when:3d",
                  '(Japan semiconductor OR chip OR Toyota OR Sony OR AI OR robotics) when:3d'),
}

def fetch_japan_section(section_key):
    if section_key not in JAPAN_SECTIONS:
        return []
    q_cn, q_en = JAPAN_SECTIONS[section_key]
    res_cn = fetch_google_rss(q_cn, is_cn=True, max_records=10, source_name=f"日本-{section_key}")
    res_en = fetch_google_rss(q_en, is_cn=False, max_records=8, source_name=f"日本-{section_key}")
    merged = {}
    for a in res_cn + res_en:
        k = str(a.get("url") or a.get("title")).strip()
        if k and k not in merged:
            merged[k] = a
    out = list(merged.values())
    out.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    return out

def fetch_japan_comprehensive():
    all_items = []
    seen = set()
    for sec in JAPAN_SECTIONS.keys():
        for a in fetch_japan_section(sec):
            k = str(a.get("url") or a.get("title")).strip()
            if k and k not in seen:
                seen.add(k)
                all_items.append(a)
    all_items.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    return all_items

def item_time(item):
    return parse_time(item.get("published_at") or item.get("seendate") or item.get("time"))

def infer_tags(title, is_cn=True):
    text = str(title).lower()
    cn_diplomacy_keys = [
        "外交部", "例行记者会", "发言人", "赵乐际", "王毅", "习近平", "李强", "韩正", "丁薛祥",
        "正式友好访问", "友好访问", "驻华大使", "会见", "会谈", "中联部", "国台办", "国防部",
        "国务院", "国务院常务会议", "发改委", "财政部", "商务部", "央行"
    ]
    if any(k in text for k in cn_diplomacy_keys):
        if any(k in text for k in ["外交部", "例行记者会", "发言人", "访问", "驻华大使", "会见", "会谈"]):
            return "外交与高层", "中国"
        return "国内政经", "中国"

    if any(k in text for k in ["日本", "japan", "tokyo", "首相", "自民党", "防卫省", "自卫队", "日本央行", "日美", "中日", "高市", "石破", "岸田"]):
        return "日本动态", "日本"
    if any(k in text for k in ["美国", "白宫", "特朗普", "trump", "white house", "pentagon", "五角大楼", "拜登", "nato", "北约", "欧盟", "european union", "eu "]):
        return "大国与欧美", "欧美"
    if any(k in text for k in ["中国", "国内", "解放军", "台海", "台湾", "南海", "北京", "上海", "中央", "全国人大", "政协"]):
        return "国内政经", "中国"
    if any(k in text for k in ["伊朗", "以色列", "加沙", "中东", "红海", "叙利亚", "沙特", "也门", "胡塞"]):
        return "中东局势", "中东"
    if any(k in text for k in ["俄罗斯", "乌克兰", "普京", "russia", "ukraine", "putin", "kremlin"]):
        return "俄乌与俄罗斯", "俄罗斯/乌克兰"
    if any(k in text for k in ["ai", "芯片", "半导体", "算力", "nvidia", "人工智能", "robot", "机器人"]):
        return "AI与科技", "全球"
    if any(k in text for k in ["经济", "通胀", "利率", "gdp", "economy", "inflation", "oil", "opec", "金融", "央行", "汇率"]):
        return "全球经济", "全球"

    if is_cn:
        return "国内政经", "中国"
    return "其他", "全球"

def analyze_with_ai(title, is_cn):
    topic_guess, region_guess = infer_tags(title, is_cn)
    key = os.environ.get("DEEPSEEK_API_KEY", DEEPSEEK_API_KEY)
    if not key:
        return title[:80], [], topic_guess, region_guess, (title[:80] if not is_cn else title)

    client = get_ai_client()
    prompt = f"""你是开源情报分析助手。请分析以下新闻标题：
"{title}"

严格输出纯 JSON（不要 markdown 代码块）：
{{
  "title_zh": "如果原标题为英文，翻译为简体中文；如果已是中文，原样返回",
  "summary": "60字以内中文核心摘要",
  "entities": [{{"text": "实体", "label": "ORG/PERSON/LOC"}}],
  "topic_tag": "日本动态/大国与欧美/国内政经/外交与高层/中东局势/俄乌与俄罗斯/AI与科技/全球经济/其他",
  "region_tag": "日本/欧美/中国/中东/俄罗斯/乌克兰/全球"
}}"""
    try:
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2, timeout=25
        )
        content = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "").strip()
        data = json.loads(content)
        return (
            data.get("summary", title[:80]),
            data.get("entities", []),
            data.get("topic_tag", topic_guess),
            data.get("region_tag", region_guess),
            data.get("title_zh", title)
        )
    except Exception as e:
        print(f"⚠️ AI 摘要失败: {e}")
        return title[:80], [], topic_guess, region_guess, title

def collect_articles():
    queries = [
        ('(geopolitics OR military OR defense OR NATO OR Russia OR Ukraine OR Iran OR Israel OR Taiwan OR "South China Sea") when:1d', False, "Google News Global"),
        ('(global economy OR inflation OR tariffs OR semiconductor OR "AI chips" OR energy OR oil OR OPEC) when:1d', False, "Google News Global"),
        ('日本 (首相 OR 自民党 OR 内阁 OR 防卫省 OR 自卫队 OR 日美 OR 中日 OR 央行 OR 经济 OR 外交) when:2d', True, "日本动态-中文"),
        ('(Japan OR Tokyo OR "Japanese government" OR "Self-Defense Forces" OR "Bank of Japan") (policy OR defense OR military OR economy OR diplomacy OR China OR US) when:2d', False, "日本动态-英文"),
        ('中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会) when:1d', True, "国内综合资讯"),
        ('site:defense.gov OR site:whitehouse.gov OR site:usni.org OR site:defensenews.com when:2d', False, "官方/智库"),
    ]
    merged = {}
    for q, is_cn, src_name in queries:
        for a in fetch_google_rss(q, is_cn=is_cn, max_records=6, source_name=src_name):
            k = str(a.get("url") or a.get("title")).strip()
            if k and k not in merged:
                merged[k] = a
        time.sleep(1)
    out = list(merged.values())
    out.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    return out[:40]

def is_domestic_only_item(it):
    if it.get("region_tag") in ["中国"]:
        return True
    title = str(it.get("title", ""))
    src = str(it.get("source", ""))
    text = f"{title} {src}".lower()
    foreign_markers = [
        "美国", "白宫", "特朗普", "拜登", "俄罗斯", "普京", "乌克兰", "北约", "欧盟", "欧洲",
        "中东", "伊朗", "以色列", "加沙", "红海", "叙利亚", "沙特", "土耳其",
        "日本", "东京", "韩国", "朝鲜", "印度", "台海", "台湾", "南海", "菲律宾", "东盟", "印太",
        "全球", "国际", "世界", "联合国", "制裁", "峰会", "大选", "五角大楼",
        "united states", "u.s.", "usa", "trump", "white house", "biden",
        "russia", "putin", "ukraine", "nato", "eu", "europe",
        "middle east", "iran", "israel", "gaza", "red sea",
        "japan", "tokyo", "korea", "india", "taiwan", "south china sea", "indo-pacific",
        "global", "world", "united nations", "sanction", "tariff", "oil", "opec",
        "semiconductor", "ai chips", "nvidia", "pentagon", "defense", "military"
    ]
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", title))
    has_foreign = any(m in text for m in foreign_markers)
    return has_cjk and not has_foreign

def build_daily_news_pool(scope="🌍 全球+国内综合", existing_news=None):
    if existing_news is not None:
        pool = list(existing_news)
    else:
        pool = fetch_all_news(200)
        extra = fetch_google_rss(
            '(geopolitics OR military OR defense OR NATO OR Russia OR Ukraine OR "Middle East" OR Japan) when:2d',
            is_cn=False, max_records=8, source_name="Google News Global"
        )
        seen = {str(x.get("url") or x.get("title")) for x in pool}
        for e in extra:
            k = str(e.get("url") or e.get("title"))
            if k not in seen:
                pool.append(e)
                seen.add(k)

    global_items = [x for x in pool if not is_domestic_only_item(x)]
    domestic_items = [x for x in pool if is_domestic_only_item(x)]
    global_items.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    domestic_items.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    if scope == "🌍 全球军政与地缘战略":
        return global_items[:30] if global_items else pool[:30]
    if scope == "🇨🇳 国内政经与战略动态":
        return domestic_items[:30] if domestic_items else pool[:30]
    return (global_items[:20] + domestic_items[:14])[:34] or pool[:30]

def generate_deep_daily_report(news_list, scope="🌍 全球+国内综合"):
    if not news_list:
        return "⚠️ 没有可用于生成内参的情报数据。"
    if scope == "🌍 全球军政与地缘战略":
        report_title = "《全球军政与地缘战略动态深度内参》"
        focus_req = "重点聚焦全球地缘博弈、大国关系、军事国防、局部冲突、制裁与能源航道安全。"
    elif scope == "🇨🇳 国内政经与战略动态":
        report_title = "《国内政经与战略动态深度内参》"
        focus_req = "重点聚焦中国国内政策、宏观经济、产业科技、国防外交与社情动态。"
    else:
        report_title = "《全球政军与国内政经深度内参》"
        focus_req = "必须同时覆盖全球主要地区（美国/欧洲/俄乌/中东/印太/日本/台海/南海）与中国国内政经动向。"

    lines = []
    for idx, it in enumerate(news_list[:28], 1):
        title = it.get("title_zh") or it.get("title", "无标题")
        raw = it.get("title", "")
        summary = it.get("summary", "")
        source = it.get("source", "未知来源")
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        lvl = get_source_level(raw, source)["label"]
        region_tag = "国内" if is_domestic_only_item(it) else "全球/国际"
        lines.append(f"{idx}. [{pub}] [{region_tag}] 来源:{source}（{lvl}）| 标题:{title} | 摘要:{summary or '无'}")

    today_str = datetime.now().strftime("%Y年%m月%d日")
    prompt = f"""你是一名顶级开源情报首席分析师。请严格基于以下 {len(lines)} 条情报数据，撰写{report_title}（{today_str}）。

【范围要求】{focus_req}

【情报数据】
{chr(10).join(lines)}

【输出要求】
引用具体事实与来源，判断必须明确并标注置信度（高/中/低），按以下五部分输出：
1. 核心研判与明确判断
2. 重点情报详细梳理
3. 多源对比与舆论倾向
4. 趋势推演与风险预警（短期1-7天、中期1-3月、A/B/C情景）
5. 下一步关键观察指标
"""
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是资深全球政军与地缘情报研判主管。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3, timeout=50
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 深度内参生成失败: {e}"

def generate_japan_report(items):
    if not items:
        return "⚠️ 暂无日本专题情报。"
    lines = []
    for idx, it in enumerate(items[:25], 1):
        t = it.get("title_zh") or it.get("title", "")
        pub = str(it.get("published_at") or "")[:16]
        src = zh_source_name(it.get("source", ""))
        summary = it.get("summary", "")
        lines.append(f"{idx}. [{pub}] {src} | {t} | {summary}")
    today_str = datetime.now().strftime("%Y年%m月%d日")
    prompt = f"""你是一名顶级日本问题与亚太战略研究员。请严格基于以下日本专题情报，撰写《日本全动态深度专题内参》（{today_str}）。

【情报数据】
{chr(10).join(lines)}

要求：
1. 按六大板块梳理：首相与内阁、防卫省与自卫队、日美同盟、中日关系、日本央行与经济、科技与产业。
2. 必须给出明确判断与置信度（高/中/低）。
3. 趋势推演与后续观察指标。
"""
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是资深日本政军经与中日关系研判专家。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3, timeout=50
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 日本专题内参生成失败: {e}"

def save_deep_report_to_history(report_text, scope="🌍 全球+国内综合"):
    if not BASE_URL:
        return "error: 未配置 Supabase"
    payload = {
        "topic": f"[每日内参][{scope}] 全球军政与国内政经深度内参 {datetime.now().strftime('%Y-%m-%d')}",
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary": report_text
    }
    try:
        r = SESSION.post(f"{BASE_URL}/history", headers=HEADERS, json=payload, timeout=15)
        return "success" if r.status_code in [200, 201] else f"error: {r.text}"
    except Exception as e:
        return f"error: {e}"

def send_to_wecom(markdown_content):
    if not WECOM_WEBHOOK:
        return "未配置企业微信 Webhook"
    try:
        content = str(markdown_content)[:1500]
        payload = {"msgtype": "markdown", "markdown": {"content": content}}
        r = SESSION.post(WECOM_WEBHOOK, json=payload, timeout=10)
        if r.status_code == 200 and r.json().get("errcode") == 0:
            return "success"
        return "fail"
    except Exception:
        return "fail"

def translate_titles(titles_tuple):
    if not titles_tuple:
        return []
    cleaned = [str(t).replace("\n", " ").strip() for t in titles_tuple]
    result = list(cleaned)
    need_idx = [i for i, t in enumerate(cleaned) if t and not re.search(r"[\u4e00-\u9fff]", t)]
    if not need_idx:
        return result
    to_tr = [cleaned[i] for i in need_idx]
    prompt = (
        "请将以下英文新闻标题翻译成简体中文。要求：\n"
        "1. 严格按输入顺序，每条译文占一行；\n"
        "2. 只输出中文译文，不要编号、不要引号、不要任何解释；\n"
        "3. 专有名词使用常见中文译名，并保留括号英文缩写（如有必要）。\n\n"
        + "\n".join(to_tr)
    )
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名专业新闻翻译，只输出译文，不输出解释。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1, timeout=25
        )
        raw = resp.choices[0].message.content.strip()
        lines = [re.sub(r"^\d+[\.、\)\s]+", "", x).strip().strip('"“”') for x in raw.split("\n") if x.strip()]
        if len(lines) == len(to_tr):
            for idx, tr in zip(need_idx, lines):
                if tr:
                    result[idx] = tr
        elif len(to_tr) == 1 and lines:
            tr = "".join(lines).strip().strip('"“”')
            if tr:
                result[need_idx[0]] = tr
        else:
            for idx, orig in zip(need_idx, to_tr):
                try:
                    r2 = client.chat.completions.create(
                        model=get_model_name(),
                        messages=[
                            {"role": "system", "content": "你是一名专业新闻翻译，只输出译文。"},
                            {"role": "user", "content": f"将下面的英文新闻标题翻译成简体中文，只输出译文，不要编号或解释：\n{orig}"}
                        ],
                        temperature=0.1, timeout=15
                    )
                    tr2 = r2.choices[0].message.content.strip().replace("\n", " ").strip('"“”')
                    if tr2:
                        result[idx] = tr2
                except Exception:
                    pass
        return result
    except Exception:
        return result

def generate_smart_assessment(title, content="", source="", url=""):
    if not str(title).strip():
        return "⚠️ 缺少原文内容。"
    try:
        client = get_ai_client()
        prompt = f"""你是一名资深开源情报（OSINT）研判专家。请严格基于以下原文进行智能研判，禁止编造。

【原文标题】{title}
【原文内容/摘要】{content if content else title}
【来源】{source if source else "未知信源"}
【原文链接】{url if url else "无"}

请按以下结构输出中文研判：
### 🧠 结构化智能研判
- **证据链与核心事实**：列出核心事实，并标注 `[依据1] 原文标题/来源`。
- **信源等级与可信度**：说明信源等级与验证缺口。
- **背景与各方意图研判**：分析动因、各方意图或舆论导向。
- **影响与趋势判断**：明确结论，并标注 `置信度：高/中/低`、`紧迫度：立即关注/持续观察/低`、`时间窗口：1-7天/1-3月/长期`。
- **情景推演（A/B/C）**：A基准情景、B升级情景（含触发条件）、C缓和情景（含触发条件）。
- **后续关键观察指标**：2-3 个可验证信号。
"""
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[{"role": "system", "content": "你是一名严谨、结论明确的情报研判专家。"}, {"role": "user", "content": prompt}],
            temperature=0.3, timeout=30
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 智能研判失败: {e}"

def analyze_multi_source(topic, titles_tuple):
    if not titles_tuple:
        return "⚠️ 未找到足够报道。"
    prompt = f"你是一名开源情报分析师。正在对《{topic}》进行多源交叉验证。报道标题：\n\n"
    for i, title in enumerate(titles_tuple[:6], 1):
        prompt += f"{i}. {title}\n"
    prompt += "\n请输出：1.共识点；2.分歧与细节差异；3.舆论/信息战倾向研判；4.综合判断与置信度。"
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[{"role": "system", "content": "你是资深情报研判专家。"}, {"role": "user", "content": prompt}],
            temperature=0.2, timeout=30
        )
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
        "source": item.get("source", ""), "url": item.get("url", ""),
        "topic_tag": item.get("topic_tag", ""), "region_tag": item.get("region_tag", ""),
        "assessment": assess_text[:6000],
        "confidence": meta["confidence"], "urgency": meta["urgency"],
        "time_window": meta["time_window"], "status": status,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    try:
        r = SESSION.post(f"{BASE_URL}/assessment_ledger", headers=HEADERS, json=payload, timeout=12)
        return r.status_code in [200, 201]
    except Exception:
        return False

def update_ledger_status(ledger_id, new_status):
    if not BASE_URL:
        return False
    try:
        r = SESSION.patch(
            f"{BASE_URL}/assessment_ledger?id=eq.{ledger_id}",
            headers=HEADERS,
            json={"status": new_status, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")},
            timeout=10
        )
        return r.status_code in [200, 204]
    except Exception:
        return False

def snooze_ledger(ledger_id, days=7):
    if not BASE_URL:
        return False
    new_dt = (datetime.now() + timedelta(days=days)).isoformat()
    try:
        r = SESSION.patch(
            f"{BASE_URL}/assessment_ledger?id=eq.{ledger_id}",
            headers=HEADERS,
            json={"remind_after": new_dt, "notified_due": False, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")},
            timeout=10
        )
        return r.status_code in [200, 204]
    except Exception:
        return False

def mark_ledger_notified(ledger_id):
    if not BASE_URL:
        return False
    try:
        r = SESSION.patch(
            f"{BASE_URL}/assessment_ledger?id=eq.{ledger_id}",
            headers=HEADERS,
            json={"notified_due": True, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")},
            timeout=10
        )
        return r.status_code in [200, 204]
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
            now_cmp = datetime.now(remind_after.tzinfo) if remind_after.tzinfo else now
            if now_cmp < remind_after:
                continue
            due.append(r)
            continue
        created = parse_time(r.get("created_at"))
        if not created:
            continue
        tw = str(r.get("time_window", ""))
        days = 7
        if "1-3" in tw or "1-3月" in tw:
            days = 90
        elif "长期" in tw:
            days = 365
        now_cmp = datetime.now(created.tzinfo) if created.tzinfo else now
        if now_cmp >= created + timedelta(days=days):
            due.append(r)
    return due, pending_cnt

def classify_push_level(item):
    text = f"{item.get('title', '')} {item.get('title_zh', '')} {item.get('summary', '')}".lower()
    source = item.get("source", "")
    lvl = get_source_level(item.get("title", ""), source)
    burst_kw = ["袭击", "导弹", "战争", "开战", "制裁", "军演", "突发", "政变", "爆炸", "空袭", "核", "attack", "strike", "war", "sanction", "missile", "coup", "explosion", "airstrike", "nuclear"]
    if any(k in text for k in burst_kw) and lvl["rank"] >= 2:
        return "burst"
    return "normal"

def item_matches_subscription(item, sub):
    if not sub.get("enabled", True):
        return False
    if not sub.get("push_enabled", True):
        return False
    lvl = get_source_level(item.get("title", ""), item.get("source", ""))
    if lvl["rank"] < int(sub.get("min_level_rank", 1) or 1):
        return False
    topic = str(item.get("topic_tag", "")).strip()
    region = str(item.get("region_tag", "")).strip()
    sub_topics = [x.strip() for x in str(sub.get("topic_tags", "")).split(",") if x.strip()]
    sub_regions = [x.strip() for x in str(sub.get("region_tags", "")).split(",") if x.strip()]
    if sub_topics and topic not in sub_topics:
        return False
    if sub_regions and region not in sub_regions:
        return False
    kws = [x.strip().lower() for x in str(sub.get("keywords", "")).split(",") if x.strip()]
    if kws:
        hay = f"{item.get('title', '')} {item.get('title_zh', '')} {item.get('content', '')} {item.get('summary', '')}".lower()
        if not any(k in hay for k in kws):
            return False
    return True

def push_burst_and_subscription_alerts(items):
    subs = fetch_subscriptions()
    burst_sent = 0
    sub_sent = 0
    for it in items:
        key = stable_key(f"{it.get('title', '')}|{it.get('url', '')}")
        if was_pushed(key):
            continue
        title_zh = it.get("title_zh") or it.get("title", "")
        raw_title = it.get("title", "")
        url = it.get("url", "")
        summary = str(it.get("summary", ""))[:140]
        topic = it.get("topic_tag", "")
        region = it.get("region_tag", "")
        level = classify_push_level(it)
        matched_subs = [s.get("name", "") for s in subs if item_matches_subscription(it, s)]
        if level == "burst":
            extra = f"\n> **摘要：** {summary}" if summary else ""
            res = send_to_wecom(
                f"### ⚡ 突发情报警报\n> **中文：** {title_zh}\n> **原文：** {raw_title[:140]}{extra}\n> **主题/区域：** {topic}/{region}\n> **来源：** {it.get('source', '未知')}\n\n[点击查看原文]({url})\n[打开指挥中心]({SITE_URL})"
            )
            if res == "success":
                log_push(key, title_zh, "burst")
                burst_sent += 1
            continue
        if matched_subs:
            sub_names = "、".join(matched_subs[:3])
            extra = f"\n> **摘要：** {summary}" if summary else ""
            res = send_to_wecom(
                f"### 📨 订阅命中：{sub_names}\n> **中文：** {title_zh}\n> **原文：** {raw_title[:140]}{extra}\n> **主题/区域：** {topic}/{region}\n\n[点击查看原文]({url})\n[打开指挥中心]({SITE_URL})"
            )
            if res == "success":
                log_push(key, title_zh, f"sub:{sub_names}")
                sub_sent += 1
    return burst_sent, sub_sent

def hybrid_search(query):
    if not BASE_URL:
        return [], "未配置 Supabase"
    kw = clean_query_for_supabase(query)
    kw_results, sem_results = [], []
    if kw:
        try:
            r = SESSION.get(
                f"{BASE_URL}/news?select=*&or=(title.ilike.*{kw}*,title_zh.ilike.*{kw}*,content.ilike.*{kw}*,summary.ilike.*{kw}*)&limit=30",
                headers=HEADERS, timeout=12
            )
            if r.status_code == 200:
                kw_results = r.json()
        except Exception:
            kw_results = []
    model = get_embedding_model()
    if model:
        try:
            embedding = list(model.embed([query]))[0].tolist()
            r = SESSION.post(
                f"{BASE_URL}/rpc/match_news", headers=HEADERS,
                json={"query_embedding": embedding, "match_threshold": 0.12, "match_count": 25},
                timeout=12
            )
            if r.status_code == 200:
                sem_results = r.json()
        except Exception:
            sem_results = []
    merged = {}
    for it in kw_results:
        key = str(it.get("id") or it.get("title"))
        it["hit_type"] = "关键词命中"
        it["score"] = 0.75
        merged[key] = it
    for it in sem_results:
        key = str(it.get("id") or it.get("title"))
        sim = float(it.get("similarity", 0) or 0)
        if key in merged:
            merged[key]["similarity"] = sim
            merged[key]["hit_type"] = "关键词+语义命中"
            merged[key]["score"] = max(float(merged[key].get("score", 0) or 0), sim + 0.25)
        else:
            it["hit_type"] = "语义命中"
            it["score"] = sim
            merged[key] = it

    # 重排：信源等级 + 时间新鲜度加权
    now = datetime.now().astimezone()
    for it in merged.values():
        base = float(it.get("score", 0) or 0)
        lvl_rank = get_source_level(it.get("title", ""), it.get("source", ""))["rank"]
        dt = item_time(it)
        fresh = 0.0
        if dt:
            try:
                age_days = max(0, (now - dt).days)
                fresh = max(0.0, 0.15 - 0.01 * age_days)
            except Exception:
                fresh = 0.0
        it["score"] = base + 0.05 * lvl_rank + fresh

    results = list(merged.values())
    results.sort(key=lambda x: float(x.get("score", 0) or 0), reverse=True)

    fallback = ""
    if not results:
        try:
            r3 = SESSION.get(f"{BASE_URL}/news?select=*&order=published_at.desc&limit=10", headers=HEADERS, timeout=10)
            if r3.status_code == 200:
                results = r3.json()
                for it in results:
                    it["hit_type"] = "最新兜底"
                    it["score"] = 0.1
                fallback = "未精确命中，以下展示库中最新 10 条原文供参考。"
        except Exception:
            pass
    return results, fallback

def rag_answer(query, chat_history=None):
    """带引用编号的 RAG 问答：混合检索 + 来源编号。"""
    chat_history = chat_history or []
    results, fallback = hybrid_search(query)
    if not results:
        return {"answer": "抱歉，情报库中暂未检索到相关信息，建议先抓取最新数据。", "citations": [], "fallback": fallback}

    # 最多取前 6 条作为参考资料
    picked = []
    seen = set()
    for it in results:
        key = str(it.get("id") or it.get("title") or it.get("url"))
        if key in seen:
            continue
        seen.add(key)
        picked.append(it)
        if len(picked) >= 6:
            break

    context_lines = []
    citations = []
    for idx, it in enumerate(picked, 1):
        t_zh = it.get("title_zh") or it.get("title", "无标题")
        t_raw = it.get("title", "")
        src = it.get("source", "未知")
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        url = it.get("url", "")
        summary = it.get("summary", "")
        snippet = str(it.get("content", ""))[:240] if it.get("content") and it.get("content") != t_raw else ""
        context_lines.append(
            f"[{idx}] 标题：{t_zh}\n原文：{t_raw}\n来源：{src} | 时间：{pub}\n摘要：{summary or '无'}\n片段：{snippet or '无'}\n链接：{url}\n"
        )
        citations.append({
            "idx": idx,
            "title": t_zh,
            "raw_title": t_raw,
            "source": src,
            "time": pub,
            "url": url
        })

    context = "\n".join(context_lines)
    hist_text = ""
    if chat_history:
        recent_hist = chat_history[-4:]
        hist_text = "\n".join([f"{m.get('role', 'user')}: {m.get('content', '')[:200]}" for m in recent_hist])

    prompt = f"""你是资深政经与军政情报分析参谋。请严格基于以下参考资料回答问题，禁止编造。
回答中必须使用 `[1]`、`[2]` 这样的编号引用对应参考资料；如果参考资料不足以回答，请明确说明“现有情报不足以确认”，并指出建议补充的信源方向。

【最近对话】
{hist_text or "无"}

【参考资料】
{context}

【用户问题】
{query}

请按以下结构输出：
### 🎯 研判结论
（明确结论 + 置信度：高/中/低，并带引用编号）

### 📌 关键依据
- 分条列出事实，每条后带 `[编号]`

### 🔭 后续观察建议
- 2-3 个可验证信号
"""
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名严谨的情报参谋，只基于参考资料回答，必须带引用编号。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.25, timeout=35
        )
        answer = resp.choices[0].message.content
    except Exception as e:
        answer = f"⚠️ RAG 参谋生成失败: {e}"
    return {"answer": answer, "citations": citations, "fallback": fallback}

def apply_filters(items, filter_days=0, selected_sources=None, min_level_rank=0, sort_by="最新优先"):
    out = []
    now = datetime.now().astimezone()
    selected_sources = selected_sources or []
    for it in items:
        if is_noise_title(it.get("title", "")):
            continue
        dt = item_time(it)
        if filter_days and filter_days > 0:
            if dt is None:
                continue
            try:
                if (now - dt).days > filter_days:
                    continue
            except Exception:
                continue
        if selected_sources:
            src = str(it.get("source", ""))
            if not any(s == src for s in selected_sources):
                continue
        if min_level_rank > 0:
            rank = get_source_level(it.get("title", ""), it.get("source", ""))["rank"]
            if rank < min_level_rank:
                continue
        out.append(it)
    if sort_by == "热度优先":
        out.sort(key=lambda x: len(parse_entities(x.get("entities"))), reverse=True)
    elif sort_by == "相关性优先":
        out.sort(key=lambda x: float(x.get("score", x.get("similarity", 0)) or 0), reverse=True)
    else:
        out.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    return out

def tokenize_title(title):
    text = str(title).lower()
    words = set(re.findall(r"[a-z]{4,}", text))
    cn = re.sub(r"[^\u4e00-\u9fff]", "", text)
    grams = set(cn[i:i+2] for i in range(max(0, len(cn) - 1)))
    return words | grams

def cluster_news(items, max_clusters=10):
    clusters = []
    for it in items[:160]:
        if is_noise_title(it.get("title", "")):
            continue
        ents = {e.get("text", "").lower() for e in parse_entities(it.get("entities")) if e.get("text")}
        toks = tokenize_title(it.get("title_zh") or it.get("title", ""))
        placed = False
        for cl in clusters:
            ent_common = len(ents & cl["entities"])
            tok_j = len(toks & cl["tokens"]) / max(1, len(toks | cl["tokens"]))
            if ent_common >= 2 or (ent_common >= 1 and tok_j >= 0.25) or tok_j >= 0.5:
                cl["items"].append(it)
                cl["entities"] |= ents
                cl["tokens"] |= toks
                placed = True
                break
        if not placed:
            clusters.append({"items": [it], "entities": set(ents), "tokens": set(toks)})
    clusters.sort(key=lambda c: len(c["items"]), reverse=True)
    return clusters[:max_clusters]

LOC_COORDS = {
    "中国": ("中国", 35.0, 105.0), "china": ("中国", 35.0, 105.0),
    "北京": ("北京", 39.9, 116.4), "beijing": ("北京", 39.9, 116.4),
    "上海": ("上海", 31.2, 121.5), "shanghai": ("上海", 31.2, 121.5),
    "台湾": ("台湾", 23.7, 121.0), "台海": ("台海", 24.0, 119.5), "taiwan": ("台湾", 23.7, 121.0),
    "南海": ("南海", 12.0, 114.0), "south china sea": ("南海", 12.0, 114.0),
    "美国": ("美国", 38.0, -97.0), "united states": ("美国", 38.0, -97.0),
    "伊朗": ("伊朗", 32.0, 53.0), "iran": ("伊朗", 32.0, 53.0),
    "德黑兰": ("德黑兰", 35.7, 51.4), "tehran": ("德黑兰", 35.7, 51.4),
    "俄罗斯": ("俄罗斯", 60.0, 90.0), "russia": ("俄罗斯", 60.0, 90.0),
    "莫斯科": ("莫斯科", 55.75, 37.6), "moscow": ("莫斯科", 55.75, 37.6),
    "乌克兰": ("乌克兰", 49.0, 32.0), "ukraine": ("乌克兰", 49.0, 32.0),
    "基辅": ("基辅", 50.45, 30.5), "kyiv": ("基辅", 50.45, 30.5),
    "日本": ("日本", 36.0, 138.0), "japan": ("日本", 36.0, 138.0),
    "东京": ("东京", 35.7, 139.7), "tokyo": ("东京", 35.7, 139.7),
    "以色列": ("以色列", 31.0, 34.8), "israel": ("以色列", 31.0, 34.8),
    "加沙": ("加沙", 31.5, 34.5), "gaza": ("加沙", 31.5, 34.5),
    "红海": ("红海", 20.0, 38.0), "red sea": ("红海", 20.0, 38.0),
    "印度": ("印度", 21.0, 78.0), "india": ("印度", 21.0, 78.0)
}

def build_map_df(items):
    counts = {}
    for it in items:
        texts = [str(e.get("text", "")) for e in parse_entities(it.get("entities"))] + [str(it.get("title_zh") or it.get("title", ""))]
        seen = set()
        for text in texts:
            lower = text.lower()
            for key, (name, lat, lon) in LOC_COORDS.items():
                if key in lower and name not in seen:
                    counts[name] = counts.get(name, 0) + 1
                    seen.add(name)
    rows = []
    for name, cnt in counts.items():
        for key, (nm, lat, lon) in LOC_COORDS.items():
            if nm == name:
                rows.append({"name": name, "lat": lat, "lon": lon, "count": cnt})
                break
    return pd.DataFrame(rows)

def build_entity_graph(items):
    freq, types, cooccur = {}, {}, {}
    for it in items:
        names = []
        for e in parse_entities(it.get("entities")):
            txt = str(e.get("text", "")).strip()
            lbl = str(e.get("label", ""))
            if not txt:
                continue
            freq[txt] = freq.get(txt, 0) + 1
            types.setdefault(txt, lbl)
            names.append(txt)
        uniq = list(set(names))
        for i in range(len(uniq)):
            for j in range(i + 1, len(uniq)):
                pair = tuple(sorted([uniq[i], uniq[j]]))
                cooccur[pair] = cooccur.get(pair, 0) + 1
    top_nodes = sorted(freq.items(), key=lambda x: x[1], reverse=True)[:12]
    node_names = [n for n, _ in top_nodes]
    if not node_names:
        return None
    pos = {}
    n = len(node_names)
    for i, name in enumerate(node_names):
        ang = 2 * math.pi * i / max(1, n)
        pos[name] = (math.cos(ang), math.sin(ang))
    edge_x, edge_y = [], []
    for (a, b), _ in sorted(cooccur.items(), key=lambda x: x[1], reverse=True)[:20]:
        if a in pos and b in pos:
            x0, y0 = pos[a]
            x1, y1 = pos[b]
            edge_x += [x0, x1, None]
            edge_y += [y0, y1, None]
    node_x = [pos[n][0] for n in node_names]
    node_y = [pos[n][1] for n in node_names]
    node_size = [10 + min(28, freq[n] * 2) for n in node_names]
    color_map = {"ORG": "#3b82f6", "LOC": "#10b981", "PERSON": "#f59e0b", "GPE": "#10b981"}
    node_colors = [color_map.get(types.get(n, ""), "#64748b") for n in node_names]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=edge_x, y=edge_y, mode="lines", line=dict(width=1, color="#cbd5e1"), hoverinfo="none"))
    fig.add_trace(go.Scatter(
        x=node_x, y=node_y, mode="markers+text", text=node_names, textposition="top center",
        marker=dict(size=node_size, color=node_colors, line=dict(width=1, color="#ffffff")),
        hovertemplate="<b>%{text}</b><br>出现次数: %{customdata}<extra></extra>",
        customdata=[freq[n] for n in node_names], textfont=dict(color="#334155")
    ))
    fig.update_layout(
        showlegend=False, height=360, margin=dict(l=10, r=10, t=30, b=10),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#334155"), xaxis=dict(visible=False), yaxis=dict(visible=False),
        title=dict(text="🕸️ 高频实体共现关系图谱", font=dict(color="#1e293b", size=16))
    )
    return fig

def make_formal_html_report(title, items, report_text="", author="首席分析师团队"):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    level_counter = Counter()
    entity_counter = Counter()
    for it in items[:30]:
        lvl = get_source_level(it.get("title", ""), it.get("source", ""))["label"]
        level_counter[lvl] += 1
        for e in parse_entities(it.get("entities")):
            if e.get("label") in ["LOC", "ORG", "PERSON", "GPE"]:
                entity_counter[e.get("text", "")] += 1
    level_rows = "".join([f"<tr><td>{html.escape(str(k))}</td><td>{v}</td></tr>" for k, v in level_counter.most_common()])
    ent_rows = "".join([f"<tr><td>{html.escape(str(k))}</td><td>{v}</td></tr>" for k, v in entity_counter.most_common(10)])
    evidence_rows = []
    for idx, it in enumerate(items[:30], 1):
        t_zh = it.get("title_zh") or it.get("title", "无标题")
        t_raw = it.get("title", "")
        src = it.get("source", "未知")
        lvl = get_source_level(t_raw, src)
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        url = it.get("url", "")
        summary = it.get("summary", "")
        raw_note = f"<div class='muted'>原文：{html.escape(str(t_raw))}</div>" if t_zh != t_raw else ""
        evidence_rows.append(f"""<tr><td>{idx}</td><td>{html.escape(pub)}</td><td><span class="lvl">{html.escape(lvl['label'])}</span></td><td>{html.escape(str(src))}<div class="muted">{html.escape(str(lvl['media']))}</div></td><td><strong>{html.escape(str(t_zh))}</strong>{raw_note}{('<div class="summary">洞察：' + html.escape(str(summary)) + '</div>') if summary else ''}</td><td>{('<a href="' + html.escape(str(url)) + '">链接</a>') if url else '-'}</td></tr>""")
    report_html = "".join([f"<p>{html.escape(line)}</p>" for line in str(report_text or "（未生成长篇内参，以下为情报证据链。）").split("\n") if line.strip()])
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>{html.escape(title)}</title><style>@page{{size:A4;margin:18mm 14mm;}}body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#0f172a;background:#fff;line-height:1.6;}}.cover{{border-bottom:3px solid #1e3a8a;padding-bottom:16px;margin-bottom:24px;}}.secret{{display:inline-block;background:#fee2e2;color:#991b1b;border:1px solid #fca5a5;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:700;}}h1{{font-size:24px;color:#1e3a8a;margin:12px 0 6px;}}h2{{font-size:17px;color:#1e40af;border-left:4px solid #3b82f6;padding-left:8px;margin-top:24px;}}.meta{{color:#475569;font-size:13px;}}.muted{{color:#64748b;font-size:12px;}}.summary{{color:#1e3a8a;background:#eff6ff;border:1px solid #bfdbfe;padding:6px 8px;border-radius:6px;font-size:12px;margin-top:4px;}}table{{width:100%;border-collapse:collapse;margin:10px 0 18px;font-size:12px;}}th,td{{border:1px solid #cbd5e1;padding:6px 8px;text-align:left;vertical-align:top;}}th{{background:#e2e8f0;color:#1e293b;}}.lvl{{background:#e0f2fe;color:#075985;padding:1px 6px;border-radius:10px;font-size:11px;}}.toc{{background:#f8fafc;border:1px solid #e2e8f0;padding:10px 14px;border-radius:8px;}}@media print{{.no-print{{display:none;}}}}</style></head><body><div class="no-print" style="margin-bottom:12px;"><button onclick="window.print()" style="padding:8px 14px;background:#2563eb;color:#fff;border:none;border-radius:6px;cursor:pointer;font-weight:600;">🖨️ 打印 / 另存为 PDF</button></div><div class="cover"><span class="secret">密级：内部研判 / 仅限决策层</span><h1>{html.escape(title)}</h1><div class="meta">生成时间：{now} &nbsp;|&nbsp; 编制：{html.escape(author)} &nbsp;|&nbsp; 情报条目数：{len(items)}</div></div><div class="toc"><strong>目录：</strong><div>一、核心研判摘要</div><div>二、统计摘要（信源等级分布 / 高频实体 Top 10）</div><div>三、情报条目与证据链</div><div>四、来源附录</div></div><h2>一、核心研判摘要</h2>{report_html}<h2>二、统计摘要</h2><h3>信源等级分布</h3><table><thead><tr><th>信源等级</th><th>数量</th></tr></thead><tbody>{level_rows or '<tr><td colspan="2">无</td></tr>'}</tbody></table><h3>高频实体 Top 10</h3><table><thead><tr><th>实体</th><th>出现次数</th></tr></thead><tbody>{ent_rows or '<tr><td colspan="2">无</td></tr>'}</tbody></table><h2>三、情报条目与证据链</h2><table><thead><tr><th>#</th><th>时间</th><th>等级</th><th>来源</th><th>中文标题与洞察</th><th>原文</th></tr></thead><tbody>{''.join(evidence_rows) or '<tr><td colspan="6">暂无情报条目</td></tr>'}</tbody></table><h2>四、来源附录</h2><p>本简报基于情报库与实时信源自动汇总，AI 研判结论需结合原文链接人工复核。建议定期轮换 Supabase / DeepSeek / Webhook 密钥。</p></body></html>"""

def make_brief_markdown(title, items, report_text=""):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"# {title}", "", "- **密级**：内部研判 / 仅限决策层", f"- **生成时间**：{now}", f"- **情报条目数**：{len(items)}", "", "## 一、核心研判摘要", report_text if report_text else "（未生成长篇内参，以下为情报条目证据链。）", "", "## 二、情报条目与证据链", ""]
    for idx, it in enumerate(items[:30], 1):
        t_zh = it.get("title_zh") or it.get("title", "无标题")
        t_raw = it.get("title", "")
        src = it.get("source", "未知")
        lvl = get_source_level(t_raw, src)
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        url = it.get("url", "")
        summary = it.get("summary", "")
        lines.append(f"{idx}. **[{lvl['label']}] {t_zh}**")
        if t_zh != t_raw:
            lines.append(f"   - 原文标题：{t_raw}")
        lines.append(f"   - 来源：{src}（{lvl['media']}） | 时间：{pub}")
        if url:
            lines.append(f"   - 原文：{url}")
        if summary:
            lines.append(f"   - 洞察：{summary}")
        lines.append("")
    lines += ["## 三、来源附录", "AI 研判结论需结合原文链接人工复核。"]
    return "\n".join(lines)

def make_docx_bytes(title, items, report_text=""):
    doc = Document()
    doc.add_heading(title, level=0)
    p = doc.add_paragraph()
    p.add_run("密级：内部研判 / 仅限决策层\n")
    p.add_run(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n")
    p.add_run(f"情报条目数：{len(items)}")
    doc.add_heading("一、核心研判摘要", level=1)
    if report_text:
        for line in str(report_text).split("\n"):
            if line.strip():
                doc.add_paragraph(line)
    else:
        doc.add_paragraph("（未生成长篇内参，以下为情报条目证据链。）")
    doc.add_heading("二、统计摘要", level=1)
    level_counter = Counter()
    entity_counter = Counter()
    for it in items[:30]:
        lvl = get_source_level(it.get("title", ""), it.get("source", ""))["label"]
        level_counter[lvl] += 1
        for e in parse_entities(it.get("entities")):
            if e.get("label") in ["LOC", "ORG", "PERSON", "GPE"]:
                entity_counter[e.get("text", "")] += 1
    if level_counter:
        doc.add_paragraph("表 1：信源等级分布")
        table1 = doc.add_table(rows=1, cols=2)
        hdr = table1.rows[0].cells
        hdr[0].paragraphs[0].add_run("信源等级").bold = True
        hdr[1].paragraphs[0].add_run("数量").bold = True
        for lvl, cnt in level_counter.most_common():
            row = table1.add_row().cells
            row[0].text = str(lvl)
            row[1].text = str(cnt)
    if entity_counter:
        doc.add_paragraph("表 2：高频实体 Top 10")
        table2 = doc.add_table(rows=1, cols=2)
        hdr = table2.rows[0].cells
        hdr[0].paragraphs[0].add_run("实体").bold = True
        hdr[1].paragraphs[0].add_run("出现次数").bold = True
        for ent, cnt in entity_counter.most_common(10):
            row = table2.add_row().cells
            row[0].text = str(ent)
            row[1].text = str(cnt)
    doc.add_heading("三、情报条目与证据链", level=1)
    table3 = doc.add_table(rows=1, cols=6)
    hdr = table3.rows[0].cells
    for i, name in enumerate(["序号", "时间", "等级", "来源", "中文标题", "链接"]):
        hdr[i].paragraphs[0].add_run(name).bold = True
    for idx, it in enumerate(items[:25], 1):
        t_zh = it.get("title_zh") or it.get("title", "无标题")
        src = it.get("source", "未知")
        lvl = get_source_level(it.get("title", ""), src)["label"]
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        url = it.get("url", "")
        summary = it.get("summary", "")
        row = table3.add_row().cells
        row[0].text = str(idx)
        row[1].text = pub
        row[2].text = lvl
        row[3].text = str(src)
        row[4].text = str(t_zh)[:120]
        row[5].text = str(url)[:120]
        if summary:
            doc.add_paragraph(f"[{idx}] 洞察：{summary}")
    doc.add_heading("四、来源附录", level=1)
    doc.add_paragraph("本简报基于情报库与实时信源自动汇总，AI 研判结论需结合原文链接人工复核。")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()

def make_excel_bytes(title, items, report_text="", ledger_rows=None):
    """多工作表 Excel 导出：情报条目、统计摘要、可选判断台账。"""
    buf = io.BytesIO()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    item_rows = []
    level_counter = Counter()
    entity_counter = Counter()
    for idx, it in enumerate(items[:100], 1):
        t_zh = it.get("title_zh") or it.get("title", "无标题")
        t_raw = it.get("title", "")
        src = it.get("source", "未知")
        lvl = get_source_level(t_raw, src)
        level_counter[lvl["label"]] += 1
        ents = parse_entities(it.get("entities"))
        for e in ents:
            if e.get("label") in ["LOC", "ORG", "PERSON", "GPE"]:
                entity_counter[e.get("text", "")] += 1
        item_rows.append({
            "序号": idx,
            "发布时间": str(it.get("published_at") or it.get("seendate") or "")[:16],
            "区域": it.get("region_tag", ""),
            "主题": it.get("topic_tag", ""),
            "信源等级": lvl["label"],
            "来源": src,
            "媒体": lvl["media"],
            "中文标题": t_zh,
            "原文标题": t_raw,
            "AI摘要": it.get("summary", ""),
            "实体": ", ".join([f"{e.get('text')}({e.get('label')})" for e in ents[:8]]),
            "原文链接": it.get("url", ""),
        })

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        if item_rows:
            df_items = pd.DataFrame(item_rows)
        else:
            df_items = pd.DataFrame(columns=["序号", "发布时间", "区域", "主题", "信源等级", "来源", "媒体", "中文标题", "原文标题", "AI摘要", "实体", "原文链接"])
        df_items.to_excel(writer, sheet_name="情报条目", index=False)

        stats_rows = [
            {"类型": "报告标题", "名称": title, "数量": ""},
            {"类型": "生成时间", "名称": now_str, "数量": ""},
            {"类型": "情报条数", "名称": "总条数", "数量": len(items)},
        ]
        for k, v in level_counter.most_common():
            stats_rows.append({"类型": "信源等级分布", "名称": k, "数量": v})
        for k, v in entity_counter.most_common(15):
            stats_rows.append({"类型": "高频实体Top15", "名称": k, "数量": v})
        pd.DataFrame(stats_rows).to_excel(writer, sheet_name="统计摘要", index=False)

        summary_rows = []
        for line in str(report_text or "（未生成长篇内参）").split("\n"):
            if line.strip():
                summary_rows.append({"核心研判摘要": line.strip()})
        pd.DataFrame(summary_rows).to_excel(writer, sheet_name="核心研判摘要", index=False)

        if ledger_rows:
            lrows = []
            for r in ledger_rows[:100]:
                lrows.append({
                    "标题": r.get("title", ""),
                    "状态": r.get("status", ""),
                    "置信度": r.get("confidence", ""),
                    "紧迫度": r.get("urgency", ""),
                    "时间窗口": r.get("time_window", ""),
                    "来源": r.get("source", ""),
                    "创建时间": str(r.get("created_at", ""))[:16].replace("T", " "),
                    "原文链接": r.get("url", ""),
                    "研判摘要": str(r.get("assessment", ""))[:500],
                })
            pd.DataFrame(lrows).to_excel(writer, sheet_name="判断台账", index=False)

        # 简单列宽调整
        for sheet_name, ws in writer.sheets.items():
            for col in ws.columns:
                max_len = 0
                col_letter = col[0].column_letter
                for cell in col:
                    val = str(cell.value or "")
                    max_len = max(max_len, min(60, len(val)))
                ws.column_dimensions[col_letter].width = max(12, max_len + 2)

    return buf.getvalue()
