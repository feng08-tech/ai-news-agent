import streamlit as st
import os
import pandas as pd
import requests
import time
import xml.etree.ElementTree as ET
import urllib.parse
import trafilatura
import altair as alt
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

# 处理 URL，兼容 REST API
clean_url = raw_url.rstrip('/')
if clean_url.startswith("http"):
    domain = clean_url.replace("https://", "").replace("http://", "").split("/")[0]
    base_url = f"https://{domain}/rest/v1"
else:
    domain = clean_url
    base_url = f"https://{domain}/rest/v1" if domain else ""

# 构造 REST API 请求头
HEADERS = {
    "apikey": supabase_key,
    "Authorization": f"Bearer {supabase_key}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}

# 多语言向量模型
@st.cache_resource(show_spinner=False)
def get_embedding_model():
    try:
        return TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    except Exception as e:
        print(f"模型加载失败: {e}")
        return None

session = requests.Session()
retries = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
session.mount('https://', HTTPAdapter(max_retries=retries))

st.title("🌍 全球政军情报指挥中心")
st.write("后台每日自动抓取、AI 研判并写入云端；支持读取展示、历史搜索与全球媒体实时检索。")

with st.sidebar:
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
    if st.button("🚪 退出登录", use_container_width=True):
        st.session_state.logged_in = False
        st.rerun()

# ================= 2. 核心功能函数 =================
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
            temperature=0.3
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ AI 分析失败，请检查 API 配置。错误: {e}"

# 【新增】多源交叉验证函数 (增强容错)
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
    3. **信息战倾向研判**：结合媒体背景，预测其传达的潜在政治/战略意图。
    """
    
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[{"role": "system", "content": "你是一名资深的情报研判专家。"}, {"role": "user", "content": prompt}],
            temperature=0.2,
            timeout=30
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"⚠️ 大模型研判超时或失败: {e}"

def send_to_wecom(title_zh, title_en, url):
    if not wecom_webhook: return "未配置企业微信 Webhook"
    try:
        content = f"### 🚨 外媒快讯\n> **中文：** {title_zh}\n> **英文：** {title_en}\n\n[点击阅读原文]({url})"
        payload = {"msgtype": "markdown", "markdown": {"content": content}}
        res = session.post(wecom_webhook, json=payload, timeout=10)
        if res.status_code == 200 and res.json().get("errcode") == 0: return "success"
        return "fail"
    except: return "fail"

@st.cache_data(ttl=3600, show_spinner=False)
def analyze_sentiment(titles_tuple):
    if not titles_tuple: return ["中立"] * len(titles_tuple)
    prompt = "请分析以下英文新闻标题的情绪倾向（积极、消极、中立）。严格按行返回，只输出这三个词之一。\n\n"
    for t in titles_tuple: prompt += f"{t}\n"
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model=get_model_name(),
            messages=[{"role": "system", "content": "你是一名金融分析师。"}, {"role": "user", "content": prompt}],
            temperature=0.1
        )
        sentiments = [line.strip() for line in resp.choices[0].message.content.strip().split('\n') if line.strip()]
        valid = []
        for s in sentiments:
            if "积极" in s: valid.append("积极")
            elif "消极" in s: valid.append("消极")
            else: valid.append("中立")
        return valid if len(valid) == len(titles_tuple) else ["中立"] * len(titles_tuple)
    except: return ["中立"] * len(titles_tuple)

def fetch_and_summarize(url: str):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5"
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

def save_to_history(topic: str, original_time: str, summary: str, url: str):
    if not base_url or not supabase_key: return "error: 未配置 Supabase"
    try:
        check_res = session.get(f"{base_url}/history?select=topic&limit=100", headers=HEADERS)
        if check_res.status_code == 200:
            existing_topics = [item['topic'] for item in check_res.json()]
            if topic in existing_topics: return "exists"
    except: pass
        
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    payload = {
        "topic": f"[快讯] {topic}",
        "time": current_time,
        "summary": f"**外媒发布时间：** {original_time}\n\n{summary}\n\n🔗 **原文链接:** {url}" if summary else f"**外媒发布时间：** {original_time}\n\n🔗 **原文链接:** {url}"
    }
    try:
        res = session.post(f"{base_url}/history", headers=HEADERS, json=payload)
        return "success" if res.status_code in [200, 201] else f"error: {res.text}"
    except Exception as e: return f"error: {e}"

@st.cache_data(ttl=3600, show_spinner=False)
def translate_titles(titles_tuple):
    if not titles_tuple: return list(titles_tuple)
    prompt = "请将以下英文新闻标题翻译成中文。严格按行返回翻译结果，只输出纯文本。\n\n"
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

def fetch_google_news(keyword: str, max_records: int = 20):
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(keyword)}&hl=en-US&gl=US&ceid=US:en"
    try:
        res = session.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        # 【核心修复】双重校验，防止解析非 XML 内容崩溃
        if res.status_code != 200:
            return []
        text_content = res.text.strip()
        if not text_content.startswith("<?xml") and "<rss" not in text_content[:100]:
            print(f"Google News 返回了非 XML 内容，跳过解析。")
            return []
            
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item"):
            pub_date = item.findtext("pubDate")
            try: formatted_time = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d %H:%M")
            except: formatted_time = pub_date
            articles.append({"title": item.findtext("title"), "url": item.findtext("link"), "seendate": formatted_time})
        return articles[:max_records]
    except Exception as e: 
        print(f"Google News 解析失败: {e}")
        return []

def render_news_cards(result, tab_prefix=""):
    if isinstance(result, dict) and "error" in result:
        st.error(result["error"]); return
    if not result:
        st.info("没有找到相关新闻。"); return
        
    st.success(f"共获取到 {len(result)} 条最新报道！")
    raw_titles = [art.get("title", "") for art in result]
    
    with st.spinner("AI 翻译中..."):
        translated_titles = translate_titles(tuple(raw_titles))
        
    with st.container(border=True):
        col_chart_title, col_chart_btn = st.columns([3, 1])
        with col_chart_title: st.markdown("### 📊 媒体情绪倾向趋势分析")
        with col_chart_btn:
            if st.button("🧠 生成情绪看板", key=f"sentiment_{tab_prefix}", use_container_width=True):
                with st.spinner("AI 扫描中..."):
                    st.session_state[f"sentiments_{tab_prefix}"] = analyze_sentiment(tuple(raw_titles))
        
        if f"sentiments_{tab_prefix}" in st.session_state:
            sentiments = st.session_state[f"sentiments_{tab_prefix}"]
            df_chart = pd.DataFrame({"情绪": sentiments, "数量": 1}).groupby("情绪").count().reset_index()
            chart = alt.Chart(df_chart).mark_bar().encode(
                x=alt.X('情绪', sort=['积极', '中立', '消极'], axis=alt.Axis(labelAngle=0)),
                y='数量',
                color=alt.Color('情绪', scale=alt.Scale(domain=['积极', '中立', '消极'], range=['#28a745', '#ffc107', '#dc3545'])),
            ).properties(height=250)
            st.altair_chart(chart, use_container_width=True)
        else:
            st.info("点击右侧按钮生成情绪看板。")

    st.divider()

    for i, art in enumerate(result):
        title_zh = translated_titles[i] if i < len(translated_titles) else "翻译失败"
        title_en = art.get("title", "无标题")
        url = art.get("url", "")
        time_str = art.get("seendate", "")
        
        with st.expander(f"🕒 {time_str} | {title_zh}"):
            st.write(f"**英文原标：** {title_en}")
            
            col1, col2, col3, col4 = st.columns([1, 1, 1, 1])
            with col1: st.link_button("🔗 阅读原文", url, use_container_width=True)
            
            with col2:
                btn_key_full = f"full_{tab_prefix}_{i}_{hash(url)}"
                if f"summarized_{btn_key_full}" not in st.session_state:
                    if st.button("📄 全文总结", key=btn_key_full, use_container_width=True):
                        with st.spinner("总结中..."):
                            raw = fetch_and_summarize(url)
                            if raw == "PAYWALL_BLOCKED":
                                st.session_state[f"summarized_{btn_key_full}"] = analyze_text(
                                    f"以下是来自顶级外媒的新闻标题（因付费墙无法抓取全文）：\n'{title_en}'\n\n请作为一名情报分析师，根据该标题，结合你已有的知识库，推测并输出这段新闻的背景、核心事实以及可能造成的影响。"
                                )
                            elif raw:
                                st.session_state[f"summarized_{btn_key_full}"] = analyze_text(f"请阅读并总结核心事实：\n{raw}")
                            else:
                                st.session_state[f"summarized_{btn_key_full}"] = "⚠️ 网络异常，暂时无法获取内容。"
            
            with col3:
                btn_key_save = f"save_{tab_prefix}_{i}_{hash(url)}"
                if st.button("📥 存入情报库", key=btn_key_save, use_container_width=True):
                    saved_summary = st.session_state.get(f"summarized_{btn_key_full}", "")
                    with st.spinner("写入中..."):
                        save_res = save_to_history(f"{title_zh} | {title_en}", time_str, saved_summary, url)
                        if save_res == "success": st.success("✅ 已存入情报库！"); time.sleep(1); st.rerun()
                        elif save_res == "exists": st.warning("⚠️ 已在库中。")
                        else: st.error(f"❌ 失败: {save_res}")
            
            with col4:
                btn_key_push = f"push_{tab_prefix}_{i}_{hash(url)}"
                if st.button("📱 推送到微信", key=btn_key_push, use_container_width=True):
                    with st.spinner("发送中..."):
                        push_res = send_to_wecom(title_zh, title_en, url)
                        if push_res == "success": st.success("✅ 已推送到企业微信！")
                        elif push_res == "未配置企业微信 Webhook": st.error("❌ 请先在 Secrets 配置 WECOM_WEBHOOK。")
                        else: st.error("❌ 推送失败，请检查网络或配置。")

            if f"summarized_{btn_key_full}" in st.session_state:
                st.info(st.session_state[f"summarized_{btn_key_full}"])

def render_ai_news(data, show_similarity=False):
    if not data:
        st.warning("⚠️ 数据库中未检索到任何情报。请确认 GitHub Actions 是否成功抓取并写入了 news 表。"); 
        return
    for item in data:
        with st.container(border=True):
            title_en = item.get("title", "无标题")
            title_zh = translate_titles((title_en,))[0] 
            
            st.subheader(title_zh)
            st.caption(f"英文原标：{title_en}")
            
            sim_text = f" | 🎯 匹配度: {item['similarity']*100:.1f}%" if show_similarity and "similarity" in item else ""
            st.caption(f"🏢 {item.get('source', '未知')} | 🕒 {str(item.get('published_at', ''))[:16]}{sim_text}")
            
            st.write(f"{item.get('content', '')[:250]}...")
            
            if item.get("summary"):
                st.info(f"🤖 **AI 洞察:** {item['summary']}")
                
            if item.get("entities"):
                try:
                    ents = item["entities"] if isinstance(item["entities"], list) else json.loads(item["entities"])
                    if ents:
                        tags_html = "".join([f'<span style="background-color:#e2e8f0; color:#475569; padding:2px 8px; border-radius:12px; font-size:0.8em; margin-right:5px; display:inline-block; margin-top:5px;">{e["text"]} ({e["label"]})</span>' for e in ents])
                        st.markdown(tags_html, unsafe_allow_html=True)
                except: pass
            
            c1, c2 = st.columns([1, 1])
            with c1:
                if item.get("url"):
                    st.link_button("🔗 阅读原文", item["url"], use_container_width=True)
            with c2:
                btn_key_cross = f"cross_{hash(item.get('title', ''))}"
                if st.button("🕵️‍♂️ 多源交叉验证", key=btn_key_cross, use_container_width=True, type="primary"):
                    # 【核心修复】把多源验证的过程完全包裹在 Try 里面，防止页面崩溃
                    with st.spinner("正在检索全球各大媒体并比对..."):
                        try:
                            clean_topic = re.sub(r'[^\w\s]', '', item.get("title", "").split(" - ")[0])
                            related_news = fetch_google_news(clean_topic, max_records=5)
                            
                            if related_news and len(related_news) > 0:
                                result = analyze_multi_source(clean_topic, related_news)
                                st.session_state[btn_key_cross] = result
                            else:
                                st.session_state[btn_key_cross] = "⚠️ 没有找到其他媒体对此事件的报道（可能太偏门或网络请求被拦截）。"
                        except Exception as e:
                            st.session_state[btn_key_cross] = f"❌ 验证过程发生异常: {e}"

            if btn_key_cross in st.session_state:
                with st.container(border=True):
                    st.markdown("### 📊 多源情报交叉验证报告")
                    st.markdown(st.session_state[btn_key_cross])

# ================= 3. 侧边栏 =================
with st.sidebar:
    st.header("🔍 手动搜索（历史库）")
    keyword = st.text_input("输入历史库关键词", placeholder="例如：台海、俄乌")
    st.divider()
    st.header("☁️ 历史情报库")
    history_data = []
    
    if not base_url or not supabase_key:
        st.warning("未配置 Supabase，无法读取历史库。")
    else:
        try:
            res = session.get(f"{base_url}/history?select=*&order=time.desc", headers=HEADERS, timeout=10)
            if res.status_code == 200: 
                history_data = res.json()
        except Exception as e: st.error(f"网络错误: {e}")

    if not history_data and base_url and supabase_key: 
        st.info("暂无历史记录。")
    elif history_data:
        for item in history_data:
            topic_str = str(item.get('topic', '无标题'))
            short_title = topic_str[:20] + "..." if len(topic_str) > 20 else topic_str
            with st.expander(f"🕒 {item.get('time', '未知')} | {short_title}"):
                st.markdown(f"**完整标题:** {topic_str}")
                st.markdown(str(item.get("summary") or "无内容")[:500] + "...")
                if st.button("🗑️ 删除", key=f"del_{item.get('id')}"):
                    try:
                        session.delete(f"{base_url}/history?id=eq.{item.get('id')}", headers=HEADERS)
                        st.rerun()
                    except Exception as e:
                        st.error(f"删除失败: {e}")

# ================= 4. 页面主体 =================
tab1, tab2, tab3, tab4 = st.tabs(["📊 情报指挥中心", "🎯 重点追踪 (你的关注)", "🌐 全球媒体实时搜索", "🛰️ AI 军政内参检索"])

with tab1:
    if history_data:
        c1, c2, c3 = st.columns(3)
        c1.metric("情报总数", f"{len(history_data)} 份")
        c2.metric("最新时间", history_data[0].get('time', '未知'))
        c3.metric("系统状态", "🟢 实时更新中")
    
    if keyword:
        matched = [item for item in history_data if keyword.lower() in str(item.get("topic") or "").lower() or keyword.lower() in str(item.get("summary") or "").lower()]
        for item in matched:
            with st.container(border=True):
                st.subheader(f"📌 {item.get('topic')}")
                st.markdown(str(item.get('summary'))[:1000])
    else:
        if history_data:
            tab_in, tab_fl = st.tabs(["📄 每日内参", "⚡ 外媒快讯"])
            with tab_in:
                internals = [i for i in history_data if not str(i.get('topic')).startswith("[快讯]")]
                if internals:
                    with st.container(border=True): st.markdown(str(internals[0].get("summary")))
            with tab_fl:
                flashes = [i for i in history_data if str(i.get('topic')).startswith("[快讯]")]
                for item in flashes:
                    with st.container(border=True):
                        st.subheader(f"⚡ {item.get('topic').replace('[快讯] ', '')}")
                        st.markdown(str(item.get('summary'))[:1500])

with tab2:
    st.subheader("🎯 重点人物与议题追踪")
    targets = {
        "🇺🇸 特朗普": "\"Donald Trump\" OR \"President Trump\" OR \"White House\"",
        "🇷🇺 普京": "\"Vladimir Putin\" OR \"President Putin\" OR Kremlin",
        "🇺🇸 黄仁勋": "\"Jensen Huang\" OR \"Nvidia CEO\"",
        "🚀 马斯克": "\"Elon Musk\" OR Tesla OR SpaceX",
        "🇪🇺 欧盟动态": "(EU OR \"European Union\") AND (policy OR summit OR regulation)",
        "💻 AI算力": "\"AI computing\" OR \"AI chips\" OR semiconductor OR \"artificial intelligence\"",
        "📈 全球经济": "economy OR inflation OR \"interest rate\" OR GDP OR recession"
    }
    for title, query in targets.items():
        with st.container(border=True):
            c_title, c_btn = st.columns([3, 1])
            with c_title: st.subheader(title)
            with c_btn:
                if st.button("🔄 获取最新情报", key=f"btn_{title}", use_container_width=True):
                    with st.spinner(f"抓取中..."):
                        st.session_state[f"track_{title}"] = fetch_google_news(query, 15)
                        if f"sentiments_{title}" in st.session_state: del st.session_state[f"sentiments_{title}"]
            if f"track_{title}" in st.session_state:
                render_news_cards(st.session_state[f"track_{title}"], tab_prefix=title)

with tab3:
    st.subheader("🌐 全球媒体实时检索")
    gdelt_keyword = st.text_input("🔍 新闻关键词", "AI OR technology")
    if st.button("🚀 开始抓取", type="primary", use_container_width=True):
        with st.spinner("请求中..."):
            st.session_state["search_data"] = fetch_google_news(gdelt_keyword, 20)
            if "sentiments_search" in st.session_state: del st.session_state["sentiments_search"]
    if "search_data" in st.session_state:
        render_news_cards(st.session_state["search_data"], tab_prefix="search")

with tab4:
    st.subheader("🛰️ AI 语义深度搜索 (基于 pgvector)")
    st.write("这里的数据来自我们最新打造的高质量新闻抓取管道，支持**语义级搜索**、**AI 智能摘要**和**实体标签提取**。")
    
    search_mode = st.radio("搜索模式", ["全文关键词匹配", "AI 语义深度搜索"], horizontal=True)
    query_text = st.text_input("输入检索词", placeholder="例如：俄罗斯在远东的军事调动、无人机、海军")
    
    if st.button("🚀 开始搜索", type="primary"):
        if not query_text.strip():
            st.warning("请输入检索词")
        else:
            if not base_url:
                st.error("未配置 Supabase，无法查询 news 表。")
            else:
                if search_mode == "全文关键词匹配":
                    try:
                        res = session.get(f"{base_url}/news?or=(title.ilike.*{query_text}*,content.ilike.*{query_text}*)&limit=20", headers=HEADERS)
                        if res.status_code == 200:
                            data = res.json()
                            if not data:
                                st.warning("⚠️ 全文匹配不到该词。建议切换到【AI 语义深度搜索】。")
                            else:
                                render_ai_news(data, show_similarity=False)
                        else:
                            st.error(f"查询失败: {res.text}")
                    except Exception as e:
                        st.error(f"查询失败: {e}")
                else:
                    model = get_embedding_model()
                    if not model:
                        st.error("向量模型加载失败。")
                    else:
                        with st.spinner("AI 正在理解意图并计算相似度..."):
                            try:
                                embedding = list(model.embed([query_text]))[0].tolist()
                                rpc_payload = {
                                    "query_embedding": embedding,
                                    "match_threshold": 0.5, 
                                    "match_count": 20
                                }
                                res = session.post(f"{base_url}/rpc/match_news", headers=HEADERS, json=rpc_payload)
                                if res.status_code == 200:
                                    data = res.json()
                                    if not data:
                                        st.warning("⚠️ 数据库 news 表是空的，或者相似度未达到 0.5。请去 GitHub Actions 抓取数据。")
                                    else:
                                        render_ai_news(data, show_similarity=True)
                                else:
                                    st.error(f"语义搜索失败: {res.text}")
                            except Exception as e:
                                st.error(f"语义搜索失败: {e}")
