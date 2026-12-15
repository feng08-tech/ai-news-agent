import os
import re
import io
import json
import math
import time
import hashlib
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
import requests
import pandas as pd
import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
import trafilatura
from openai import OpenAI
from fastembed import TextEmbedding
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from docx import Document

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

# ================= 清爽浅色风格 CSS =================
st.markdown("""
<style>
    .hero-title { font-size: 2.1rem; font-weight: 800; color: #1E3A8A; }
    .hero-sub { color: #64748b; margin-top: 4px; margin-bottom: 10px; font-size: 0.95rem; }
    .badge {
        display: inline-block; padding: 2px 8px; border-radius: 999px;
        font-size: 0.76rem; font-weight: 600; margin-right: 5px; margin-top: 4px;
        border: 1px solid transparent;
    }
    .badge-high { background: #fee2e2; color: #991b1b; border-color: #fca5a5; }
    .badge-mid { background: #fef3c7; color: #92400e; border-color: #fcd34d; }
    .badge-low { background: #e2e8f0; color: #475569; border-color: #cbd5e1; }
    .badge-src-lv4 { background: #d1fae5; color: #065f46; border-color: #6ee7b7; }
    .badge-src-lv3 { background: #dbeafe; color: #1e40af; border-color: #93c5fd; }
    .badge-src-lv2 { background: #ede9fe; color: #5b21b6; border-color: #c4b5fd; }
    .badge-src-lv1 { background: #f1f5f9; color: #475569; border-color: #cbd5e1; }
    .tag-entity {
        background: #e2e8f0; color: #475569; padding: 2px 8px; border-radius: 12px;
        font-size: 0.8em; margin-right: 5px; display: inline-block; margin-top: 5px;
    }
</style>
""", unsafe_allow_html=True)

# ================= 1. 登录 =================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "login_fails" not in st.session_state:
    st.session_state.login_fails = 0
if "lock_until" not in st.session_state:
    st.session_state.lock_until = 0

if not st.session_state.logged_in:
    st.title("🔐 全球政军情报指挥中心 - 访问受限")
    if time.time() < st.session_state.lock_until:
        st.error(f"❌ 登录失败次数过多，请 {int(st.session_state.lock_until - time.time())} 秒后再试。")
    else:
        pwd = st.text_input("请输入访问密码：", type="password")
        if st.button("登录系统", type="primary"):
            try:
                real_pwd = st.secrets.get("APP_PASSWORD", "123456")
            except Exception:
                real_pwd = "123456"
            if pwd == real_pwd:
                st.session_state.logged_in = True
                st.session_state.login_fails = 0
                st.rerun()
            else:
                st.session_state.login_fails += 1
                if st.session_state.login_fails >= 5:
                    st.session_state.lock_until = time.time() + 60
                    st.error("❌ 错误次数过多，已锁定 60 秒。")
                else:
                    st.error("❌ 密码错误。")
    st.stop()

# ================= 2. 配置 =================
try:
    raw_url = str(st.secrets.get("SUPABASE_URL", "")).strip()
    supabase_key = str(st.secrets.get("SUPABASE_KEY", "")).strip()
    wecom_webhook = str(st.secrets.get("WECOM_WEBHOOK", "")).strip()
    deepseek_api_key = str(st.secrets.get("DEEPSEEK_API_KEY", "")).strip()
except Exception:
    raw_url = supabase_key = wecom_webhook = deepseek_api_key = ""

if deepseek_api_key:
    os.environ["DEEPSEEK_API_KEY"] = deepseek_api_key

clean_url = raw_url.rstrip("/")
domain = clean_url.replace("https://", "").replace("http://", "").split("/")[0] if clean_url else ""
base_url = f"https://{domain}/rest/v1" if domain else ""

HEADERS = {
    "apikey": supabase_key,
    "Authorization": f"Bearer {supabase_key}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}

session = requests.Session()
retries = Retry(total=2, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
session.mount("https://", HTTPAdapter(max_retries=retries))

MAX_DAILY_LLM = 150
if "llm_calls" not in st.session_state:
    st.session_state.llm_calls = 0

def consume_llm():
    if st.session_state.llm_calls >= MAX_DAILY_LLM:
        st.error(f"⚠️ 今日 AI 调用达到上限 {MAX_DAILY_LLM} 次。")
        return False
    st.session_state.llm_calls += 1
    return True

def stable_key(text):
    return hashlib.md5(str(text).encode("utf-8")).hexdigest()[:12]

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

def is_noise_title(title):
    lower = str(title).lower()
    noise = [
        "football", "nfl", "nba", "mlb", "nhl", "army navy game", "army-navy",
        "army navy", "army beats navy", "navy beats army", "ncaa", "espn",
        "cbs sports", "olympic", "soccer", "basketball", "baseball", "hockey",
        "tennis", "golf", "橄榄球", "足球", "篮球", "网球", "高尔夫", "棒球",
        "冰球", "排球", "乒乓", "羽毛", "奥运", "金牌", "夺冠", "季后赛",
        "总决赛", "娱乐", "明星", "综艺"
    ]
    return any(w in lower for w in noise)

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
    return SOURCE_ZH_MAP.get(str(name).strip(), str(name).strip())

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

# ================= 3. 数据加载 =================
@st.cache_resource(show_spinner=False)
def get_embedding_model():
    try:
        return TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    except Exception:
        return None

def fetch_all_news(limit=200):
    if not base_url or not supabase_key:
        return []
    try:
        r = session.get(f"{base_url}/news?select=*&order=published_at.desc&limit={limit}", headers=HEADERS, timeout=12)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def fetch_history():
    if not base_url or not supabase_key:
        return []
    try:
        r = session.get(f"{base_url}/history?select=*&order=time.desc", headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def fetch_ledger():
    if not base_url or not supabase_key:
        return []
    try:
        r = session.get(f"{base_url}/assessment_ledger?select=*&order=created_at.desc&limit=100", headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

all_data = fetch_all_news(200)
history_data = fetch_history()
ledger_data = fetch_ledger()
internals = [i for i in history_data if not str(i.get("topic", "")).startswith("[快讯]")]

@st.cache_data(ttl=600, show_spinner=False)
def get_gh_status():
    try:
        r = session.get("https://api.github.com/repos/feng08-tech/ai-news-agent/actions/runs?per_page=1", timeout=8)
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

# ================= 4. AI / 正文缓存 / 抓取函数 =================
def get_ai_client():
    ds_key = os.environ.get("DEEPSEEK_API_KEY")
    if ds_key:
        return OpenAI(api_key=ds_key, base_url="https://api.deepseek.com")
    return OpenAI(api_key="ollama", base_url="http://127.0.0.1:11434/v1")

def get_model_name():
    return "deepseek-chat" if os.environ.get("DEEPSEEK_API_KEY") else "qwen2.5"

def fetch_fulltext_raw(url: str):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"
    }
    real_url = url
    try:
        if "news.google.com" in url:
            r = session.get(url, headers=headers, timeout=10)
            m = re.search(r'data-n-au="([^"]+)"', r.text)
            if m:
                real_url = m.group(1)
    except Exception:
        pass

    try:
        r = session.get(real_url, headers=headers, timeout=12)
        if r.status_code == 200:
            text = trafilatura.extract(r.text)
            if text and len(text) > 150:
                return text[:6000], "ok"
    except Exception:
        pass

    try:
        jina = f"https://r.jina.ai/{real_url}"
        r2 = session.get(jina, timeout=18)
        if r2.status_code == 200 and len(r2.text) > 150:
            return r2.text[:6000], "ok"
    except Exception:
        pass

    return "", "paywall"

def fetch_article_content_with_cache(url: str, title: str = ""):
    if not url:
        return "", "no_url"
    if not base_url:
        return "", "no_supabase"

    try:
        r = session.get(
            f"{base_url}/article_cache?url=eq.{urllib.parse.quote(url)}",
            headers=HEADERS, timeout=8
        )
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
        "url": url,
        "title": str(title)[:300],
        "content": content,
        "status": status,
        "fetched_at": datetime.now().isoformat(),
        "error": ""
    }
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=merge-duplicates"
        session.post(f"{base_url}/article_cache", headers=h, json=payload, timeout=10)
    except Exception:
        pass
    return content, status

def fetch_google_rss(query, is_cn=True, max_records=10, source_name=None):
    try:
        if is_cn:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
        else:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        r = session.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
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
    keyword = "中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会)"
    return fetch_google_rss(keyword, is_cn=True, max_records=12, source_name="国内综合资讯")

def fetch_japan_comprehensive():
    q_cn = '日本 (首相 OR 自民党 OR 内阁 OR 防卫省 OR 自卫队 OR 军事 OR 外交 OR 经济 OR 央行 OR 安保 OR 中日 OR 日美 OR 政策 OR 科技 OR 社会) when:3d'
    q_en = '(Japan OR Tokyo OR "Japanese government" OR "Self-Defense Forces" OR "Bank of Japan") (policy OR defense OR military OR economy OR diplomacy OR China OR US OR trade OR society) when:3d'
    res_cn = fetch_google_rss(q_cn, is_cn=True, max_records=16, source_name="日本动态-中文")
    res_en = fetch_google_rss(q_en, is_cn=False, max_records=12, source_name="日本动态-英文")
    merged = []
    seen = set()
    for a in res_cn + res_en:
        key = str(a.get("url") or a.get("title")).strip()
        if key and key not in seen:
            seen.add(key)
            merged.append(a)
    merged.sort(key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
    return merged

def is_domestic_only_item(it):
    if it.get("region_tag") == "中国":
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

def build_daily_news_pool(scope="🌍 全球+国内综合"):
    pool = list(all_data or [])
    if scope in ["🌍 全球+国内综合", "🌍 全球军政与地缘战略"]:
        extra = fetch_google_rss(
            '(geopolitics OR military OR defense OR NATO OR Russia OR Ukraine OR "Middle East" OR Japan) when:2d',
            is_cn=False, max_records=10, source_name="Google News Global"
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
        return global_items[:35] if global_items else pool[:35]
    elif scope == "🇨🇳 国内政经与战略动态":
        return domestic_items[:35] if domestic_items else pool[:35]
    else:
        return (global_items[:24] + domestic_items[:14])[:38] or pool[:35]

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
    for idx, item in enumerate(news_list[:38], 1):
        title = item.get("title", "无标题")
        summary = item.get("summary", "")
        source = item.get("source", "未知来源")
        pub = str(item.get("published_at") or item.get("seendate") or "")[:16]
        lvl = get_source_level(title, source)["label"]
        region_tag = "国内" if is_domestic_only_item(item) else "全球/国际"
        lines.append(f"{idx}. [{pub}] [{region_tag}] 来源:{source}（{lvl}）| 标题:{title} | 摘要:{summary or '无'}")
    context = "\n".join(lines)
    today_str = datetime.now().strftime("%Y年%m月%d日")

    prompt = f"""你是一名顶级开源情报首席分析师。请严格基于以下 {len(lines)} 条情报数据，撰写{report_title}（{today_str}）。

【范围要求】{focus_req}

【情报数据】
{context}

【输出要求】
引用具体事实与来源，判断必须明确并标注置信度（高/中/低），按以下五部分输出：
1. 核心研判与明确判断
2. 重点情报详细梳理（按全球地缘/军事国防/科技供应链/全球经济/国内政经板块）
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

def save_deep_report_to_history(report_text, scope="🌍 全球+国内综合"):
    if not base_url or not supabase_key:
        return "error: 未配置 Supabase"
    payload = {
        "topic": f"[每日内参][{scope}] 全球军政与国内政经深度内参 {datetime.now().strftime('%Y-%m-%d')}",
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary": report_text
    }
    try:
        r = session.post(f"{base_url}/history", headers=HEADERS, json=payload, timeout=15)
        return "success" if r.status_code in [200, 201] else f"error: {r.text}"
    except Exception as e:
        return f"error: {e}"

def send_to_wecom(title_zh, title_en, url):
    if not wecom_webhook:
        return "未配置企业微信 Webhook"
    try:
        content = f"### 🚨 情报推送\n> **标题：** {title_zh}\n> **原文：** {str(title_en)[:150]}\n\n[点击阅读原文]({url})"
        payload = {"msgtype": "markdown", "markdown": {"content": content[:1800]}}
        r = session.post(wecom_webhook, json=payload, timeout=10)
        if r.status_code == 200 and r.json().get("errcode") == 0:
            return "success"
        return "fail"
    except Exception:
        return "fail"

@st.cache_data(ttl=3600, show_spinner=False)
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
        lines = [
            re.sub(r"^\d+[\.、\)\s]+", "", x).strip().strip('"“”')
            for x in raw.split("\n") if x.strip()
        ]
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

@st.cache_data(ttl=3600, show_spinner=False)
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

@st.cache_data(ttl=3600, show_spinner=False)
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
    if not base_url:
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
        r = session.post(f"{base_url}/assessment_ledger", headers=HEADERS, json=payload, timeout=12)
        return r.status_code in [200, 201]
    except Exception:
        return False

def update_ledger_status(ledger_id, new_status):
    try:
        r = session.patch(
            f"{base_url}/assessment_ledger?id=eq.{ledger_id}",
            headers=HEADERS,
            json={"status": new_status, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")},
            timeout=10
        )
        return r.status_code in [200, 204]
    except Exception:
        return False

def hybrid_search(query):
    if not base_url:
        return [], "未配置 Supabase"
    kw = clean_query_for_supabase(query)
    kw_results, sem_results = [], []
    model = get_embedding_model()

    if kw:
        try:
            r = session.get(
                f"{base_url}/news?select=*&or=(title.ilike.*{kw}*,content.ilike.*{kw}*,summary.ilike.*{kw}*)&limit=30",
                headers=HEADERS, timeout=12
            )
            if r.status_code == 200:
                kw_results = r.json()
        except Exception:
            kw_results = []

    if model:
        try:
            embedding = list(model.embed([query]))[0].tolist()
            r = session.post(
                f"{base_url}/rpc/match_news", headers=HEADERS,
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

    results = list(merged.values())
    fallback = ""
    if not results:
        try:
            r3 = session.get(f"{base_url}/news?select=*&order=published_at.desc&limit=10", headers=HEADERS, timeout=10)
            if r3.status_code == 200:
                results = r3.json()
                for it in results:
                    it["hit_type"] = "最新兜底"
                    it["score"] = 0.1
                fallback = "未精确命中，以下展示库中最新 10 条原文供参考。"
        except Exception:
            pass
    return results, fallback

# ================= 5. 过滤、聚类、地图、图谱 =================
def item_time(item):
    return parse_time(item.get("published_at") or item.get("seendate") or item.get("time"))

def apply_filters(items, filter_days, selected_sources, min_level_rank, sort_by="最新优先"):
    out = []
    now = datetime.now().astimezone()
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
        toks = tokenize_title(it.get("title", ""))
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
        texts = [str(e.get("text", "")) for e in parse_entities(it.get("entities"))] + [str(it.get("title", ""))]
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
        customdata=[freq[n] for n in node_names],
        textfont=dict(color="#334155")
    ))
    fig.update_layout(
        showlegend=False, height=360, margin=dict(l=10, r=10, t=30, b=10),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#334155"), xaxis=dict(visible=False), yaxis=dict(visible=False),
        title=dict(text="🕸️ 高频实体共现关系图谱", font=dict(color="#1e293b", size=16))
    )
    return fig

# ================= 6. 简报导出 =================
def make_brief_markdown(title, items, report_text=""):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# {title}", "",
        "- **密级**：内部研判 / 仅限决策层",
        f"- **生成时间**：{now}",
        f"- **情报条目数**：{len(items)}", "",
        "## 一、核心研判摘要", report_text if report_text else "（未生成长篇内参，以下为情报条目证据链。）", "",
        "## 二、情报条目与证据链", ""
    ]
    for idx, it in enumerate(items[:30], 1):
        t = it.get("title", "无标题")
        src = it.get("source", "未知")
        lvl = get_source_level(t, src)
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        url = it.get("url", "")
        summary = it.get("summary", "")
        lines.append(f"{idx}. **[{lvl['label']}] {t}**")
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

    doc.add_heading("二、情报条目与证据链", level=1)
    for idx, it in enumerate(items[:30], 1):
        t = it.get("title", "无标题")
        src = it.get("source", "未知")
        lvl = get_source_level(t, src)
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        url = it.get("url", "")
        summary = it.get("summary", "")
        doc.add_heading(f"{idx}. [{lvl['label']}] {t}", level=2)
        doc.add_paragraph(f"来源：{src}（{lvl['media']}） | 时间：{pub}")
        if url:
            doc.add_paragraph(f"原文链接：{url}")
        if summary:
            doc.add_paragraph(f"洞察：{summary}")

    doc.add_heading("三、来源附录", level=1)
    doc.add_paragraph("本简报基于情报库与实时信源自动汇总，AI 研判结论需结合原文链接人工复核。")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()

# ================= 7. 侧边栏 =================
sources_list = sorted({str(x.get("source", "")) for x in all_data if x.get("source")})[:30] if all_data else []

with st.sidebar:
    st.header("📊 系统健康监控")
    latest_pub = str(all_data[0].get("published_at", ""))[:16] if all_data else ""
    gh_status = get_gh_status()
    st.caption(f"库内情报：{len(all_data)} 条 | 最近入库：{latest_pub or '未知'}")
    if gh_status:
        st.caption(f"GitHub Actions：{gh_status.get('conclusion', '未知')} | {gh_status.get('updated_at', '')}")
        if gh_status.get("url"):
            st.link_button("查看 Actions 运行日志", gh_status["url"], use_container_width=True)
    else:
        st.caption("GitHub Actions：状态获取失败/限流")
    st.caption(f"今日 AI 调用估算：{st.session_state.llm_calls} / {MAX_DAILY_LLM}")

    st.divider()
    st.header("🎛️ 全局高级筛选")
    filter_days = st.select_slider("时间范围", options=[0, 1, 3, 7, 14, 30, 90], value=0, format_func=lambda x: "全部" if x == 0 else f"近 {x} 天")
    selected_sources = st.multiselect("信源筛选（空=全部）", options=sources_list, default=[])
    min_level_label = st.selectbox("最低信源等级", ["全部", "主流媒体及以上", "通讯社/官方", "仅官方"])
    min_level_rank = {"全部": 0, "主流媒体及以上": 2, "通讯社/官方": 3, "仅官方": 4}[min_level_label]
    sort_by = st.selectbox("排序方式", ["最新优先", "热度优先", "相关性优先"])
    page_size = st.selectbox("每页条数", [5, 8, 10, 20], index=1)

    st.divider()
    st.header("📱 微信预警系统")
    if st.button("🔔 测试推送到企业微信", use_container_width=True):
        if not wecom_webhook:
            st.error("未配置 WECOM_WEBHOOK")
        else:
            try:
                r = session.post(
                    wecom_webhook,
                    json={"msgtype": "markdown", "markdown": {"content": "### 🔔 情报系统测试\n> 企业微信推送通道已成功打通！"}},
                    timeout=10
                )
                if r.status_code == 200 and r.json().get("errcode") == 0:
                    st.success("测试消息已发送！")
                else:
                    st.error(f"发送失败: {r.text}")
            except Exception as e:
                st.error(f"网络错误: {e}")

    st.divider()
    st.header("🗂️ 历史内参归档")
    if not internals:
        st.info("暂无历史内参归档。")
    else:
        for idx_h, item in enumerate(internals[:10]):
            topic_str = str(item.get("topic", "无标题"))
            short_title = topic_str[:22] + "..." if len(topic_str) > 22 else topic_str
            key_id = item.get("id", stable_key(f"{topic_str}_{idx_h}"))
            with st.expander(f"🕒 {item.get('time', '未知')} | {short_title}"):
                st.markdown(f"**标题：** {topic_str}")
                st.markdown(str(item.get("summary") or "无内容"))
                if st.button("🗑️ 删除此归档", key=f"del_{idx_h}_{key_id}"):
                    try:
                        session.delete(f"{base_url}/history?id=eq.{item.get('id')}", headers=HEADERS)
                        st.rerun()
                    except Exception as e:
                        st.error(f"删除失败: {e}")

    with st.expander("🔐 安全与密钥提醒"):
        st.warning("如密钥曾暴露，请立即轮换 Supabase Key、DeepSeek API Key 和 Webhook。")

    if st.button("🚪 退出登录", use_container_width=True):
        st.session_state.logged_in = False
        st.rerun()

# ================= 8. 通用渲染 =================
def render_confidence_badges(text):
    meta = parse_assessment_meta(text)
    badges = []
    if meta["confidence"]:
        lvl = meta["confidence"]
        cls = "badge-high" if lvl == "高" else ("badge-mid" if lvl == "中" else "badge-low")
        badges.append(f'<span class="badge {cls}">置信度：{lvl}</span>')
    if meta["urgency"]:
        badges.append(f'<span class="badge badge-mid">紧迫度：{meta["urgency"]}</span>')
    if meta["time_window"]:
        badges.append(f'<span class="badge badge-low">窗口：{meta["time_window"]}</span>')
    if badges:
        st.markdown("".join(badges), unsafe_allow_html=True)

def render_news_item(item, prefix="item", show_similarity=False, allow_push=True, zh_title=None):
    raw_title = str(item.get("title", "无标题")).replace("\n", " ").strip()
    if zh_title is None:
        zh_title = translate_titles((raw_title,))[0] if raw_title else raw_title
    content = item.get("content", "")
    summary = item.get("summary", "")
    source = item.get("source", "未知")
    url = item.get("url", "")
    pub = str(item.get("published_at") or item.get("seendate") or "")[:16]
    ents = parse_entities(item.get("entities"))
    src_info = get_source_level(raw_title, source)
    k = stable_key(f"{prefix}|{raw_title}|{url}")

    with st.container(border=True):
        st.subheader(f"📰 {zh_title or raw_title}")
        if zh_title and zh_title != raw_title:
            st.caption(f"原文标题：{raw_title}")

        badges_html = f'<span class="badge {src_info["css"]}">{src_info["label"]} · {src_info["media"]}</span>'
        badges_html += f'<span class="badge badge-low">来源：{source}</span>'
        if item.get("topic_tag"):
            badges_html += f'<span class="badge badge-low">主题：{item.get("topic_tag")}</span>'
        if item.get("region_tag"):
            badges_html += f'<span class="badge badge-low">区域：{item.get("region_tag")}</span>'
        if item.get("hit_type"):
            badges_html += f'<span class="badge badge-mid">{item.get("hit_type")}</span>'
        if show_similarity and item.get("similarity") is not None:
            badges_html += f'<span class="badge badge-high">匹配度 {float(item.get("similarity", 0) or 0)*100:.1f}%</span>'
        st.markdown(badges_html, unsafe_allow_html=True)
        st.caption(f"🕒 发布时间：{pub or '未知'}")

        if content and content != raw_title:
            st.markdown(f"**原文内容：** {str(content)[:400]}...")
        elif zh_title and zh_title != raw_title:
            st.markdown(f"**中文标题：** {zh_title}")
        else:
            st.markdown(f"**原文摘要：** {raw_title}")

        if summary:
            st.info(f"🤖 **库内洞察：** {summary}")

        if ents:
            tags_html = "".join([f'<span class="tag-entity">{e.get("text")} ({e.get("label")})</span>' for e in ents[:10]])
            st.markdown(tags_html, unsafe_allow_html=True)

        c1, c2, c3, c4, c5 = st.columns(5)
        with c1:
            if url:
                st.link_button("🔗 原文", url, use_container_width=True)

        fulltext_key = f"fulltext_{k}"
        with c2:
            if st.button("📄 抓取正文", key=f"btn_full_{k}", use_container_width=True):
                with st.spinner("正在抓取/读取缓存正文..."):
                    txt, st_code = fetch_article_content_with_cache(url, raw_title)
                    st.session_state[fulltext_key] = (txt, st_code)

        assess_key = f"assess_{k}"
        with c3:
            if st.button("🧠 智能研判", key=f"btn_assess_{k}", use_container_width=True, type="primary"):
                if consume_llm():
                    with st.spinner("正在获取正文并生成结构化研判..."):
                        cached_txt, _ = fetch_article_content_with_cache(url, raw_title)
                        assess_input = cached_txt if cached_txt else (content if content else summary)
                        st.session_state[assess_key] = generate_smart_assessment(
                            raw_title, assess_input, source, url
                        )

        cross_key = f"cross_{k}"
        with c4:
            if st.button("🕵️‍♂️ 多源验证", key=f"btn_cross_{k}", use_container_width=True):
                if consume_llm():
                    with st.spinner("正在多源检索并交叉验证..."):
                        clean_topic = re.sub(r"\s+-\s+[^-]{1,40}$", "", zh_title or raw_title).strip()
                        clean_topic = re.sub(r"[^\w\s\u4e00-\u9fff]", " ", clean_topic).strip()[:60]
                        related = fetch_google_rss(clean_topic, is_cn=True, max_records=6)
                        if not related:
                            related = fetch_google_rss(clean_topic, is_cn=False, max_records=6)
                        titles_tuple = tuple([raw_title] + [x.get("title", "") for x in related[:5]])
                        st.session_state[cross_key] = analyze_multi_source(clean_topic or zh_title or raw_title, titles_tuple)

        with c5:
            if allow_push:
                if st.button("📱 微信", key=f"btn_push_{k}", use_container_width=True):
                    urgency = "突发" if re.search(r"袭击|战争|导弹|制裁|军演|突发|attack|strike|war|sanction|missile", (zh_title or "") + raw_title + summary, re.I) else "情报"
                    res_push = send_to_wecom(f"【{urgency}】{zh_title or raw_title}", raw_title, url)
                    if res_push == "success":
                        st.success("✅ 已推送！")
                    else:
                        st.error("❌ 推送失败，请检查 WECOM_WEBHOOK。")

        if fulltext_key in st.session_state:
            txt, st_code = st.session_state[fulltext_key]
            with st.container(border=True):
                if txt:
                    st.markdown(f"**📄 正文内容（{st_code}）：**")
                    st.markdown(txt[:2500] + ("..." if len(txt) > 2500 else ""))
                else:
                    st.warning(f"正文抓取失败（状态：{st_code}），可能被付费墙或反爬拦截。")

        if assess_key in st.session_state:
            with st.container(border=True):
                st.markdown(st.session_state[assess_key])
                render_confidence_badges(st.session_state[assess_key])
                ledger_btn_key = f"ledger_btn_{k}"
                if st.button("📌 存入判断台账（供后续回测）", key=ledger_btn_key, use_container_width=True):
                    ok = save_assessment_to_ledger(item, st.session_state[assess_key], status="待验证")
                    if ok:
                        st.success("✅ 已存入判断台账！可在『📒 判断台账与回测』中跟踪验证状态。")
                    else:
                        st.error("❌ 保存台账失败，请检查 assessment_ledger 表与权限。")

        if cross_key in st.session_state:
            with st.container(border=True):
                st.markdown("### 📊 多源情报交叉验证报告")
                st.markdown(st.session_state[cross_key])

def render_paged_results(items, prefix, show_similarity=False, page_key=None, export_title="专业情报简报"):
    if page_key is None:
        page_key = f"page_{prefix}"
    filtered = apply_filters(items, filter_days, selected_sources, min_level_rank, sort_by)
    if not filtered:
        st.info("当前筛选条件下暂无结果。")
        return

    total = len(filtered)
    max_page = max(1, math.ceil(total / page_size))
    page = st.session_state.get(page_key, 1)
    if page > max_page:
        page = max_page
    st.session_state[page_key] = page

    st.caption(f"筛选后共 {total} 条 | 当前第 {page}/{max_page} 页 | 每页 {page_size} 条")

    c1, c2, c3, c4 = st.columns([1, 1, 1, 1])
    with c1:
        if st.button("⬅️ 上一页", key=f"prev_{page_key}", use_container_width=True):
            st.session_state[page_key] = max(1, page - 1)
            st.rerun()
    with c4:
        if st.button("下一页 ➡️", key=f"next_{page_key}", use_container_width=True):
            st.session_state[page_key] = min(max_page, page + 1)
            st.rerun()
    with c2:
        brief_md = make_brief_markdown(export_title, filtered[:30])
        st.download_button(
            "📥 导出 Markdown 简报",
            data=brief_md,
            file_name=f"brief_{prefix}_{datetime.now().strftime('%Y%m%d_%H%M')}.md",
            mime="text/markdown",
            use_container_width=True,
            key=f"dl_md_{page_key}"
        )
    with c3:
        docx_bytes = make_docx_bytes(export_title, filtered[:30])
        st.download_button(
            "📄 导出 Word 简报",
            data=docx_bytes,
            file_name=f"brief_{prefix}_{datetime.now().strftime('%Y%m%d_%H%M')}.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            use_container_width=True,
            key=f"dl_docx_{page_key}"
        )

    start = (page - 1) * page_size
    page_items = filtered[start:start + page_size]

    raw_titles = tuple([str(it.get("title", "")).replace("\n", " ").strip() for it in page_items])
    zh_titles = translate_titles(raw_titles) if raw_titles else []
    zh_map = {raw_titles[i]: zh_titles[i] for i in range(min(len(raw_titles), len(zh_titles)))}

    for idx, it in enumerate(page_items):
        raw_t = str(it.get("title", "")).replace("\n", " ").strip()
        unique_prefix = f"{prefix}_{start + idx}"
        render_news_item(
            it,
            prefix=unique_prefix,
            show_similarity=show_similarity,
            zh_title=zh_map.get(raw_t)
        )

# ================= 9. 导航 =================
st.markdown("""
<div>
  <div class="hero-title">🌍 全球政军情报指挥中心</div>
  <div class="hero-sub">原文证据链 · 正文缓存 · 信源分级 · 多源交叉验证 · 智能研判 · 判断台账回测 · Word 简报导出</div>
</div>
""", unsafe_allow_html=True)

NAV_OPTIONS = [
    "📊 情报大屏",
    "🧩 事件聚合与验证",
    "🎯 重点追踪",
    "🌐 实时检索",
    "🛰️ AI 语义检索",
    "💬 AI 情报参谋",
    "📒 判断台账与回测",
    "🏷️ 实体档案"
]

try:
    if "main_nav" not in st.session_state and "nav" in st.query_params:
        nav_val = st.query_params.get("nav", "")
        if nav_val in NAV_OPTIONS:
            st.session_state["main_nav"] = nav_val
    if "sem_query" not in st.session_state and "q" in st.query_params:
        st.session_state["sem_query"] = st.query_params.get("q", "")
except Exception:
    pass

def sync_nav_query():
    try:
        val = st.session_state.get("main_nav")
        if val and st.query_params.get("nav") != val:
            st.query_params["nav"] = val
    except Exception:
        pass

nav = st.radio("导航", NAV_OPTIONS, horizontal=True, key="main_nav", label_visibility="collapsed", on_change=sync_nav_query)

# ================= 10. 各页面 =================
if nav == "📊 情报大屏":
    st.subheader("📈 情报态势感知大屏")
    filtered_all = apply_filters(all_data, filter_days, selected_sources, min_level_rank, sort_by)

    if not filtered_all:
        st.info("暂无符合筛选条件的数据。")
    else:
        df_all = pd.DataFrame(filtered_all)
        col1, col2, col3, col4, col5 = st.columns(5)
        col1.metric("筛选后情报数", len(filtered_all))
        col2.metric("总库情报数", len(all_data))
        col3.metric("涉及信源", df_all["source"].nunique() if "source" in df_all else 0)

        all_entities = []
        for it in filtered_all:
            for e in parse_entities(it.get("entities")):
                if e.get("label") in ["LOC", "ORG", "PERSON", "GPE"]:
                    all_entities.append(e.get("text", ""))
        top_entity = pd.Series(all_entities).value_counts().index[0] if all_entities else "无"
        top_entity_zh = translate_titles((top_entity,))[0] if top_entity != "无" else "无"
        col4.metric("当前热点实体", top_entity_zh)

        today = datetime.now().strftime("%Y-%m-%d")
        col5.metric("今日新增", sum(1 for it in filtered_all if today in str(it.get("published_at", ""))))

        st.divider()
        c_left, c_right = st.columns(2)

        with c_left:
            st.markdown("**📊 情报趋势变化**")
            dates = [item_time(it).date() for it in filtered_all if item_time(it)]
            if dates:
                tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                fig_line = px.area(tdf, x="date", y="数量", color_discrete_sequence=["#3b82f6"])
                fig_line.update_traces(hovertemplate="日期: %{x}<br>情报数: %{y}<extra></extra>")
                fig_line.update_layout(
                    height=250, margin=dict(l=0, r=0, t=10, b=0),
                    xaxis_title="日期", yaxis_title="情报数量",
                    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                    font=dict(color="#334155")
                )
                st.plotly_chart(fig_line, use_container_width=True)
            else:
                st.info("暂无有效时间数据。")

        with c_right:
            st.markdown("**📡 信源分布占比**")
            sc = pd.Series([str(it.get("source", "未知")) for it in filtered_all]).value_counts().head(6).reset_index()
            sc.columns = ["信源", "数量"]
            fig_pie = px.pie(sc, names="信源", values="数量", hole=0.42)
            fig_pie.update_traces(hovertemplate="信源: %{label}<br>数量: %{value}<extra></extra>")
            fig_pie.update_layout(
                height=250, margin=dict(l=0, r=0, t=10, b=0),
                legend_title="信源", paper_bgcolor="rgba(0,0,0,0)",
                font=dict(color="#334155")
            )
            st.plotly_chart(fig_pie, use_container_width=True)

        st.divider()
        st.markdown("**🔥 高频热词（机构/地点/人物）**")
        if all_entities:
            ec = pd.Series(all_entities).value_counts().head(10).reset_index()
            ec.columns = ["实体", "出现次数"]
            ec["实体"] = translate_titles(tuple(ec["实体"].tolist()))
            fig_bar = px.bar(ec, x="实体", y="出现次数", color="出现次数", color_continuous_scale="Blues")
            fig_bar.update_traces(hovertemplate="<b>%{x}</b><br>出现次数: %{y}<extra></extra>")
            fig_bar.update_layout(
                height=300, margin=dict(l=0, r=0, t=10, b=0),
                xaxis_title="实体热词", yaxis_title="提及次数",
                paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                font=dict(color="#334155"),
                coloraxis_colorbar=dict(title="次数")
            )
            st.plotly_chart(fig_bar, use_container_width=True)
        else:
            st.info("暂未提取到实体数据。")

        st.divider()
        col_map, col_graph = st.columns(2)
        with col_map:
            map_df = build_map_df(filtered_all)
            if not map_df.empty:
                fig_map = px.scatter_geo(
                    map_df, lat="lat", lon="lon", size="count", text="name",
                    hover_name="name", color="count", color_continuous_scale="Blues",
                    projection="natural earth"
                )
                fig_map.update_layout(
                    height=360, margin=dict(l=0, r=0, t=30, b=0),
                    title=dict(text="🌍 热点实体地理态势", font=dict(color="#1e293b", size=16)),
                    geo=dict(
                        bgcolor="rgba(0,0,0,0)", showland=True, landcolor="#e2e8f0",
                        showocean=True, oceancolor="#f8fafc", showcountries=True,
                        countrycolor="#cbd5e1", showcoastlines=True, coastlinecolor="#94a3b8",
                        showframe=False
                    ),
                    paper_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"),
                    coloraxis_colorbar=dict(title="次数")
                )
                st.plotly_chart(fig_map, use_container_width=True)
            else:
                st.info("暂无可定位的地理实体。")

        with col_graph:
            graph_fig = build_entity_graph(filtered_all)
            if graph_fig:
                st.plotly_chart(graph_fig, use_container_width=True)
            else:
                st.info("暂无足够的实体共现关系。")

    st.divider()
    st.subheader("📄 最新情报内参")
    tab_in, tab_fl = st.tabs(["📄 每日深度内参", "⚡ 国内快讯"])

    with tab_in:
        scope = st.radio(
            "内参覆盖范围",
            ["🌍 全球+国内综合", "🌍 全球军政与地缘战略", "🇨🇳 国内政经与战略动态"],
            horizontal=True,
            key="brief_scope"
        )
        c_btn1, c_btn2, c_btn3, c_btn4 = st.columns(4)
        with c_btn1:
            if st.button("🧠 生成/更新今日深度内参", type="primary", use_container_width=True):
                if consume_llm():
                    with st.spinner("AI 正在撰写深度内参..."):
                        pool = build_daily_news_pool(scope)
                        st.session_state["deep_report"] = generate_deep_daily_report(pool, scope)
                        st.session_state["deep_report_scope"] = scope
        with c_btn2:
            if st.session_state.get("deep_report"):
                if st.button("📥 保存到侧边栏历史库", use_container_width=True):
                    with st.spinner("保存中..."):
                        save_scope = st.session_state.get("deep_report_scope", scope)
                        save_res = save_deep_report_to_history(st.session_state["deep_report"], save_scope)
                        if save_res == "success":
                            st.success("✅ 已保存到侧边栏历史归档！")
                            time.sleep(1)
                            st.rerun()
                        else:
                            st.error(f"❌ 保存失败: {save_res}")
        with c_btn3:
            current_report = st.session_state.get("deep_report") or (internals[0].get("summary") if internals else "")
            if current_report:
                brief_md = make_brief_markdown("全球军政与国内政经深度内参", filtered_all, current_report)
                st.download_button(
                    "📥 导出内参 Markdown", data=brief_md,
                    file_name=f"daily_brief_{datetime.now().strftime('%Y%m%d')}.md",
                    mime="text/markdown", use_container_width=True, key="dl_daily_brief_md"
                )
        with c_btn4:
            current_report = st.session_state.get("deep_report") or (internals[0].get("summary") if internals else "")
            if current_report:
                docx_bytes = make_docx_bytes("全球军政与国内政经深度内参", filtered_all, current_report)
                st.download_button(
                    "📄 导出内参 Word", data=docx_bytes,
                    file_name=f"daily_brief_{datetime.now().strftime('%Y%m%d')}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    use_container_width=True, key="dl_daily_brief_docx"
                )

        if st.session_state.get("deep_report"):
            with st.container(border=True):
                st.caption(f"当前生成范围：{st.session_state.get('deep_report_scope', scope)}")
                st.markdown(st.session_state["deep_report"])
                render_confidence_badges(st.session_state["deep_report"])
        elif internals:
            with st.container(border=True):
                st.caption(f"最新历史内参：{internals[0].get('time', '')} | {internals[0].get('topic', '')}")
                st.markdown(str(internals[0].get("summary")))
        else:
            st.warning("暂无深度内参，请点击上方按钮生成。")

    with tab_fl:
        col_dom1, col_dom2 = st.columns(2)
        with col_dom1:
            if st.button("🔄 立即抓取最新国内快讯", type="primary", use_container_width=True):
                with st.spinner("正在抓取国内最新资讯..."):
                    st.session_state["domestic_live_data"] = fetch_domestic_news_now()
                    st.session_state["dom_page"] = 1
        with col_dom2:
            if st.session_state.get("domestic_live_data"):
                if st.button("🗑️ 清除临时抓取", use_container_width=True):
                    st.session_state.pop("domestic_live_data", None)
                    st.rerun()

        if st.session_state.get("domestic_live_data"):
            render_paged_results(
                st.session_state["domestic_live_data"], prefix="domestic",
                show_similarity=False, page_key="dom_page", export_title="国内快讯简报"
            )
        else:
            domestic_news = [it for it in filtered_all if re.search(r"[\u4e00-\u9fff]", str(it.get("title", "")))]
            if domestic_news:
                render_paged_results(
                    domestic_news, prefix="domestic_db", show_similarity=False,
                    page_key="dom_db_page", export_title="国内快讯简报"
                )
            else:
                st.info("数据库暂无国内快讯，请点击上方按钮抓取。")

elif nav == "🧩 事件聚合与验证":
    st.subheader("🧩 事件自动聚合与多源验证")
    filtered_agg = apply_filters(all_data, filter_days, selected_sources, min_level_rank, sort_by)
    if not filtered_agg:
        st.info("当前筛选条件下暂无可用于聚合的情报数据。")
    else:
        clusters = cluster_news(filtered_agg, max_clusters=10)
        multi_src_cnt = sum(
            1 for cl in clusters
            if len({extract_media(x.get("title", ""), x.get("source", "")) for x in cl["items"]}) >= 2
        )
        c1, c2, c3 = st.columns(3)
        c1.metric("参与聚合情报数", len(filtered_agg))
        c2.metric("聚合事件簇数", len(clusters))
        c3.metric("多源交叉事件数", multi_src_cnt)
        st.divider()

        for ci, cl in enumerate(clusters):
            cluster_titles = [x.get("title", "") for x in cl["items"] if x.get("title")]
            if not cluster_titles:
                continue
            translated_cluster_titles = translate_titles(tuple(cluster_titles[:8]))
            main_zh = translated_cluster_titles[0] if translated_cluster_titles else cluster_titles[0]

            cluster_sources_en = sorted({extract_media(x.get("title", ""), x.get("source", "")) for x in cl["items"]})
            cluster_sources_zh = [zh_source_name(s) for s in cluster_sources_en]
            timeline_items = sorted(
                cl["items"],
                key=lambda x: item_time(x).timestamp() if item_time(x) else 0
            )
            times = [str(x.get("published_at", ""))[:16] for x in timeline_items if x.get("published_at")]

            ck = stable_key(f"cluster_page_{ci}_{str(cluster_titles[:2])}")
            with st.container(border=True):
                st.markdown(f"#### 🧩 事件聚合 #{ci+1}：{main_zh}")
                if main_zh != cluster_titles[0]:
                    st.caption(f"原文标题：{cluster_titles[0]}")

                st.caption(
                    f"相关信源数：{len(cluster_sources_zh)} | 首现：{min(times) if times else '未知'} | 最新：{max(times) if times else '未知'}"
                )
                st.markdown("**涉及信源：** " + "、".join(cluster_sources_zh[:8]))

                with st.expander("🕒 查看事件时间线（中文标题 + 英文原文）"):
                    for idx_t, t_item in enumerate(timeline_items[:10]):
                        t_en = t_item.get("title", "")
                        t_zh = translated_cluster_titles[idx_t] if idx_t < len(translated_cluster_titles) else t_en
                        t_time = str(t_item.get("published_at") or t_item.get("seendate") or "")[:16]
                        t_src = zh_source_name(extract_media(t_en, t_item.get("source", "")))
                        st.markdown(f"- **{t_time}** | {t_src} | {t_zh}")
                        if t_zh != t_en:
                            st.caption(f"  原文：{t_en}")

                cross_key = f"cluster_cross_{ck}"
                if st.button("🕵️‍♂️ 对该事件进行多源交叉研判", key=f"btn_cluster_{ci}_{ck}"):
                    if consume_llm():
                        with st.spinner("正在多源交叉研判..."):
                            st.session_state[cross_key] = analyze_multi_source(
                                main_zh,
                                tuple(translated_cluster_titles[:6]) if translated_cluster_titles else tuple(cluster_titles[:6])
                            )

                if cross_key in st.session_state:
                    with st.container(border=True):
                        st.markdown(st.session_state[cross_key])
                        render_confidence_badges(st.session_state[cross_key])

elif nav == "🎯 重点追踪":
    st.subheader("🎯 重点人物、国内议题与全球核心赛道追踪")
    targets = [
        ("🇯🇵 日本全动态（政军经外）", '日本 首相 OR 自民党 OR 防卫省 OR 自卫队 OR 日美同盟 OR 中日关系 OR 日本央行 OR 经济 OR 外交', True),
        ("🇺🇸 美国总统/白宫", '"US President" OR "President Trump" OR "Donald Trump" OR "White House"', False),
        ("🇷🇺 普京/俄罗斯", '"Vladimir Putin" OR "President Putin" OR Kremlin', False),
        ("🇺🇸 黄仁勋/Nvidia", '"Jensen Huang" OR "Nvidia CEO"', False),
        ("🚀 马斯克/SpaceX", '"Elon Musk" OR Tesla OR SpaceX', False),
        ("🇪🇺 欧盟动态", '(EU OR "European Union") AND (policy OR summit OR regulation)', False),
        ("💻 AI算力/半导体", '"AI computing" OR "AI chips" OR semiconductor OR "artificial intelligence"', False),
        ("📈 全球经济", 'economy OR inflation OR "interest rate" OR GDP OR recession', False),
        ("🇨🇳 国内政策与宏观", '中国 政策 OR 国务院 OR 经济 OR 宏观', True),
        ("🇨🇳 国防与军事", '中国 国防部 OR 解放军 OR 军事演练 OR 台海', True),
        ("🇨🇳 科技与产业", '中国 科技 OR 芯片 OR 半导体 OR 人工智能 OR 算力 OR 产业', True),
    ]
    for title, query, is_cn in targets:
        tk = f"track_{stable_key(title)}"
        with st.container(border=True):
            c_title, c_btn = st.columns([3, 1])
            with c_title:
                st.subheader(title)
            with c_btn:
                if st.button("🔄 获取最新情报", key=f"btn_{stable_key(title)}", use_container_width=True):
                    with st.spinner("抓取中..."):
                        if title.startswith("🇯🇵 日本全动态"):
                            st.session_state[tk] = fetch_japan_comprehensive()
                        else:
                            st.session_state[tk] = fetch_google_rss(query, is_cn=is_cn, max_records=8)
                        st.session_state[f"{tk}_page"] = 1

            if tk in st.session_state:
                arts = st.session_state[tk]
                if not arts:
                    st.info("暂无相关最新情报。")
                else:
                    dates = [
                        parse_time(a.get("seendate") or a.get("published_at")).date()
                        for a in arts
                        if parse_time(a.get("seendate") or a.get("published_at"))
                    ]
                    if dates:
                        tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                        tfig = px.bar(tdf, x="date", y="数量", title="专题热度趋势", color_discrete_sequence=["#10b981"])
                        tfig.update_layout(
                            height=180, margin=dict(l=0, r=0, t=30, b=0),
                            paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                            font=dict(color="#334155")
                        )
                        st.plotly_chart(tfig, use_container_width=True)
                    render_paged_results(
                        arts, prefix=f"topic_{stable_key(title)}", show_similarity=False,
                        page_key=f"{tk}_page", export_title=f"{title} 专题情报简报"
                    )

elif nav == "🌐 实时检索":
    st.subheader("🌐 国内/全球实时检索（原文 + 智能研判）")
    default_live_q = st.session_state.get("live_query", "中国 经济 OR 科技 OR 政策")
    gdelt_keyword = st.text_input("🔍 检索关键词", value=default_live_q, key="live_query_input")

    if st.button("🚀 开始抓取", type="primary", use_container_width=True, key="btn_live_search"):
        st.session_state["live_query"] = gdelt_keyword
        with st.spinner("正在实时抓取..."):
            res_cn = fetch_google_rss(gdelt_keyword, is_cn=True, max_records=12)
            if not res_cn:
                res_cn = fetch_google_rss(gdelt_keyword, is_cn=False, max_records=12)
            st.session_state["live_results"] = res_cn
            st.session_state["live_page"] = 1

    if st.session_state.get("live_results"):
        render_paged_results(
            st.session_state["live_results"], prefix="live", show_similarity=False,
            page_key="live_page", export_title="实时检索专业简报"
        )
    else:
        st.info("请输入关键词并点击开始抓取。")

elif nav == "🛰️ AI 语义检索":
    st.subheader("🛰️ AI 混合检索（关键词 + 语义向量 + 高级筛选）")
    search_mode = st.radio("搜索模式", ["混合检索（推荐）", "全文关键词匹配", "AI 语义深度搜索"], horizontal=True, key="sem_mode")
    default_q = st.session_state.get("sem_query", "")
    query_text = st.text_input("输入检索词", value=default_q, placeholder="例如：经济、伊朗、海军、无人机", key="sem_query_input")

    if st.button("🚀 开始搜索", type="primary", key="btn_sem_search"):
        if not query_text.strip():
            st.warning("请输入检索词")
        else:
            st.session_state["sem_query"] = query_text
            try:
                if st.query_params.get("q") != query_text:
                    st.query_params["q"] = query_text
            except Exception:
                pass

            with st.spinner("正在执行检索..."):
                if search_mode == "全文关键词匹配":
                    kw = clean_query_for_supabase(query_text)
                    results = []
                    if base_url and kw:
                        try:
                            r = session.get(
                                f"{base_url}/news?select=*&or=(title.ilike.*{kw}*,content.ilike.*{kw}*,summary.ilike.*{kw}*)&limit=30",
                                headers=HEADERS, timeout=12
                            )
                            if r.status_code == 200:
                                results = r.json()
                                for it in results:
                                    it["hit_type"] = "关键词命中"
                                    it["score"] = 0.75
                        except Exception:
                            results = []
                    st.session_state["sem_results"] = results
                    st.session_state["sem_show_sim"] = False
                    st.session_state["sem_fallback"] = "" if results else "未匹配到关键词，建议切换混合检索。"
                elif search_mode == "AI 语义深度搜索":
                    results = []
                    model = get_embedding_model()
                    if model and base_url:
                        try:
                            embedding = list(model.embed([query_text]))[0].tolist()
                            r = session.post(
                                f"{base_url}/rpc/match_news", headers=HEADERS,
                                json={"query_embedding": embedding, "match_threshold": 0.12, "match_count": 25},
                                timeout=12
                            )
                            if r.status_code == 200:
                                results = r.json()
                                for it in results:
                                    it["hit_type"] = "语义命中"
                                    it["score"] = float(it.get("similarity", 0) or 0)
                        except Exception:
                            results = []
                    st.session_state["sem_results"] = results
                    st.session_state["sem_show_sim"] = True
                    st.session_state["sem_fallback"] = "" if results else "语义未命中，建议切换混合检索。"
                else:
                    results, fallback = hybrid_search(query_text)
                    st.session_state["sem_results"] = results
                    st.session_state["sem_show_sim"] = any("similarity" in it for it in results)
                    st.session_state["sem_fallback"] = fallback
                st.session_state["sem_page"] = 1

    if st.session_state.get("sem_fallback"):
        st.warning(st.session_state["sem_fallback"])

    if st.session_state.get("sem_results"):
        render_paged_results(
            st.session_state["sem_results"], prefix="sem",
            show_similarity=st.session_state.get("sem_show_sim", False),
            page_key="sem_page", export_title="语义检索专业简报"
        )
    else:
        st.info("请输入检索词并点击开始搜索。")

elif nav == "💬 AI 情报参谋":
    st.subheader("💬 AI 情报参谋 (RAG)")
    st.write("直接向我提问，我会基于你数据库里的最新情报为您分析推演。")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    if prompt := st.chat_input("例如：最近国内有哪些重要政策和经济动向？"):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("正在检索情报库并生成研判..."):
                model = get_embedding_model()
                context = ""
                if model and base_url:
                    try:
                        embedding = list(model.embed([prompt]))[0].tolist()
                        r = session.post(
                            f"{base_url}/rpc/match_news", headers=HEADERS,
                            json={"query_embedding": embedding, "match_threshold": 0.12, "match_count": 5},
                            timeout=12
                        )
                        if r.status_code == 200 and r.json():
                            for item in r.json():
                                context += f"标题：{item['title']}\n摘要：{item.get('summary', '无')}\n来源：{item['source']}\n时间：{item['published_at']}\n---\n"
                    except Exception:
                        pass

                if not context:
                    response_text = "抱歉，情报库中暂未检索到相关信息，建议先抓取最新数据。"
                    st.markdown(response_text)
                else:
                    try:
                        client = get_ai_client()
                        sys_prompt = "你是一名资深政经与军政情报分析师。请严格基于提供的参考情报回答用户问题。如果参考情报中无相关信息，请直接说明。"
                        user_prompt = f"用户问题：{prompt}\n\n参考资料：\n{context}\n\n请给出专业的分析研判："
                        resp = client.chat.completions.create(
                            model=get_model_name(),
                            messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                            temperature=0.3, timeout=30
                        )
                        response_text = resp.choices[0].message.content
                        st.markdown(response_text)
                        render_confidence_badges(response_text)
                    except Exception as e:
                        response_text = f"生成失败: {e}"
                        st.markdown(response_text)

        st.session_state.messages.append({"role": "assistant", "content": response_text})

elif nav == "📒 判断台账与回测":
    st.subheader("📒 判断台账与研判回测")
    st.caption("AI 研判入库后可人工标注验证状态；系统根据时间窗口自动提示到期回测。")

    ledger_data = fetch_ledger()
    if not ledger_data:
        st.info("暂无判断台账记录。请先在任意情报卡片点击『🧠 智能研判』，再点『📌 存入判断台账』。")
    else:
        now = datetime.now()
        due_alerts = []
        for row in ledger_data:
            if row.get("status") == "待验证":
                created = parse_time(row.get("created_at"))
                tw = str(row.get("time_window", ""))
                days = 7
                if "1-3" in tw or "1-3月" in tw:
                    days = 90
                elif "长期" in tw:
                    days = 365
                if created:
                    due_dt = created + pd.Timedelta(days=days)
                    due_ts = due_dt.timestamp()
                    if now.timestamp() >= due_ts:
                        due_alerts.append(row)
                    row["_due_ts"] = due_ts
                else:
                    row["_due_ts"] = now.timestamp() + days * 86400
            else:
                row["_due_ts"] = now.timestamp() + 999999

        total = len(ledger_data)
        pending = sum(1 for x in ledger_data if x.get("status") == "待验证")
        verified = sum(1 for x in ledger_data if x.get("status") == "已验证")
        falsified = sum(1 for x in ledger_data if x.get("status") == "证伪")
        partial = sum(1 for x in ledger_data if x.get("status") == "部分正确")
        decided = verified + falsified + partial
        acc = (verified + partial) / decided * 100 if decided else 0

        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("判断总数", total)
        c2.metric("待验证", pending)
        c3.metric("已到期待验证", len(due_alerts))
        c4.metric("已验证", verified)
        c5.metric("证伪", falsified)
        c6.metric("准确率", f"{acc:.1f}%")

        if due_alerts:
            st.warning(f"🔔 有 {len(due_alerts)} 条判断已到时间窗口，请及时验证并更新状态。")

        st.divider()
        sorted_rows = sorted(ledger_data, key=lambda x: x.get("_due_ts", 0))
        for idx, row in enumerate(sorted_rows[:50]):
            lid = row.get("id", idx)
            title = str(row.get("title", "无标题"))
            status = str(row.get("status", "待验证"))
            conf = str(row.get("confidence", ""))
            urg = str(row.get("urgency", ""))
            win = str(row.get("time_window", ""))
            src = str(row.get("source", ""))
            url = str(row.get("url", ""))
            assess = str(row.get("assessment", ""))
            created = str(row.get("created_at", ""))[:16].replace("T", " ")

            due_ts = row.get("_due_ts", 0)
            is_overdue = status == "待验证" and due_ts <= now.timestamp()
            due_note = "🔔 已到期，请验证" if is_overdue else ""

            badge_cls = "badge-high" if conf == "高" else ("badge-mid" if conf == "中" else "badge-low")
            status_cls = "badge-src-lv4" if status == "已验证" else ("badge-high" if status == "证伪" else ("badge-mid" if status == "部分正确" else "badge-low"))

            with st.container(border=True):
                st.markdown(f"**{title}**")
                st.markdown(
                    f'<span class="badge {badge_cls}">置信度：{conf or "未知"}</span>'
                    f'<span class="badge badge-low">紧迫度：{urg or "未知"}</span>'
                    f'<span class="badge badge-low">窗口：{win or "未知"}</span>'
                    f'<span class="badge {status_cls}">状态：{status}</span>'
                    + (f'<span class="badge badge-high">{due_note}</span>' if due_note else ""),
                    unsafe_allow_html=True
                )
                st.caption(f"来源：{src} | 创建：{created}")

                with st.expander("查看研判全文"):
                    st.markdown(assess)

                c_a, c_b, c_c = st.columns([1, 2, 1])
                with c_a:
                    if url:
                        st.link_button("🔗 原文", url, use_container_width=True)
                with c_b:
                    new_status = st.selectbox(
                        "更新验证状态",
                        ["待验证", "已验证", "证伪", "部分正确"],
                        index=["待验证", "已验证", "证伪", "部分正确"].index(status) if status in ["待验证", "已验证", "证伪", "部分正确"] else 0,
                        key=f"ledger_status_{lid}"
                    )
                with c_c:
                    if st.button("保存状态", key=f"ledger_save_{lid}", use_container_width=True):
                        ok = update_ledger_status(lid, new_status)
                        if ok:
                            st.success("✅ 已更新")
                            time.sleep(0.6)
                            st.rerun()
                        else:
                            st.error("❌ 更新失败")

elif nav == "🏷️ 实体档案":
    st.subheader("🏷️ 实体档案与关联追踪")
    st.caption("输入实体名称（中英文均可），查看相关新闻、时间趋势与共现实体。")

    default_entity = st.session_state.get("entity_query", "日本")
    entity_query = st.text_input("实体名称", value=default_entity, placeholder="例如：日本、防卫省、Nvidia、伊朗", key="entity_query_input")
    if st.button("🔍 查询实体档案", type="primary"):
        st.session_state["entity_query"] = entity_query.strip()

    q = st.session_state.get("entity_query", "").strip()
    if not q:
        st.info("请输入实体名称并点击查询。")
    else:
        q_lower = q.lower()
        matched = []
        for it in all_data:
            title = str(it.get("title", "")).lower()
            ents = parse_entities(it.get("entities"))
            ent_hit = any(q_lower in str(e.get("text", "")).lower() for e in ents)
            if ent_hit or q_lower in title:
                matched.append(it)

        if not matched:
            st.warning(f"暂未找到与「{q}」相关的情报。")
        else:
            matched_sorted = sorted(matched, key=lambda x: item_time(x).timestamp() if item_time(x) else 0, reverse=True)
            st.success(f"与「{q}」相关的情报共 {len(matched_sorted)} 条")

            dates = [item_time(it).date() for it in matched_sorted if item_time(it)]
            if dates:
                tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                fig = px.bar(tdf, x="date", y="数量", title=f"「{q}」热度趋势", color_discrete_sequence=["#3b82f6"])
                fig.update_layout(
                    height=220, margin=dict(l=0, r=0, t=30, b=0),
                    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                    font=dict(color="#334155")
                )
                st.plotly_chart(fig, use_container_width=True)

            co_entities = {}
            for it in matched_sorted:
                for e in parse_entities(it.get("entities")):
                    txt = str(e.get("text", "")).strip()
                    if txt and txt.lower() != q_lower:
                        co_entities[txt] = co_entities.get(txt, 0) + 1
            if co_entities:
                top_co = sorted(co_entities.items(), key=lambda x: x[1], reverse=True)[:10]
                st.markdown("**🔗 高频关联实体**")
                tags = "".join([f'<span class="tag-entity">{name} × {cnt}</span>' for name, cnt in top_co])
                st.markdown(tags, unsafe_allow_html=True)

            st.divider()
            st.markdown("**📰 相关情报列表**")
            render_paged_results(
                matched_sorted, prefix=f"entity_{stable_key(q)}", show_similarity=False,
                page_key="entity_page", export_title=f"{q} 实体档案情报简报"
            )
