import streamlit as st
import os
import pandas as pd
import requests
import time
import xml.etree.ElementTree as ET
import urllib.parse
import trafilatura
import altair as alt
import plotly.express as px
import json
import re
from datetime import datetime
from openai import OpenAI

from fastembed import TextEmbedding
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

# ================= 0. 极简密码登录 =================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False

if not st.session_state.logged_in:
    st.title("🔐 全球政军情报指挥中心 - 访问受限")
    password_input = st.text_input("请输入访问密码：", type="password")
    if st.button("登录系统", type="primary"):
        try:
            real_password = st.secrets.get("APP_PASSWORD", "123456")
        except:
            real_password = "123456"

        if password_input == real_password:
            st.session_state.logged_in = True
            st.rerun()
        else:
            st.error("❌ 密码错误。")
    st.stop()

# ================= 1. 配置与网络重试 =================
try:
    raw_url = str(st.secrets.get("SUPABASE_URL", "")).strip()
    supabase_key = str(st.secrets.get("SUPABASE_KEY", "")).strip()
    wecom_webhook = str(st.secrets.get("WECOM_WEBHOOK", "")).strip()
    deepseek_api_key = str(st.secrets.get("DEEPSEEK_API_KEY", "")).strip()
except:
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

@st.cache_resource(show_spinner=False)
def get_embedding_model():
    try:
        return TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    except Exception as e:
        return None

session = requests.Session()
retries = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
session.mount('https://', HTTPAdapter(max_retries=retries))

# 噪声过滤词
NOISE_WORDS = [
    "football", "nfl", "nba", "army navy game", "army-navy", "olympic",
    "soccer", "basketball", "baseball", "hockey", "tennis", "golf",
    "橄榄球", "足球", "篮球", "网球", "高尔夫", "奥运", "娱乐", "明星", "综艺"
]

def is_noise_title(title: str) -> bool:
    lower = str(title).lower()
    return any(w in lower for w in NOISE_WORDS)

def is_domestic_info(item: dict) -> bool:
    title = str(item.get("title", ""))
    summary = str(item.get("summary", ""))
    content = str(item.get("content", ""))
    source = str(item.get("source", ""))
    text = f"{title} {summary} {content}"
    lower = text.lower()

    if is_noise_title(title):
        return False

    if re.search(r'[\u4e00-\u9fff]', title) or re.search(r'[\u4e00-\u9fff]', summary):
        return True

    domestic_keywords = [
        "中国", "国内", "国务院", "解放军", "外交部", "国防部", "发改委",
        "政策", "经济", "科技", "芯片", "半导体", "台海", "北京", "上海",
        "香港", "澳门", "台湾", "China", "Beijing", "Chinese", "国内综合资讯"
    ]
    if any(k.lower() in lower for k in domestic_keywords) or "国内" in source:
        return True

    return False

# 提前拉取历史库数据
history_data = []
if base_url and supabase_key:
    try:
        res_history = session.get(f"{base_url}/history?select=*&order=time.desc", headers=HEADERS, timeout=10)
        if res_history.status_code == 200:
            history_data = res_history.json()
    except Exception:
        history_data = []

internals = [i for i in history_data if not str(i.get('topic', '')).startswith("[快讯]")]

# ================= 2. 左侧边栏 =================
with st.sidebar:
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
        for item in internals:
            topic_str = str(item.get('topic', '无标题'))
            short_title = topic_str[:22] + "..." if len(topic_str) > 22 else topic_str
            with st.expander(f"🕒 {item.get('time', '未知')} | {short_title}"):
                st.markdown(f"**标题：** {topic_str}")
                st.markdown(str(item.get("summary") or "无内容"))
                if st.button("🗑️ 删除此归档", key=f"del_{item.get('id')}"):
                    try:
                        session.delete(f"{base_url}/history?id=eq.{item.get('id')}", headers=HEADERS)
                        st.rerun()
                    except Exception as e:
                        st.error(f"删除失败: {e}")

    st.divider()
    if st.button("🚪 退出登录", use_container_width=True):
        st.session_state.logged_in = False
        st.rerun()

# ================= 3. 核心功能函数 =================
def get_ai_client():
    ds_key = os.environ.get("DEEPSEEK_API_KEY")
    if ds_key:
        return OpenAI(api_key=ds_key, base_url="https://api.deepseek.com")
    return OpenAI(api_key="ollama", base_url="http://127.0.0.1:11434/v1")

def get_model_name():
    return "deepseek-chat" if os.environ.get("DEEPSEEK_API_KEY") else "qwen2.5"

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
            timeout=45
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ AI 分析失败: {e}"

# 【核心新增】针对单条原文的智能研判
@st.cache_data(ttl=3600, show_spinner=False)
def generate_smart_assessment(title: str, content: str = "", source: str = "") -> str:
    if not title.strip():
        return "⚠️ 缺少原文内容，无法研判。"
    client = get_ai_client()
    prompt = f"""你是一名资深开源情报（OSINT）与地缘战略研判专家。请严格基于以下搜索到的新闻原文进行智能研判，不要编造无关事实。

【原文标题】
{title}

【原文内容/摘要】
{content if content else title}

【来源】
{source if source else "未知信源"}

请严格按以下结构输出中文智能研判：
### 🧠 智能研判
- **核心事实**：提炼原文确认的核心事件与关键主体。
- **背景与意图研判**：分析事件背后的动因、各方意图或舆论导向。
- **影响与趋势判断**：明确给出判断结论（不可模棱两可），并标注置信度（高/中/低）。
- **后续关键观察点**：列出 2-3 个值得跟踪的具体信号。
"""
    try:
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[
                {"role": "system", "content": "你是一名严谨、结论明确的情报研判专家。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            timeout=45
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 智能研判失败: {e}"

def generate_deep_daily_report(news_list):
    if not news_list:
        return "⚠️ 数据库中没有新闻数据，无法生成内参。"

    context_lines = []
    for idx, item in enumerate(news_list[:30], 1):
        title = item.get("title", "无标题")
        summary = item.get("summary", "无摘要")
        source = item.get("source", "未知来源")
        pub = str(item.get("published_at", ""))[:16]
        ents = item.get("entities", "")
        if isinstance(ents, list):
            ent_str = ", ".join([e.get("text", "") for e in ents if isinstance(e, dict)])
        else:
            ent_str = str(ents)[:100]
        context_lines.append(f"{idx}. [{pub}] 来源:{source} | 标题:{title} | 摘要:{summary} | 实体:{ent_str}")

    context_text = "\n".join(context_lines)
    today_str = datetime.now().strftime("%Y年%m月%d日")

    prompt = f"""你是一名顶级开源情报（OSINT）与地缘战略首席分析师。请严格基于下面提供的 {len(context_lines)} 条真实情报库数据，撰写一份详尽的《国内政经与战略动态深度内参》（日期：{today_str}）。

【情报原始数据】
{context_text}

【写作硬性要求】
1. 禁止空泛套话，必须紧密引用上述具体新闻事实、来源和实体。
2. 必须给出明确判断，不能模棱两可，每条判断标注置信度（高/中/低）。
3. 必须按以下结构输出：

# 《国内政经与战略动态深度内参》（{today_str}）

## 一、核心研判与明确判断
- 列出 3-5 条最重要的明确判断。
- 格式：**判断X：……**（置信度：高/中/低）。**依据：**引用具体新闻事实与实体。

## 二、重点情报详细梳理（按政策/经济/科技/军事/社会板块）
- 将资讯归纳为 3-4 个主要动向。
- 每个动向下列出具体事件：时间、来源、核心事实、涉及实体、潜在意图。

## 三、多源对比与舆论倾向
- 对比不同信源/媒体的报道侧重差异、矛盾点或叙事倾向；若单一信源为主，明确指出验证缺口。

## 四、趋势推演与风险预警
- **短期（1-7天）：** 可能出现的具体动作或舆论升温点。
- **中期（1-3个月）：** 结构性趋势与连锁反应。
- 标明最大风险点及触发条件。

## 五、下一步关键观察指标
- 列出 4-6 个可验证的具体观察信号。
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
            timeout=90
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 深度内参生成失败: {e}"

def save_deep_report_to_history(report_text):
    if not base_url or not supabase_key:
        return "error: 未配置 Supabase"
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    topic = f"[每日内参] 国内政经与战略动态深度内参 {datetime.now().strftime('%Y-%m-%d')}"
    payload = {
        "topic": topic,
        "time": current_time,
        "summary": report_text
    }
    try:
        res = session.post(f"{base_url}/history", headers=HEADERS, json=payload, timeout=15)
        return "success" if res.status_code in [200, 201] else f"error: {res.text}"
    except Exception as e:
        return f"error: {e}"

def analyze_multi_source(topic: str, articles: list):
    if not articles:
        return "⚠️ 未找到足够的相关报道进行交叉验证。"

    prompt = f"你是一个高级开源情报（OSINT）分析师。我们正在对事件《{topic}》进行多源交叉验证。以下是来自不同媒体的报道标题：\n\n"
    for i, art in enumerate(articles[:5], 1):
        title = art.get('title', '无标题')
        prompt += f"{i}. 来源：{title.split(' - ')[-1]} | 标题：{title}\n"

    prompt += """
    请基于这些报道，输出一份专业的【多源情报研判报告】，要求包含以下三部分：
    1. **共识点**：这些媒体都确认了哪些核心事实？
    2. **分歧与细节差异**：各方在措辞、侧重点上有何不同？
    3. **信息战/舆论倾向研判**：结合媒体背景，预测其传达的潜在意图。
    """

    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[{"role": "system", "content": "你是一名资深的情报研判专家。"}, {"role": "user", "content": prompt}],
            temperature=0.2,
            timeout=45
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 大模型研判超时或失败: {e}"

def send_to_wecom(title_zh, title_en, url):
    if not wecom_webhook: return "未配置企业微信 Webhook"
    try:
        content = f"### 🚨 情报快讯\n> **标题：** {title_zh}\n> **原文：** {title_en}\n\n[点击阅读原文]({url})"
        payload = {"msgtype": "markdown", "markdown": {"content": content}}
        res = session.post(wecom_webhook, json=payload, timeout=10)
        if res.status_code == 200 and res.json().get("errcode") == 0: return "success"
        return "fail"
    except: return "fail"

def fetch_and_summarize(url: str):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"
    }
    real_url = url
    try:
        if "news.google.com" in url:
            res = session.get(url, headers=headers, timeout=10)
            match = re.search(r'data-n-au="([^"]+)"', res.text)
            if match: real_url = match.group(1)
    except: pass

    try:
        response = session.get(real_url, headers=headers, timeout=15)
        if response.status_code == 200:
            text = trafilatura.extract(response.text)
            if text and len(text) > 100: return text[:6000]
    except: pass

    try:
        jina_url = f"https://r.jina.ai/{real_url}"
        jina_res = session.get(jina_url, timeout=30)
        if jina_res.status_code == 200 and len(jina_res.text) > 100:
            return jina_res.text[:6000]
    except: pass

    return "PAYWALL_BLOCKED"

@st.cache_data(ttl=3600, show_spinner=False)
def translate_titles(titles_tuple):
    if not titles_tuple: return list(titles_tuple)
    prompt = "请将以下英文新闻标题或实体词翻译成中文。严格按行返回翻译结果，只输出纯文本。如果已经是中文，请原样返回。\n\n"
    for t in titles_tuple: prompt += f"{t}\n"
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[{"role": "system", "content": "你是一名专业的翻译。"}, {"role": "user", "content": prompt}],
            temperature=0.1
        )
        translated = [line.strip() for line in resp.choices[0].message.content.strip().split('\n') if line.strip()]
        return translated if len(translated) == len(titles_tuple) else list(titles_tuple)
    except: return list(titles_tuple)

def fetch_domestic_news_now():
    keyword = "中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会)"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(keyword)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    try:
        res = session.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        if res.status_code != 200:
            return []
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item")[:15]:
            title = item.findtext("title") or ""
            if not title or is_noise_title(title):
                continue
            pub_date = item.findtext("pubDate")
            try:
                formatted_time = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d %H:%M")
            except:
                formatted_time = pub_date or datetime.now().strftime("%Y-%m-%d %H:%M")
            articles.append({
                "title": title,
                "content": title,
                "summary": "",
                "source": "国内综合资讯",
                "url": item.findtext("link") or "",
                "published_at": formatted_time
            })
        return articles
    except Exception as e:
        print(f"抓取国内资讯失败: {e}")
        return []

# 【核心修改】搜索结果：保留原文，并配智能研判
def render_ai_news(data, show_similarity=False):
    if not data:
        st.warning("⚠️ 数据库中未检索到情报。")
        return
    for idx, item in enumerate(data):
        with st.container(border=True):
            raw_title = item.get("title", "无标题")
            raw_content = item.get("content", "")
            source = item.get("source", "未知")
            pub_time = str(item.get("published_at", ""))[:16]

            # 展示原文标题
            st.subheader(f"📰 {raw_title}")

            sim_text = f" | 🎯 匹配度: {item['similarity']*100:.1f}%" if show_similarity and "similarity" in item else ""
            st.caption(f"🏢 来源：{source} | 🕒 时间：{pub_time}{sim_text}")

            # 展示原文内容
            if raw_content and raw_content != raw_title:
                st.markdown(f"**原文内容：** {raw_content[:400]}...")
            else:
                st.markdown(f"**原文摘要：** {raw_title}")

            # 如果数据库已有预存摘要，也可展示
            if item.get("summary"):
                st.info(f"🤖 **库内洞察:** {item['summary']}")

            # 实体标签
            if item.get("entities"):
                try:
                    ents = item["entities"] if isinstance(item["entities"], list) else json.loads(item["entities"])
                    if ents:
                        tags_html = "".join([f'<span style="background-color:#e2e8f0; color:#475569; padding:2px 8px; border-radius:12px; font-size:0.8em; margin-right:5px; display:inline-block; margin-top:5px;">{e["text"]} ({e["label"]})</span>' for e in ents])
                        st.markdown(tags_html, unsafe_allow_html=True)
                except: pass

            # 操作按钮区
            c1, c2, c3 = st.columns([1, 1, 1])
            with c1:
                if item.get("url"):
                    st.link_button("🔗 阅读原文", item["url"], use_container_width=True)

            assess_key = f"assess_{hash(raw_title + str(idx))}"
            with c2:
                if st.button("🧠 智能研判（原文）", key=f"btn_assess_{hash(raw_title + str(idx))}", use_container_width=True, type="primary"):
                    with st.spinner("正在基于原文进行智能研判..."):
                        # 尝试抓取全文，如果被墙则用原文标题/摘要研判
                        full_text = fetch_and_summarize(item.get("url", ""))
                        analysis_input = raw_content
                        if full_text and full_text != "PAYWALL_BLOCKED":
                            analysis_input = full_text[:2500]
                        st.session_state[assess_key] = generate_smart_assessment(raw_title, analysis_input, source)

            with c3:
                btn_key_cross = f"cross_{hash(raw_title + str(idx))}"
                if st.button("🕵️‍♂️ 多源交叉验证", key=btn_key_cross, use_container_width=True):
                    with st.spinner("正在检索多源报道并比对..."):
                        try:
                            clean_topic = re.sub(r'[^\w\s]', '', raw_title.split(" - ")[0])
                            res = session.get(f"https://news.google.com/rss/search?q={urllib.parse.quote(clean_topic)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans", timeout=15)
                            if res.status_code == 200:
                                root = ET.fromstring(res.content)
                                related = [{"title": i.findtext("title")} for i in root.findall(".//item")[:5]]
                                st.session_state[btn_key_cross] = analyze_multi_source(clean_topic, related)
                            else:
                                st.session_state[btn_key_cross] = "⚠️ 检索报道失败。"
                        except Exception as e:
                            st.session_state[btn_key_cross] = f"❌ 异常: {e}"

            # 展示智能研判结果
            if assess_key in st.session_state:
                with st.container(border=True):
                    st.markdown(st.session_state[assess_key])

            # 展示多源交叉验证结果
            if btn_key_cross in st.session_state:
                with st.container(border=True):
                    st.markdown("### 📊 多源情报交叉验证报告")
                    st.markdown(st.session_state[btn_key_cross])

# ================= 4. 主页面 =================
st.title("🌍 全球政军情报指挥中心")
st.write("后台每日自动抓取、AI 研判并写入云端；支持原文展示、智能研判、历史搜索与全球媒体实时检索。")

tab1, tab2, tab3, tab4, tab5 = st.tabs(["📊 情报大屏", "🎯 重点追踪", "🌐 实时检索", "🛰️ AI 语义检索", "💬 AI 情报参谋"])

# ---------- Tab 1：情报大屏 ----------
with tab1:
    st.subheader("📈 情报态势感知大屏")

    try:
        res = session.get(f"{base_url}/news?select=*&order=published_at.desc&limit=100", headers=HEADERS, timeout=10)
        all_data = res.json() if res.status_code == 200 else []
    except:
        all_data = []

    if not all_data:
        st.info("暂无数据，请先在后台抓取新闻。")
    else:
        df_all = pd.DataFrame(all_data)

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("总情报数", len(df_all))
        col2.metric("涉及信源", df_all['source'].nunique() if 'source' in df_all else 0)

        all_entities = []
        for e in df_all['entities'].dropna():
            try:
                ents = e if isinstance(e, list) else json.loads(e)
                all_entities.extend([item['text'] for item in ents if item['label'] in ['LOC', 'ORG', 'PERSON']])
            except: pass
        top_entity = pd.Series(all_entities).value_counts().index[0] if all_entities else "无"
        top_entity_zh = translate_titles((top_entity,))[0] if top_entity != "无" else "无"
        col3.metric("当前热点实体", top_entity_zh)

        today = datetime.now().strftime("%Y-%m-%d")
        today_count = len(df_all[df_all['published_at'].astype(str).str.contains(today, na=False)]) if 'published_at' in df_all else 0
        col4.metric("今日新增", today_count)

        st.divider()

        c_left, c_right = st.columns(2)
        with c_left:
            st.markdown("**📊 情报趋势变化**")
            if 'published_at' in df_all:
                df_trend = df_all.copy()
                df_trend['date'] = pd.to_datetime(df_trend['published_at'], errors='coerce').dt.date
                trend_data = df_trend.groupby('date').size().reset_index(name='数量')
                fig_line = px.area(trend_data, x='date', y='数量', color_discrete_sequence=['#3b82f6'])
                fig_line.update_traces(hovertemplate="日期: %{x}<br>情报数: %{y}<extra></extra>")
                fig_line.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=250, xaxis_title="日期", yaxis_title="情报数量")
                st.plotly_chart(fig_line, use_container_width=True)

        with c_right:
            st.markdown("**📡 信源分布占比**")
            if 'source' in df_all:
                source_data = df_all['source'].value_counts().head(5).reset_index()
                source_data.columns = ['信源', '数量']
                fig_pie = px.pie(source_data, names='信源', values='数量', hole=0.4)
                fig_pie.update_traces(hovertemplate="信源: %{label}<br>数量: %{value}<extra></extra>")
                fig_pie.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=250, legend_title="信源")
                st.plotly_chart(fig_pie, use_container_width=True)

        st.divider()

        st.markdown("**🔥 高频热词（机构/地点/人物）**")
        if all_entities:
            entity_counts = pd.Series(all_entities).value_counts().head(10).reset_index()
            entity_counts.columns = ['实体', '出现次数']
            raw_ents = entity_counts['实体'].tolist()
            trans_ents = translate_titles(tuple(raw_ents))
            entity_counts['实体'] = trans_ents

            fig_bar = px.bar(entity_counts, x='实体', y='出现次数', color='出现次数', color_continuous_scale='Blues')
            fig_bar.update_traces(hovertemplate="<b>%{x}</b><br>出现次数: %{y}<extra></extra>")
            fig_bar.update_layout(
                margin=dict(l=0, r=0, t=10, b=0),
                height=300,
                xaxis_title="实体热词",
                yaxis_title="提及次数",
                coloraxis_colorbar=dict(title="次数")
            )
            st.plotly_chart(fig_bar, use_container_width=True)
        else:
            st.info("暂未提取到实体数据。")

        st.divider()
        st.subheader("📄 最新情报内参")

        tab_in, tab_fl = st.tabs(["📄 每日深度内参", "⚡ 国内快讯"])

        with tab_in:
            st.info("当前每日内参由最新情报库动态生成；历史归档已移至左侧边栏。")
            col_btn1, col_btn2 = st.columns([1, 1])
            with col_btn1:
                if st.button("🧠 生成/更新今日深度内参（含详细判断）", type="primary", use_container_width=True):
                    with st.spinner("AI 正在结合最新情报撰写深度内参，约需 20-40 秒..."):
                        st.session_state["deep_report"] = generate_deep_daily_report(all_data)
            with col_btn2:
                if "deep_report" in st.session_state and st.session_state["deep_report"]:
                    if st.button("📥 保存最新内参到侧边栏历史库", use_container_width=True):
                        with st.spinner("保存中..."):
                            save_res = save_deep_report_to_history(st.session_state["deep_report"])
                            if save_res == "success":
                                st.success("✅ 已保存到侧边栏历史归档！")
                                time.sleep(1)
                                st.rerun()
                            else:
                                st.error(f"❌ 保存失败: {save_res}")

            if "deep_report" in st.session_state and st.session_state["deep_report"]:
                with st.container(border=True):
                    st.markdown(st.session_state["deep_report"])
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
                    with st.spinner("正在抓取国内政策/经济/科技/军事/社会最新资讯..."):
                        st.session_state["domestic_live_data"] = fetch_domestic_news_now()
            with col_dom2:
                if "domestic_live_data" in st.session_state:
                    if st.button("🗑️ 清除临时抓取", use_container_width=True):
                        del st.session_state["domestic_live_data"]
                        st.rerun()

            st.caption("聚焦国内政策、经济、科技、军事、外交、社会动态，已自动过滤体育与娱乐噪声。")

            if "domestic_live_data" in st.session_state and st.session_state["domestic_live_data"]:
                live_list = st.session_state["domestic_live_data"]
                st.success(f"已实时获取 {len(live_list)} 条国内最新快讯：")
                for idx, item in enumerate(live_list):
                    with st.container(border=True):
                        title = item.get("title", "")
                        st.subheader(f"⚡ {title}")
                        st.caption(f"🏢 {item.get('source', '国内综合资讯')} | 🕒 {str(item.get('published_at', ''))[:16]}")

                        assess_key = f"dom_assess_{idx}"
                        c_a, c_b, c_c = st.columns([1, 1, 1])
                        with c_a:
                            if item.get("url"):
                                st.link_button("🔗 阅读原文", item["url"], use_container_width=True)
                        with c_b:
                            if st.button("🧠 智能研判", key=f"live_ai_{idx}", use_container_width=True):
                                with st.spinner("AI 正在研判..."):
                                    st.session_state[assess_key] = generate_smart_assessment(title, title, item.get("source", ""))
                        with c_c:
                            if st.button("📱 推送到微信", key=f"live_push_{idx}", use_container_width=True):
                                res_push = send_to_wecom(title, title, item.get("url", ""))
                                if res_push == "success":
                                    st.success("✅ 已推送！")
                                else:
                                    st.error("❌ 推送失败，请检查 WECOM_WEBHOOK。")

                        if assess_key in st.session_state:
                            st.markdown(st.session_state[assess_key])
            else:
                domestic_news = [item for item in all_data if is_domestic_info(item)]
                if domestic_news:
                    for item in domestic_news[:8]:
                        with st.container(border=True):
                            st.subheader(f"⚡ {item.get('title', '无标题')}")
                            if item.get('summary'):
                                st.markdown(f"**AI 洞察：** {item['summary']}")
                            else:
                                st.markdown(f"{str(item.get('content', ''))[:200]}...")
                            st.caption(f"🏢 {item.get('source', '国内综合资讯')} | 🕒 {str(item.get('published_at', ''))[:16]}")
                            if item.get("url"):
                                st.link_button("🔗 阅读原文", item["url"])
                else:
                    st.info("数据库里暂无国内快讯，请点击上方【🔄 立即抓取最新国内快讯】按钮。")

# ---------- Tab 2：重点人物、国内议题与全球核心赛道追踪（原文 + 智能研判） ----------
with tab2:
    st.subheader("🎯 重点人物、国内议题与全球核心赛道追踪")
    st.caption("结果保留搜索原文，点击【🧠 智能研判】即可基于原文生成判断分析。")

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
        with st.container(border=True):
            c_title, c_btn = st.columns([3, 1])
            with c_title:
                st.subheader(title)
            with c_btn:
                if st.button("🔄 获取最新情报", key=f"btn_{title}", use_container_width=True):
                    with st.spinner("抓取中..."):
                        if is_cn:
                            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
                        else:
                            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
                        res = session.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                        if res.status_code == 200:
                            root = ET.fromstring(res.content)
                            articles = [
                                {
                                    "title": i.findtext("title"),
                                    "url": i.findtext("link"),
                                    "seendate": i.findtext("pubDate")
                                }
                                for i in root.findall(".//item")[:10]
                                if not is_noise_title(i.findtext("title") or "")
                            ]
                            st.session_state[f"track_{title}"] = articles
                        else:
                            st.session_state[f"track_{title}"] = []

            if f"track_{title}" in st.session_state:
                arts = st.session_state[f"track_{title}"]
                if not arts:
                    st.info("暂无相关最新情报。")
                else:
                    for idx, art in enumerate(arts):
                        raw_title = art.get("title", "")
                        with st.container(border=True):
                            st.markdown(f"**📰 原文标题：** {raw_title}")
                            st.caption(f"🕒 {art.get('seendate', '')}")

                            c_a, c_b = st.columns([1, 1])
                            with c_a:
                                if art.get("url"):
                                    st.link_button("🔗 阅读原文", art["url"], use_container_width=True)
                            assess_key = f"track_assess_{title}_{idx}"
                            with c_b:
                                if st.button("🧠 智能研判", key=f"track_ai_{title}_{idx}", use_container_width=True, type="primary"):
                                    with st.spinner("正在基于原文生成智能研判..."):
                                        full_text = fetch_and_summarize(art.get("url", ""))
                                        analysis_input = raw_title if (not full_text or full_text == "PAYWALL_BLOCKED") else full_text[:2500]
                                        st.session_state[assess_key] = generate_smart_assessment(raw_title, analysis_input, title)

                            if assess_key in st.session_state:
                                with st.container(border=True):
                                    st.markdown(st.session_state[assess_key])

# ---------- Tab 3：实时检索（原文 + 智能研判） ----------
with tab3:
    st.subheader("🌐 国内/全球实时检索（保留原文 + 智能研判）")
    gdelt_keyword = st.text_input("🔍 检索关键词", "中国 经济 OR 科技 OR 政策")
    if st.button("🚀 开始抓取", type="primary", use_container_width=True):
        with st.spinner("请求中..."):
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(gdelt_keyword)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
            res = session.get(url, timeout=15)
            if res.status_code == 200:
                root = ET.fromstring(res.content)
                st.session_state["search_data"] = [
                    {"title": i.findtext("title"), "url": i.findtext("link"), "seendate": i.findtext("pubDate")}
                    for i in root.findall(".//item")[:15]
                    if not is_noise_title(i.findtext("title") or "")
                ]

    if "search_data" in st.session_state:
        for idx, art in enumerate(st.session_state["search_data"]):
            raw_title = art.get("title", "")
            with st.container(border=True):
                st.markdown(f"**📰 原文标题：** {raw_title}")
                st.caption(f"🕒 {art.get('seendate', '')}")

                c_a, c_b = st.columns([1, 1])
                with c_a:
                    if art.get("url"):
                        st.link_button("🔗 阅读原文", art["url"], use_container_width=True)
                assess_key = f"search_assess_{idx}"
                with c_b:
                    if st.button("🧠 智能研判", key=f"search_ai_{idx}", use_container_width=True, type="primary"):
                        with st.spinner("正在基于原文生成智能研判..."):
                            full_text = fetch_and_summarize(art.get("url", ""))
                            analysis_input = raw_title if (not full_text or full_text == "PAYWALL_BLOCKED") else full_text[:2500]
                            st.session_state[assess_key] = generate_smart_assessment(raw_title, analysis_input, "实时检索")

                if assess_key in st.session_state:
                    with st.container(border=True):
                        st.markdown(st.session_state[assess_key])

# ---------- Tab 4：语义检索（原文 + 智能研判） ----------
with tab4:
    st.subheader("🛰️ AI 语义深度搜索 (基于 pgvector)")
    search_mode = st.radio("搜索模式", ["全文关键词匹配", "AI 语义深度搜索"], horizontal=True)
    query_text = st.text_input("输入检索词", placeholder="例如：国内经济政策、芯片、海军")

    if st.button("🚀 开始搜索", type="primary"):
        if not query_text.strip():
            st.warning("请输入检索词")
        else:
            if not base_url: st.error("未配置 Supabase。")
            else:
                if search_mode == "全文关键词匹配":
                    try:
                        res = session.get(f"{base_url}/news?or=(title.ilike.*{query_text}*,content.ilike.*{query_text}*)&limit=20", headers=HEADERS)
                        if res.status_code == 200:
                            data = res.json()
                            if not data: st.warning("⚠️ 全文匹配不到该词。")
                            else: render_ai_news(data, show_similarity=False)
                    except: pass
                else:
                    model = get_embedding_model()
                    if not model: st.error("模型加载失败。")
                    else:
                        with st.spinner("AI 计算相似度..."):
                            try:
                                embedding = list(model.embed([query_text]))[0].tolist()
                                rpc_payload = {"query_embedding": embedding, "match_threshold": 0.2, "match_count": 20}
                                res = session.post(f"{base_url}/rpc/match_news", headers=HEADERS, json=rpc_payload)
                                if res.status_code == 200:
                                    data = res.json()
                                    if not data: st.warning("⚠️ 数据库无相关数据。")
                                    else: render_ai_news(data, show_similarity=True)
                            except: pass

# ---------- Tab 5：AI 参谋 ----------
with tab5:
    st.subheader("💬 AI 情报参谋 (RAG)")
    st.write("直接向我提问，我会基于你数据库里的最新情报为您分析推演。")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    if prompt := st.chat_input("例如：最近国内有哪些重要政策和经济动向？"):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("正在检索情报库并生成研判..."):
                model = get_embedding_model()
                if not model:
                    st.error("模型未加载")
                    response_text = "系统错误，模型未加载。"
                else:
                    embedding = list(model.embed([prompt]))[0].tolist()
                    rpc_payload = {"query_embedding": embedding, "match_threshold": 0.2, "match_count": 5}
                    res = session.post(f"{base_url}/rpc/match_news", headers=HEADERS, json=rpc_payload)

                    context = ""
                    if res.status_code == 200 and res.json():
                        for item in res.json():
                            context += f"标题：{item['title']}\n摘要：{item.get('summary', '无')}\n来源：{item['source']}\n时间：{item['published_at']}\n---\n"

                    if not context:
                        response_text = "抱歉，情报库中暂未检索到相关信息，建议先去抓取最新数据。"
                        st.markdown(response_text)
                    else:
                        client = get_ai_client()
                        sys_prompt = "你是一名资深政经与军政情报分析师。请严格基于提供的参考情报回答用户问题。如果参考情报中无相关信息，请直接说明。"
                        user_prompt = f"用户问题：{prompt}\n\n参考资料：\n{context}\n\n请给出专业的分析研判："

                        try:
                            stream = client.chat.completions.create(
                                model=get_model_name(),
                                messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                                stream=True,
                                temperature=0.3
                            )
                            def stream_generator():
                                for chunk in stream:
                                    if chunk.choices[0].delta.content:
                                        yield chunk.choices[0].delta.content

                            response_text = st.write_stream(stream_generator())
                        except Exception as e:
                            response_text = f"生成失败: {e}"
                            st.markdown(response_text)

        st.session_state.messages.append({"role": "assistant", "content": response_text})
