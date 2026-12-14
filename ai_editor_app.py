import streamlit as st
import os
import pandas as pd
import requests
import time
import xml.etree.ElementTree as ET
import urllib.parse
import trafilatura
import plotly.express as px
import plotly.graph_objects as go
import json
import re
import hashlib
import math
from datetime import datetime, timedelta
from openai import OpenAI

from fastembed import TextEmbedding
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

# ================= 暗色指挥中心 CSS =================
st.markdown("""
<style>
    .stApp {
        background: radial-gradient(circle at top left, #111c33 0%, #0b1220 45%, #070b14 100%);
        color: #e5e7eb;
    }
    [data-testid="stSidebar"] {
        background: #0f172a;
        border-right: 1px solid #1e293b;
    }
    [data-testid="stMetric"] {
        background: rgba(30, 41, 59, 0.72);
        border: 1px solid #334155;
        border-radius: 14px;
        padding: 12px;
    }
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: rgba(15, 23, 42, 0.72);
        border: 1px solid #1e293b;
        border-radius: 14px;
        padding: 4px;
    }
    [data-testid="stExpander"] {
        border: 1px solid #1e293b;
        border-radius: 12px;
        background: rgba(15, 23, 42, 0.55);
    }
    h1, h2, h3, h4 { color: #f8fafc !important; }
    .hero-title {
        font-size: 2.2rem;
        font-weight: 800;
        background: linear-gradient(90deg, #60a5fa, #34d399);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
    }
    .hero-sub { color: #94a3b8; margin-top: 4px; margin-bottom: 10px; }
    .badge {
        display: inline-block;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 0.76rem;
        font-weight: 600;
        margin-right: 5px;
        margin-top: 4px;
        border: 1px solid transparent;
    }
    .badge-high { background: #7f1d1d; color: #fecaca; border-color: #b91c1c; }
    .badge-mid { background: #78350f; color: #fde68a; border-color: #d97706; }
    .badge-low { background: #334155; color: #cbd5e1; border-color: #475569; }
    .badge-src-lv4 { background: #064e3b; color: #a7f3d0; border-color: #059669; }
    .badge-src-lv3 { background: #1e3a8a; color: #bfdbfe; border-color: #2563eb; }
    .badge-src-lv2 { background: #3b0764; color: #e9d5ff; border-color: #7e22ce; }
    .badge-src-lv1 { background: #334155; color: #cbd5e1; border-color: #475569; }
    .tag-entity {
        background: #1e293b;
        color: #cbd5e1;
        padding: 2px 8px;
        border-radius: 12px;
        font-size: 0.78em;
        margin-right: 5px;
        display: inline-block;
        margin-top: 5px;
        border: 1px solid #334155;
    }
</style>
""", unsafe_allow_html=True)

# ================= 0. 极简密码登录（带失败限制） =================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "login_fails" not in st.session_state:
    st.session_state.login_fails = 0
if "lock_until" not in st.session_state:
    st.session_state.lock_until = 0

if not st.session_state.logged_in:
    st.title("🔐 全球政军情报指挥中心 - 访问受限")
    if time.time() < st.session_state.lock_until:
        wait_sec = int(st.session_state.lock_until - time.time())
        st.error(f"❌ 登录失败次数过多，请 {wait_sec} 秒后再试。")
    else:
        password_input = st.text_input("请输入访问密码：", type="password")
        if st.button("登录系统", type="primary"):
            try:
                real_password = st.secrets.get("APP_PASSWORD", "123456")
            except Exception:
                real_password = "123456"

            if password_input == real_password:
                st.session_state.logged_in = True
                st.session_state.login_fails = 0
                st.rerun()
            else:
                st.session_state.login_fails += 1
                if st.session_state.login_fails >= 5:
                    st.session_state.lock_until = time.time() + 60
                    st.error("❌ 密码错误次数过多，已锁定 60 秒。")
                else:
                    st.error("❌ 密码错误。")
    st.stop()

# ================= 1. 配置与网络 =================
try:
    raw_url = str(st.secrets.get("SUPABASE_URL", "")).strip()
    supabase_key = str(st.secrets.get("SUPABASE_KEY", "")).strip()
    wecom_webhook = str(st.secrets.get("WECOM_WEBHOOK", "")).strip()
    deepseek_api_key = str(st.secrets.get("DEEPSEEK_API_KEY", "")).strip()
except Exception:
    raw_url = ""
    supabase_key = ""
    wecom_webhook = ""
    deepseek_api_key = os.environ.get("DEEPSEEK_API_KEY", "")

if deepseek_api_key:
    os.environ["DEEPSEEK_API_KEY"] = deepseek_api_key

clean_url = raw_url.rstrip('/')
if clean_url.startswith("http"):
    domain = clean_url.replace("https://", "").replace("http://", "").split("/")[0]
    base_url = f"https://{domain}/rest/v1"
else:
    domain = clean_url
    base_url = f"https://{domain}/rest/v1" if domain else ""

HEADERS = {
    "apikey": supabase_key,
    "Authorization": f"Bearer {supabase_key}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}

session = requests.Session()
retries = Retry(total=2, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
session.mount('https://', HTTPAdapter(max_retries=retries))

MAX_DAILY_LLM = 150
if "llm_calls" not in st.session_state:
    st.session_state.llm_calls = 0

def consume_llm() -> bool:
    if st.session_state.llm_calls >= MAX_DAILY_LLM:
        st.error(f"⚠️ 今日 AI 调用已达到上限 {MAX_DAILY_LLM} 次，请明日再试。")
        return False
    st.session_state.llm_calls += 1
    return True

def stable_key(text: str) -> str:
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

def is_noise_title(title: str) -> bool:
    lower = str(title).lower()
    noise = [
        "football", "nfl", "nba", "army navy game", "army-navy", "olympic",
        "soccer", "basketball", "baseball", "hockey", "tennis", "golf",
        "橄榄球", "足球", "篮球", "网球", "高尔夫", "奥运", "娱乐", "明星", "综艺"
    ]
    return any(w in lower for w in noise)

def clean_query_for_supabase(q: str) -> str:
    return re.sub(r'[,()"\\]', ' ', str(q)).strip()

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

# 信源等级判定
OFFICIAL_KEYS = [
    "gov", "mil", "mod", "whitehouse", "un.org", "nato", "defense.gov", "mfa",
    "新华社", "新华网", "人民网", "央视", "国防部", "外交部", "国务院", "中国政府网"
]
WIRE_KEYS = ["reuters", "apnews", "afp", "bloomberg", "xinhua", "路透", "美联社", "法新社", "彭博"]
MAINSTREAM_KEYS = [
    "nytimes", "wsj", "bbc", "cnn", "theguardian", "economist", "ft.com",
    "usni", "defensenews", "cnbc", "aljazeera", "环球", "观察者", "财新",
    "澎湃", "上观", "第一财经", "纽约时报", "华尔街日报", "经济学人", "金融时报"
]

def extract_media(title: str, source: str = "") -> str:
    t = str(title or "")
    if " - " in t:
        tail = t.split(" - ")[-1].strip()
        if 1 < len(tail) < 50:
            return tail
    return str(source or "未知信源")

def get_source_level(title: str, source: str = ""):
    media = extract_media(title, source)
    text = f"{source} {media}".lower()
    if any(k in text for k in OFFICIAL_KEYS):
        return {"label": "官方信源", "rank": 4, "media": media, "css": "badge-src-lv4"}
    if any(k in text for k in WIRE_KEYS):
        return {"label": "通讯社", "rank": 3, "media": media, "css": "badge-src-lv3"}
    if any(k in text for k in MAINSTREAM_KEYS):
        return {"label": "主流媒体", "rank": 2, "media": media, "css": "badge-src-lv2"}
    return {"label": "聚合/其他", "rank": 1, "media": media, "css": "badge-src-lv1"}

# ================= 2. 数据加载 =================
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
        res = session.get(f"{base_url}/news?select=*&order=published_at.desc&limit={limit}", headers=HEADERS, timeout=12)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return []

def fetch_history():
    if not base_url or not supabase_key:
        return []
    try:
        res = session.get(f"{base_url}/history?select=*&order=time.desc", headers=HEADERS, timeout=10)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return []

all_data = fetch_all_news(200)
history_data = fetch_history()
internals = [i for i in history_data if not str(i.get('topic', '')).startswith("[快讯]")]

@st.cache_data(ttl=600, show_spinner=False)
def get_gh_status():
    try:
        r = session.get("https://api.github.com/repos/feng08-tech/ai-news-agent/actions/runs?per_page=1", timeout=8)
        if r.status_code == 200:
            runs = r.json().get("workflow_runs", [])
            if runs:
                run = runs[0]
                return {
                    "status": run.get("status", "unknown"),
                    "conclusion": run.get("conclusion") or "运行中",
                    "updated_at": str(run.get("updated_at", ""))[:16].replace("T", " "),
                    "url": run.get("html_url", "")
                }
    except Exception:
        pass
    return None

# ================= 3. AI 与研判函数 =================
def get_ai_client():
    ds_key = os.environ.get("DEEPSEEK_API_KEY")
    if ds_key:
        return OpenAI(api_key=ds_key, base_url="https://api.deepseek.com")
    return OpenAI(api_key="ollama", base_url="http://127.0.0.1:11434/v1")

def get_model_name():
    return "deepseek-chat" if os.environ.get("DEEPSEEK_API_KEY") else "qwen2.5"

@st.cache_data(ttl=3600, show_spinner=False)
def translate_titles(titles_tuple):
    if not titles_tuple:
        return []
    prompt = "请将以下英文标题或实体词翻译成中文。严格按行返回，只输出纯文本。已经是中文的请原样返回。\n\n"
    for t in titles_tuple:
        prompt += f"{t}\n"
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名专业翻译。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            timeout=20
        )
        lines = [x.strip() for x in resp.choices[0].message.content.strip().split("\n") if x.strip()]
        return lines if len(lines) == len(titles_tuple) else list(titles_tuple)
    except Exception:
        return list(titles_tuple)

@st.cache_data(ttl=3600, show_spinner=False)
def generate_smart_assessment(title: str, content: str = "", source: str = "", url: str = "") -> str:
    if not str(title).strip():
        return "⚠️ 缺少原文内容，无法研判。"
    try:
        client = get_ai_client()
        prompt = f"""你是一名资深开源情报（OSINT）与地缘战略研判专家。请严格基于以下搜索到的原文进行智能研判，禁止编造无关事实。

【原文标题】
{title}

【原文内容/摘要】
{content if content else title}

【来源】
{source if source else "未知信源"}

【原文链接】
{url if url else "无"}

请严格按以下结构输出中文智能研判：
### 🧠 结构化智能研判
- **证据链与核心事实**：列出原文确认的核心事实，并用 `[依据1] 原文标题/来源` 标注依据。
- **信源等级与可信度**：说明信源等级与可能的验证缺口。
- **背景与各方意图研判**：分析动因、各方意图或舆论导向。
- **影响与趋势判断**：给出明确结论，标注 `置信度：高/中/低`、`紧迫度：立即关注/持续观察/低`、`时间窗口：1-7天/1-3月/长期`。
- **情景推演（A/B/C）**：
  - A 基准情景（最可能）
  - B 升级情景（风险放大及触发条件）
  - C 缓和情景（降温及触发条件）
- **后续关键观察指标**：列出 2-3 个可验证的具体信号。
"""
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名严谨、结论明确的情报研判专家。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            timeout=30
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 智能研判失败: {e}"

@st.cache_data(ttl=3600, show_spinner=False)
def analyze_multi_source(topic: str, titles_tuple):
    if not titles_tuple:
        return "⚠️ 未找到足够的相关报道进行交叉验证。"
    prompt = f"你是一个高级开源情报（OSINT）分析师。正在对事件《{topic}》进行多源交叉验证。以下是不同媒体的报道标题：\n\n"
    for i, title in enumerate(titles_tuple[:6], 1):
        prompt += f"{i}. 标题：{title}\n"
    prompt += """
请输出【多源情报交叉验证报告】，包含：
1. **共识点**：各媒体确认了哪些核心事实？
2. **分歧与细节差异**：措辞、侧重点、信源倾向有何不同？
3. **信息战/舆论倾向研判**：结合媒体背景，判断其潜在意图与验证缺口。
4. **综合判断**：给出明确判断与置信度（高/中/低）。
"""
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名资深情报研判专家。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.2,
            timeout=30
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 多源研判超时或失败: {e}"

def generate_deep_daily_report(news_list):
    if not news_list:
        return "⚠️ 数据库中没有新闻数据，无法生成内参。"
    lines = []
    for idx, item in enumerate(news_list[:25], 1):
        title = item.get("title", "无标题")
        summary = item.get("summary", "无摘要")
        source = item.get("source", "未知来源")
        pub = str(item.get("published_at", ""))[:16]
        level = get_source_level(title, source)["label"]
        lines.append(f"{idx}. [{pub}] 来源:{source}（{level}） | 标题:{title} | 摘要:{summary}")

    context = "\n".join(lines)
    today_str = datetime.now().strftime("%Y年%m月%d日")
    prompt = f"""你是一名顶级开源情报（OSINT）与地缘战略首席分析师。请严格基于以下 {len(lines)} 条真实情报库数据，撰写一份详尽的《全球军政与国内政经深度内参》（{today_str}）。

【情报原始数据】
{context}

【写作硬性要求】
1. 禁止空泛套话，必须引用具体新闻事实、来源和实体。
2. 每条核心判断必须标注置信度（高/中/低）。
3. 必须按以下结构输出：

# 《全球军政与国内政经深度内参》（{today_str}）

## 一、核心研判与明确判断
- 3-5 条明确判断，格式：**判断X：……**（置信度：高/中/低）。**依据：**具体新闻事实与实体。

## 二、重点情报详细梳理
- 按政策/经济/科技/军事/外交/社会板块归纳 3-4 个主要动向。
- 每个动向列出：时间、来源、核心事实、涉及实体、潜在意图。

## 三、多源对比与舆论倾向
- 对比不同信源/媒体侧重差异、矛盾点或叙事倾向，指出验证缺口。

## 四、趋势推演与风险预警
- **短期（1-7天）**：可能出现的动作或舆论升温点。
- **中期（1-3个月）**：结构性趋势与连锁反应。
- 列出 A/B/C 三种情景（基准/升级/缓和）及触发条件。

## 五、下一步关键观察指标
- 4-6 个可验证的具体观察信号。
"""
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名资深情报研判主管，分析必须详实、有证据链、有明确判断和推演。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            timeout=45
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 深度内参生成失败: {e}"

def save_deep_report_to_history(report_text):
    if not base_url or not supabase_key:
        return "error: 未配置 Supabase"
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    topic = f"[每日内参] 全球军政与国内政经深度内参 {datetime.now().strftime('%Y-%m-%d')}"
    payload = {"topic": topic, "time": current_time, "summary": report_text}
    try:
        res = session.post(f"{base_url}/history", headers=HEADERS, json=payload, timeout=15)
        return "success" if res.status_code in [200, 201] else f"error: {res.text}"
    except Exception as e:
        return f"error: {e}"

def send_to_wecom(title_zh, title_en, url):
    if not wecom_webhook:
        return "未配置企业微信 Webhook"
    try:
        content = f"### 🚨 情报推送\n> **标题：** {title_zh}\n> **原文：** {str(title_en)[:150]}\n\n[点击阅读原文]({url})"
        payload = {"msgtype": "markdown", "markdown": {"content": content[:1800]}}
        res = session.post(wecom_webhook, json=payload, timeout=10)
        if res.status_code == 200 and res.json().get("errcode") == 0:
            return "success"
        return "fail"
    except Exception:
        return "fail"

def analyze_text(text: str, focus: str = "提炼要点、判断影响") -> str:
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名严谨的军政与经济情报分析助手，只基于给定材料分析，不编造。"},
                {"role": "user", "content": f"请基于以下内容进行分析。重点：{focus}\n\n{text}"}
            ],
            temperature=0.3,
            timeout=25
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ AI 分析失败: {e}"

# ================= 4. 抓取与检索函数 =================
def fetch_google_rss(query: str, is_cn: bool = True, max_records: int = 10):
    try:
        if is_cn:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
        else:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        res = session.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        if res.status_code != 200:
            return []
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item")[:max_records]:
            title = item.findtext("title") or ""
            if not title or is_noise_title(title):
                continue
            pub_raw = item.findtext("pubDate") or ""
            try:
                pub_dt = datetime.strptime(pub_raw, "%a, %d %b %Y %H:%M:%S %Z")
                pub_fmt = pub_dt.strftime("%Y-%m-%d %H:%M")
            except Exception:
                pub_fmt = pub_raw or datetime.now().strftime("%Y-%m-%d %H:%M")
            articles.append({
                "title": title,
                "content": title,
                "summary": "",
                "source": "国内综合资讯" if is_cn else "Google News",
                "url": item.findtext("link") or "",
                "published_at": pub_fmt,
                "seendate": pub_fmt,
                "entities": []
            })
        return articles
    except Exception:
        return []

def fetch_domestic_news_now():
    keyword = "中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会)"
    return fetch_google_rss(keyword, is_cn=True, max_records=12)

def fetch_and_summarize(url: str):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"
    }
    real_url = url
    try:
        if "news.google.com" in url:
            res = session.get(url, headers=headers, timeout=8)
            match = re.search(r'data-n-au="([^"]+)"', res.text)
            if match:
                real_url = match.group(1)
    except Exception:
        pass
    try:
        response = session.get(real_url, headers=headers, timeout=10)
        if response.status_code == 200:
            text = trafilatura.extract(response.text)
            if text and len(text) > 100:
                return text[:3000]
    except Exception:
        pass
    try:
        jina_url = f"https://r.jina.ai/{real_url}"
        jina_res = session.get(jina_url, timeout=15)
        if jina_res.status_code == 200 and len(jina_res.text) > 100:
            return jina_res.text[:3000]
    except Exception:
        pass
    return "PAYWALL_BLOCKED"

def hybrid_search(query: str):
    if not base_url:
        return [], "未配置 Supabase"
    kw = clean_query_for_supabase(query)
    kw_results = []
    sem_results = []
    model = get_embedding_model()

    if kw:
        try:
            res = session.get(
                f"{base_url}/news?select=*&or=(title.ilike.*{kw}*,content.ilike.*{kw}*,summary.ilike.*{kw}*)&limit=30",
                headers=HEADERS, timeout=12
            )
            if res.status_code == 200:
                kw_results = res.json()
        except Exception:
            kw_results = []

    if model:
        try:
            embedding = list(model.embed([query]))[0].tolist()
            rpc_payload = {"query_embedding": embedding, "match_threshold": 0.12, "match_count": 25}
            res = session.post(f"{base_url}/rpc/match_news", headers=HEADERS, json=rpc_payload, timeout=12)
            if res.status_code == 200:
                sem_results = res.json()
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
        if key in merged:
            merged[key]["similarity"] = it.get("similarity", 0)
            merged[key]["hit_type"] = "关键词+语义命中"
            merged[key]["score"] = max(merged[key].get("score", 0), float(it.get("similarity", 0)) + 0.25)
        else:
            it["hit_type"] = "语义命中"
            it["score"] = float(it.get("similarity", 0))
            merged[key] = it

    results = list(merged.values())
    fallback = ""
    if not results:
        try:
            res3 = session.get(f"{base_url}/news?select=*&order=published_at.desc&limit=10", headers=HEADERS, timeout=10)
            if res3.status_code == 200:
                results = res3.json()
                for it in results:
                    it["hit_type"] = "最新兜底"
                    it["score"] = 0.1
                fallback = "未精确命中，以下展示库中最新 10 条原文供参考。"
        except Exception:
            pass
    return results, fallback

# ================= 5. 过滤/排序/聚合/图谱 =================
def item_time(item):
    val = item.get("published_at") or item.get("seendate") or item.get("time")
    return parse_time(val)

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
        out.sort(key=lambda x: float(x.get("score", x.get("similarity", 0))), reverse=True)
    else:
        def sort_dt(x):
            d = item_time(x)
            return d.timestamp() if d else 0
        out.sort(key=sort_dt, reverse=True)
    return out

def tokenize_title(title: str):
    text = str(title).lower()
    words = set(re.findall(r'[a-z]{4,}', text))
    cn = re.sub(r'[^\u4e00-\u9fff]', '', text)
    grams = set()
    for i in range(len(cn) - 1):
        grams.add(cn[i:i+2])
    return words | grams

def cluster_news(items, max_clusters=6):
    clusters = []
    for it in items[:80]:
        ents = {e.get("text", "").lower() for e in parse_entities(it.get("entities")) if e.get("text")}
        toks = tokenize_title(it.get("title", ""))
        placed = False
        for cl in clusters:
            ent_j = len(ents & cl["entities"]) / max(1, len(ents | cl["entities"]))
            tok_j = len(toks & cl["tokens"]) / max(1, len(toks | cl["tokens"]))
            if (len(ents & cl["entities"]) >= 2) or (len(ents & cl["entities"]) >= 1 and tok_j >= 0.25) or tok_j >= 0.5:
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
    "美国": ("美国", 38.0, -97.0), "united states": ("美国", 38.0, -97.0), "us": ("美国", 38.0, -97.0),
    "华盛顿": ("华盛顿", 38.9, -77.0), "washington": ("华盛顿", 38.9, -77.0),
    "伊朗": ("伊朗", 32.0, 53.0), "iran": ("伊朗", 32.0, 53.0),
    "德黑兰": ("德黑兰", 35.7, 51.4), "tehran": ("德黑兰", 35.7, 51.4),
    "俄罗斯": ("俄罗斯", 60.0, 90.0), "russia": ("俄罗斯", 60.0, 90.0),
    "莫斯科": ("莫斯科", 55.75, 37.6), "moscow": ("莫斯科", 55.75, 37.6),
    "乌克兰": ("乌克兰", 49.0, 32.0), "ukraine": ("乌克兰", 49.0, 32.0),
    "基辅": ("基辅", 50.45, 30.5), "kyiv": ("基辅", 50.45, 30.5),
    "日本": ("日本", 36.0, 138.0), "japan": ("日本", 36.0, 138.0),
    "东京": ("东京", 35.7, 139.7), "tokyo": ("东京", 35.7, 139.7),
    "韩国": ("韩国", 36.5, 127.5), "south korea": ("韩国", 36.5, 127.5),
    "首尔": ("首尔", 37.56, 126.97), "seoul": ("首尔", 37.56, 126.97),
    "以色列": ("以色列", 31.0, 34.8), "israel": ("以色列", 31.0, 34.8),
    "加沙": ("加沙", 31.5, 34.5), "gaza": ("加沙", 31.5, 34.5),
    "红海": ("红海", 20.0, 38.0), "red sea": ("红海", 20.0, 38.0),
    "菲律宾": ("菲律宾", 12.9, 121.8), "philippines": ("菲律宾", 12.9, 121.8),
    "印度": ("印度", 21.0, 78.0), "india": ("印度", 21.0, 78.0),
    "英国": ("英国", 54.0, -2.0), "uk": ("英国", 54.0, -2.0), "london": ("伦敦", 51.5, -0.1),
    "欧盟": ("欧盟", 50.8, 4.4), "eu": ("欧盟", 50.8, 4.4), "brussels": ("布鲁塞尔", 50.85, 4.35),
    "北约": ("北约", 50.8, 4.4), "nato": ("北约", 50.8, 4.4)
}

def build_map_df(items):
    counts = {}
    for it in items:
        ents = parse_entities(it.get("entities"))
        texts = [str(e.get("text", "")) for e in ents if e.get("label") in ["LOC", "GPE", "LOCATION"]]
        texts.append(str(it.get("title", "")))
        seen = set()
        for text in texts:
            lower = text.lower()
            for key, (name, lat, lon) in LOC_COORDS.items():
                if key in ["us", "eu", "uk"]:
                    matched = re.search(rf'\b{key}\b', lower)
                else:
                    matched = key in lower
                if matched and name not in seen:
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
    freq = {}
    types = {}
    cooccur = {}
    for it in items:
        ents = parse_entities(it.get("entities"))
        names = []
        for e in ents:
            txt = str(e.get("text", "")).strip()
            lbl = str(e.get("label", ""))
            if not txt:
                continue
            freq[txt] = freq.get(txt, 0) + 1
            if txt not in types:
                types[txt] = lbl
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
        angle = 2 * math.pi * i / max(1, n)
        pos[name] = (math.cos(angle), math.sin(angle))
    edge_x, edge_y = [], []
    for (a, b), cnt in sorted(cooccur.items(), key=lambda x: x[1], reverse=True)[:20]:
        if a in pos and b in pos:
            x0, y0 = pos[a]
            x1, y1 = pos[b]
            edge_x += [x0, x1, None]
            edge_y += [y0, y1, None]
    node_x = [pos[n][0] for n in node_names]
    node_y = [pos[n][1] for n in node_names]
    node_size = [8 + min(30, freq[n] * 2) for n in node_names]
    color_map = {"ORG": "#60a5fa", "LOC": "#34d399", "PERSON": "#fbbf24", "GPE": "#34d399"}
    node_colors = [color_map.get(types.get(n, ""), "#94a3b8") for n in node_names]
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=edge_x, y=edge_y, mode="lines",
        line=dict(width=1, color="#475569"), hoverinfo="none"
    ))
    fig.add_trace(go.Scatter(
        x=node_x, y=node_y, mode="markers+text",
        text=node_names, textposition="top center",
        marker=dict(size=node_size, color=node_colors, line=dict(width=1, color="#0f172a")),
        hovertemplate="<b>%{text}</b><br>出现次数: %{customdata}<extra></extra>",
        customdata=[freq[n] for n in node_names]
    ))
    fig.update_layout(
        showlegend=False,
        height=360,
        margin=dict(l=10, r=10, t=30, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#cbd5e1"),
        xaxis=dict(visible=False),
        yaxis=dict(visible=False),
        title=dict(text="🕸️ 高频实体共现关系图谱", font=dict(color="#f8fafc", size=16))
    )
    return fig

def make_brief_markdown(title: str, items, report_text: str = ""):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# {title}",
        "",
        "- **密级**：内部研判 / 仅限决策层",
        f"- **生成时间**：{now}",
        f"- **情报条目数**：{len(items)}",
        "",
        "## 一、核心研判摘要",
        report_text if report_text else "（未生成长篇内参，以下为情报条目证据链。）",
        "",
        "## 二、情报条目与证据链",
        ""
    ]
    for idx, it in enumerate(items[:30], 1):
        title_i = it.get("title", "无标题")
        src = it.get("source", "未知")
        lvl = get_source_level(title_i, src)
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        url = it.get("url", "")
        summary = it.get("summary", "")
        lines.append(f"{idx}. **[{lvl['label']}] {title_i}**")
        lines.append(f"   - 来源：{src}（{lvl['media']}） | 时间：{pub}")
        if url:
            lines.append(f"   - 原文：{url}")
        if summary:
            lines.append(f"   - 洞察：{summary}")
        lines.append("")
    lines += [
        "## 三、来源附录",
        "本简报基于情报库与实时信源自动汇总，AI 研判结论需结合原文链接人工复核。",
        "密钥安全提示：建议定期轮换 Supabase / DeepSeek / Webhook 密钥。"
    ]
    return "\n".join(lines)

# ================= 6. 侧边栏：健康、筛选、历史、安全 =================
sources_list = []
if all_data:
    sources_list = sorted({str(x.get("source", "")) for x in all_data if x.get("source")})[:30]

with st.sidebar:
    st.header("📊 系统健康监控")
    latest_pub = ""
    if all_data:
        latest_pub = str(all_data[0].get("published_at", ""))[:16]
    gh_status = get_gh_status()
    st.caption(f"库内情报：{len(all_data)} 条 | 最近入库：{latest_pub or '未知'}")
    if gh_status:
        conclusion = gh_status.get("conclusion", "未知")
        st.caption(f"GitHub Actions：{conclusion} | {gh_status.get('updated_at', '')}")
        if gh_status.get("url"):
            st.link_button("查看 Actions 运行日志", gh_status["url"], use_container_width=True)
    else:
        st.caption("GitHub Actions：状态获取失败/限流")
    st.caption(f"今日 AI 调用估算：{st.session_state.llm_calls} / {MAX_DAILY_LLM}")

    st.divider()
    st.header("🎛️ 全局高级筛选")
    filter_days = st.select_slider(
        "时间范围",
        options=[0, 1, 3, 7, 14, 30, 90],
        value=0,
        format_func=lambda x: "全部" if x == 0 else f"近 {x} 天"
    )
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
                payload = {"msgtype": "markdown", "markdown": {"content": "### 🔔 情报系统测试\n> 企业微信推送通道已成功打通！"}}
                res = session.post(wecom_webhook, json=payload, timeout=10)
                if res.status_code == 200 and res.json().get("errcode") == 0:
                    st.success("测试消息已发送！")
                else:
                    st.error(f"发送失败: {res.text}")
            except Exception as e:
                st.error(f"网络错误: {e}")

    st.divider()
    st.header("🗂️ 历史内参归档")
    if not internals:
        st.info("暂无历史内参归档。")
    else:
        for item in internals[:10]:
            topic_str = str(item.get('topic', '无标题'))
            short_title = topic_str[:22] + "..." if len(topic_str) > 22 else topic_str
            key_id = item.get('id', stable_key(topic_str))
            with st.expander(f"🕒 {item.get('time', '未知')} | {short_title}"):
                st.markdown(f"**标题：** {topic_str}")
                st.markdown(str(item.get("summary") or "无内容"))
                if st.button("🗑️ 删除此归档", key=f"del_{key_id}"):
                    try:
                        session.delete(f"{base_url}/history?id=eq.{item.get('id')}", headers=HEADERS)
                        st.rerun()
                    except Exception as e:
                        st.error(f"删除失败: {e}")

    st.divider()
    with st.expander("🔐 安全与密钥提醒"):
        st.warning("如密钥曾在截图/公开场合暴露，请立即轮换 Supabase Key、DeepSeek API Key 和 Webhook。")
        st.caption("默认密码 123456 建议在 Streamlit Secrets 中修改 APP_PASSWORD。")

    if st.button("🚪 退出登录", use_container_width=True):
        st.session_state.logged_in = False
        st.rerun()

# ================= 7. 通用渲染组件 =================
def render_confidence_badges(text: str):
    m_conf = re.search(r'置信度[：:]\s*(高|中|低)', text)
    m_urg = re.search(r'紧迫度[：:]\s*([^\n；;]+)', text)
    m_win = re.search(r'时间窗口[：:]\s*([^\n；;]+)', text)
    badges = []
    if m_conf:
        lvl = m_conf.group(1)
        cls = "badge-high" if lvl == "高" else ("badge-mid" if lvl == "中" else "badge-low")
        badges.append(f'<span class="badge {cls}">置信度：{lvl}</span>')
    if m_urg:
        badges.append(f'<span class="badge badge-mid">紧迫度：{m_urg.group(1).strip()}</span>')
    if m_win:
        badges.append(f'<span class="badge badge-low">窗口：{m_win.group(1).strip()}</span>')
    if badges:
        st.markdown("".join(badges), unsafe_allow_html=True)

def render_news_item(item, prefix="item", show_similarity=False, allow_push=True):
    title = item.get("title", "无标题")
    content = item.get("content", "")
    summary = item.get("summary", "")
    source = item.get("source", "未知")
    url = item.get("url", "")
    pub = str(item.get("published_at") or item.get("seendate") or "")[:16]
    ents = parse_entities(item.get("entities"))
    src_info = get_source_level(title, source)
    k = stable_key(f"{prefix}|{title}|{url}")

    with st.container(border=True):
        st.subheader(f"📰 {title}")

        badges_html = f'<span class="badge {src_info["css"]}">{src_info["label"]} · {src_info["media"]}</span>'
        badges_html += f'<span class="badge badge-low">来源：{source}</span>'
        if item.get("hit_type"):
            badges_html += f'<span class="badge badge-mid">{item.get("hit_type")}</span>'
        if show_similarity and item.get("similarity") is not None:
            badges_html += f'<span class="badge badge-high">匹配度 {float(item.get("similarity", 0))*100:.1f}%</span>'
        st.markdown(badges_html, unsafe_allow_html=True)
        st.caption(f"🕒 发布时间：{pub or '未知'}")

        if content and content != title:
            st.markdown(f"**原文内容：** {str(content)[:400]}...")
        else:
            st.markdown(f"**原文摘要：** {title}")

        if summary:
            st.info(f"🤖 **库内洞察：** {summary}")

        if ents:
            tags_html = "".join([
                f'<span class="tag-entity">{e.get("text")} ({e.get("label")})</span>'
                for e in ents[:10]
            ])
            st.markdown(tags_html, unsafe_allow_html=True)

        c1, c2, c3, c4 = st.columns([1, 1, 1, 1])
        with c1:
            if url:
                st.link_button("🔗 阅读原文", url, use_container_width=True)

        assess_key = f"assess_{k}"
        with c2:
            if st.button("🧠 智能研判", key=f"btn_assess_{k}", use_container_width=True, type="primary"):
                if consume_llm():
                    with st.spinner("正在基于原文生成结构化研判..."):
                        st.session_state[assess_key] = generate_smart_assessment(
                            title, content if content else summary, source, url
                        )

        cross_key = f"cross_{k}"
        with c3:
            if st.button("🕵️‍♂️ 多源交叉验证", key=f"btn_cross_{k}", use_container_width=True):
                if consume_llm():
                    with st.spinner("正在多源检索并交叉验证..."):
                        clean_topic = re.sub(r'\s+-\s+[^-]{1,40}$', '', title).strip()
                        clean_topic = re.sub(r'[^\w\s\u4e00-\u9fff]', ' ', clean_topic).strip()[:60]
                        related = fetch_google_rss(clean_topic, is_cn=True, max_records=6)
                        if not related:
                            related = fetch_google_rss(clean_topic, is_cn=False, max_records=6)
                        titles_tuple = tuple([title] + [r.get("title", "") for r in related[:5]])
                        st.session_state[cross_key] = analyze_multi_source(clean_topic or title, titles_tuple)

        with c4:
            if allow_push:
                if st.button("📱 推送微信", key=f"btn_push_{k}", use_container_width=True):
                    urgency = "突发" if re.search(r'袭击|战争|导弹|制裁|军演|突发|attack|strike|war|sanction|missile', title + summary, re.I) else "情报"
                    push_res = send_to_wecom(f"【{urgency}】{title}", title, url)
                    if push_res == "success":
                        st.success("✅ 已推送！")
                    else:
                        st.error("❌ 推送失败，请检查 WECOM_WEBHOOK。")

        if assess_key in st.session_state:
            with st.container(border=True):
                st.markdown(st.session_state[assess_key])
                render_confidence_badges(st.session_state[assess_key])

        if cross_key in st.session_state:
            with st.container(border=True):
                st.markdown("### 📊 多源情报交叉验证报告")
                st.markdown(st.session_state[cross_key])

def render_paged_results(items, prefix: str, show_similarity=False, page_key=None, export_title="专业情报简报"):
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

    nav_c1, nav_c2, nav_c3 = st.columns([1, 2, 1])
    with nav_c1:
        if st.button("⬅️ 上一页", key=f"prev_{page_key}", use_container_width=True):
            st.session_state[page_key] = max(1, page - 1)
            st.rerun()
    with nav_c3:
        if st.button("下一页 ➡️", key=f"next_{page_key}", use_container_width=True):
            st.session_state[page_key] = min(max_page, page + 1)
            st.rerun()

    start = (page - 1) * page_size
    page_items = filtered[start:start + page_size]

    with nav_c2:
        brief_md = make_brief_markdown(export_title, filtered[:30])
        st.download_button(
            "📥 导出当前结果简报 (Markdown)",
            data=brief_md,
            file_name=f"brief_{prefix}_{datetime.now().strftime('%Y%m%d_%H%M')}.md",
            mime="text/markdown",
            use_container_width=True,
            key=f"dl_{page_key}"
        )

    for it in page_items:
        render_news_item(it, prefix=prefix, show_similarity=show_similarity)

# ================= 8. 顶部标题与持久导航 =================
st.markdown("""
<div class="hero">
  <div class="hero-title">🌍 全球政军情报指挥中心</div>
  <div class="hero-sub">原文证据链 · 信源分级 · 多源交叉验证 · 结构化智能研判 · 国内与国际态势感知</div>
</div>
""", unsafe_allow_html=True)

NAV_OPTIONS = ["📊 情报大屏", "🎯 重点追踪", "🌐 实时检索", "🛰️ AI 语义检索", "💬 AI 情报参谋"]

# 查询参数恢复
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

nav = st.radio(
    "导航",
    NAV_OPTIONS,
    horizontal=True,
    key="main_nav",
    label_visibility="collapsed",
    on_change=sync_nav_query
)

# ================= 9. 各模块 =================
if nav == "📊 情报大屏":
    st.subheader("📈 情报态势感知大屏")
    filtered_all = apply_filters(all_data, filter_days, selected_sources, min_level_rank, sort_by)

    if not filtered_all:
        st.info("暂无符合筛选条件的数据，请在后台抓取新闻或调整侧边栏筛选。")
    else:
        df_all = pd.DataFrame(filtered_all)

        col1, col2, col3, col4, col5 = st.columns(5)
        col1.metric("筛选后情报数", len(filtered_all))
        col2.metric("总库情报数", len(all_data))
        col3.metric("涉及信源", df_all['source'].nunique() if 'source' in df_all else 0)

        all_entities = []
        for it in filtered_all:
            for e in parse_entities(it.get("entities")):
                if e.get("label") in ["LOC", "ORG", "PERSON", "GPE"]:
                    all_entities.append(e.get("text", ""))
        top_entity = pd.Series(all_entities).value_counts().index[0] if all_entities else "无"
        top_entity_zh = translate_titles((top_entity,))[0] if top_entity != "无" else "无"
        col4.metric("当前热点实体", top_entity_zh)

        today = datetime.now().strftime("%Y-%m-%d")
        today_count = sum(1 for it in filtered_all if today in str(it.get("published_at", "")))
        col5.metric("今日新增", today_count)

        st.divider()

        c_left, c_right = st.columns(2)
        with c_left:
            st.markdown("**📊 情报趋势变化**")
            dates = []
            for it in filtered_all:
                dt = item_time(it)
                if dt:
                    dates.append(dt.date())
            if dates:
                trend_df = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量")
                trend_df = trend_df.sort_values("date")
                fig_line = px.area(trend_df, x="date", y="数量", color_discrete_sequence=["#3b82f6"])
                fig_line.update_traces(hovertemplate="日期: %{x}<br>情报数: %{y}<extra></extra>")
                fig_line.update_layout(
                    margin=dict(l=0, r=0, t=10, b=0), height=250,
                    xaxis_title="日期", yaxis_title="情报数量",
                    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                    font=dict(color="#cbd5e1")
                )
                st.plotly_chart(fig_line, use_container_width=True)
            else:
                st.info("暂无有效时间数据。")

        with c_right:
            st.markdown("**📡 信源分布占比**")
            source_counts = pd.Series([str(it.get("source", "未知")) for it in filtered_all]).value_counts().head(6).reset_index()
            source_counts.columns = ["信源", "数量"]
            fig_pie = px.pie(source_counts, names="信源", values="数量", hole=0.42)
            fig_pie.update_traces(hovertemplate="信源: %{label}<br>数量: %{value}<extra></extra>")
            fig_pie.update_layout(
                margin=dict(l=0, r=0, t=10, b=0), height=250,
                legend_title="信源",
                paper_bgcolor="rgba(0,0,0,0)",
                font=dict(color="#cbd5e1")
            )
            st.plotly_chart(fig_pie, use_container_width=True)

        st.divider()

        st.markdown("**🔥 高频热词（机构/地点/人物）**")
        if all_entities:
            raw_counts = pd.Series(all_entities).value_counts().head(10).reset_index()
            raw_counts.columns = ["实体", "出现次数"]
            trans_ents = translate_titles(tuple(raw_counts["实体"].tolist()))
            raw_counts["实体"] = trans_ents
            fig_bar = px.bar(raw_counts, x="实体", y="出现次数", color="出现次数", color_continuous_scale="Blues")
            fig_bar.update_traces(hovertemplate="<b>%{x}</b><br>出现次数: %{y}<extra></extra>")
            fig_bar.update_layout(
                margin=dict(l=0, r=0, t=10, b=0), height=300,
                xaxis_title="实体热词", yaxis_title="提及次数",
                paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                font=dict(color="#cbd5e1"),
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
                    map_df, lat="lat", lon="lon", size="count",
                    text="name", hover_name="name", color="count",
                    color_continuous_scale="Reds", projection="natural earth"
                )
                fig_map.update_layout(
                    height=360,
                    margin=dict(l=0, r=0, t=30, b=0),
                    title=dict(text="🌍 热点实体地理态势", font=dict(color="#f8fafc", size=16)),
                    geo=dict(
                        bgcolor="rgba(0,0,0,0)",
                        showland=True, landcolor="#1e293b",
                        showocean=True, oceancolor="#0b1220",
                        showcountries=True, countrycolor="#334155",
                        showcoastlines=True, coastlinecolor="#334155",
                        showframe=False
                    ),
                    paper_bgcolor="rgba(0,0,0,0)",
                    font=dict(color="#cbd5e1"),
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
        st.subheader("🧩 事件自动聚合与多源验证")
        clusters = cluster_news(filtered_all)
        if not clusters:
            st.info("暂无事件聚类。")
        else:
            for ci, cl in enumerate(clusters):
                first = cl["items"][0]
                cluster_titles = [x.get("title", "") for x in cl["items"]]
                cluster_sources = sorted({extract_media(x.get("title", ""), x.get("source", "")) for x in cl["items"]})
                times = [str(x.get("published_at", ""))[:16] for x in cl["items"] if x.get("published_at")]
                first_time = min(times) if times else "未知"
                latest_time = max(times) if times else "未知"
                ck = stable_key("cluster_" + str(cluster_titles[:2]))
                with st.container(border=True):
                    st.markdown(f"#### 🧩 事件聚合 #{ci+1}：{cluster_titles[0]}")
                    st.caption(f"相关信源数：{len(cluster_sources)} | 首现：{first_time} | 最新：{latest_time}")
                    st.markdown("**涉及信源：** " + "、".join(cluster_sources[:8]))
                    with st.expander("查看该事件多源标题对比"):
                        for t in cluster_titles[:8]:
                            st.markdown(f"- {t}")
                    cross_key = f"cluster_cross_{ck}"
                    if st.button("🕵️‍♂️ 对该事件进行多源交叉研判", key=f"btn_cluster_{ck}"):
                        if consume_llm():
                            with st.spinner("正在多源交叉研判..."):
                                st.session_state[cross_key] = analyze_multi_source(cluster_titles[0], tuple(cluster_titles[:6]))
                    if cross_key in st.session_state:
                        with st.container(border=True):
                            st.markdown(st.session_state[cross_key])

        st.divider()
        st.subheader("📄 最新情报内参")
        tab_in, tab_fl = st.tabs(["📄 每日深度内参", "⚡ 国内快讯"])

        with tab_in:
            c_btn1, c_btn2, c_btn3 = st.columns([1, 1, 1])
            with c_btn1:
                if st.button("🧠 生成/更新今日深度内参", type="primary", use_container_width=True):
                    if consume_llm():
                        with st.spinner("AI 正在撰写深度内参..."):
                            st.session_state["deep_report"] = generate_deep_daily_report(filtered_all)
            with c_btn2:
                if st.session_state.get("deep_report"):
                    if st.button("📥 保存内参到侧边栏历史库", use_container_width=True):
                        with st.spinner("保存中..."):
                            save_res = save_deep_report_to_history(st.session_state["deep_report"])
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
                        "📥 导出深度内参简报",
                        data=brief_md,
                        file_name=f"daily_brief_{datetime.now().strftime('%Y%m%d')}.md",
                        mime="text/markdown",
                        use_container_width=True,
                        key="dl_daily_brief"
                    )

            if st.session_state.get("deep_report"):
                with st.container(border=True):
                    st.markdown(st.session_state["deep_report"])
                    render_confidence_badges(st.session_state["deep_report"])
            else:
                if internals:
                    with st.container(border=True):
                        st.caption(f"最新历史内参：{internals[0].get('time', '')} | {internals[0].get('topic', '')}")
                        st.markdown(str(internals[0].get("summary")))
                else:
                    st.warning("暂无深度内参，请点击上方按钮生成。")

        with tab_fl:
            col_dom1, col_dom2 = st.columns([1, 1])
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
                    st.session_state["domestic_live_data"],
                    prefix="domestic",
                    show_similarity=False,
                    page_key="dom_page",
                    export_title="国内快讯简报"
                )
            else:
                domestic_news = [it for it in filtered_all if re.search(r'[\u4e00-\u9fff]', str(it.get("title", "")))]
                if domestic_news:
                    render_paged_results(
                        domestic_news,
                        prefix="domestic_db",
                        show_similarity=False,
                        page_key="dom_db_page",
                        export_title="国内快讯简报"
                    )
                else:
                    st.info("数据库暂无国内快讯，请点击上方按钮抓取。")

elif nav == "🎯 重点追踪":
    st.subheader("🎯 重点人物、国内议题与全球核心赛道追踪")
    st.caption("保留搜索原文，支持专题趋势、智能研判与多源交叉验证。")

    targets = [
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
                        st.session_state[tk] = fetch_google_rss(query, is_cn=is_cn, max_records=8)
                        st.session_state[f"{tk}_page"] = 1

            if tk in st.session_state:
                arts = st.session_state[tk]
                if not arts:
                    st.info("暂无相关最新情报。")
                else:
                    # 专题趋势
                    dates = []
                    for a in arts:
                        dt = parse_time(a.get("seendate") or a.get("published_at"))
                        if dt:
                            dates.append(dt.date())
                    if dates:
                        tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                        tfig = px.bar(tdf, x="date", y="数量", title="专题热度趋势", color_discrete_sequence=["#34d399"])
                        tfig.update_layout(
                            height=180, margin=dict(l=0, r=0, t=30, b=0),
                            paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                            font=dict(color="#cbd5e1")
                        )
                        st.plotly_chart(tfig, use_container_width=True)

                    render_paged_results(
                        arts,
                        prefix=f"topic_{stable_key(title)}",
                        show_similarity=False,
                        page_key=f"{tk}_page",
                        export_title=f"{title} 专题情报简报"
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
            st.session_state["live_results"],
            prefix="live",
            show_similarity=False,
            page_key="live_page",
            export_title="实时检索专业简报"
        )
    else:
        st.info("请输入关键词并点击开始抓取。")

elif nav == "🛰️ AI 语义检索":
    st.subheader("🛰️ AI 混合检索（关键词 + 语义向量 + 高级筛选）")
    search_mode = st.radio(
        "搜索模式",
        ["混合检索（推荐）", "全文关键词匹配", "AI 语义深度搜索"],
        horizontal=True,
        key="sem_mode"
    )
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
            with st.spinner("正在执行混合检索..."):
                if search_mode == "全文关键词匹配":
                    kw = clean_query_for_supabase(query_text)
                    results = []
                    if base_url and kw:
                        try:
                            res = session.get(
                                f"{base_url}/news?select=*&or=(title.ilike.*{kw}*,content.ilike.*{kw}*,summary.ilike.*{kw}*)&limit=30",
                                headers=HEADERS, timeout=12
                            )
                            if res.status_code == 200:
                                results = res.json()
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
                            rpc_payload = {"query_embedding": embedding, "match_threshold": 0.12, "match_count": 25}
                            res = session.post(f"{base_url}/rpc/match_news", headers=HEADERS, json=rpc_payload, timeout=12)
                            if res.status_code == 200:
                                results = res.json()
                                for it in results:
                                    it["hit_type"] = "语义命中"
                                    it["score"] = float(it
