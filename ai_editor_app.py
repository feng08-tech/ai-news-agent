import streamlit as st
import os
import pandas as pd
import pydeck as pdk
import requests
import time
import xml.etree.ElementTree as ET
import urllib.parse
import trafilatura
import altair as alt
from datetime import datetime
from openai import OpenAI

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

# ================= 0. 极简密码登录 =================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False

if not st.session_state.logged_in:
    st.title("🔐 全球政军情报指挥中心 - 访问受限")
    password_input = st.text_input("请输入访问密码：", type="password")
    if st.button("登录系统", type="primary"):
        if password_input == st.secrets.get("APP_PASSWORD", "123456"):
            st.session_state.logged_in = True
            st.rerun()
        else:
            st.error("❌ 密码错误。")
    st.stop()

# ================= 1. 配置 =================
raw_url = str(st.secrets.get("SUPABASE_URL", "")).strip().lower()
if "supabase.co" in raw_url:
    domain = raw_url.split("supabase.co")[0] + "supabase.co"
else:
    domain = raw_url

api_url = f"https://{domain}/rest/v1/history" if not domain.startswith("http") else f"{domain}/rest/v1/history"
supabase_key = str(st.secrets.get("SUPABASE_KEY", "")).strip()
deepseek_key = str(st.secrets.get("DEEPSEEK_API_KEY", "")).strip()

HEADERS = {
    "apikey": supabase_key,
    "Authorization": f"Bearer {supabase_key}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}

st.title("🌍 全球政军情报指挥中心")
st.write("后台每日自动抓取、AI 研判并写入云端；支持读取展示、历史搜索与全球媒体实时检索。")

with st.sidebar:
    st.divider()
    if st.button("🚪 退出登录", use_container_width=True):
        st.session_state.logged_in = False
        st.rerun()

# ================= 2. 核心函数 =================
def analyze_text(text: str, focus: str = "提炼要点、判断影响") -> str:
    if not deepseek_key:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY。")
    client = OpenAI(api_key=deepseek_key, base_url="https://api.deepseek.com")
    resp = client.chat.completions.create(
        model="deepseek-chat",
        messages=[
            {"role": "system", "content": "你是一名严谨的军政与经济情报分析助手，只基于给定材料分析，不编造。"},
            {"role": "user", "content": f"请基于以下内容进行分析。重点：{focus}\n\n{text}"}
        ],
        temperature=0.3
    )
    return resp.choices[0].message.content

# 🚀 新增：AI 情绪倾向批量分析
@st.cache_data(ttl=3600, show_spinner=False)
def analyze_sentiment(titles_tuple):
    if not deepseek_key or not titles_tuple:
        return ["中立"] * len(titles_tuple)
    
    prompt = "请分析以下英文新闻标题所代表的事件情绪倾向（针对该主体的影响是积极、消极、还是中立）。\n"
    prompt += "请严格按行返回分类结果，每行只能是一个词：积极、消极 或 中立。不要包含任何序号或解释。\n\n"
    for t in titles_tuple:
        prompt += f"{t}\n"
        
    try:
        client = OpenAI(api_key=deepseek_key, base_url="https://api.deepseek.com")
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "system", "content": "你是一名金融与地缘政治分析师。"}, {"role": "user", "content": prompt}],
            temperature=0.1
        )
        result_text = resp.choices[0].message.content.strip()
        sentiments = [line.strip() for line in result_text.split('\n') if line.strip()]
        
        # 清洗和校验
        valid_sentiments = []
        for s in sentiments:
            if "积极" in s: valid_sentiments.append("积极")
            elif "消极" in s: valid_sentiments.append("消极")
            else: valid_sentiments.append("中立")
            
        if len(valid_sentiments) == len(titles_tuple):
            return valid_sentiments
        return ["中立"] * len(titles_tuple)
    except Exception:
        return ["中立"] * len(titles_tuple)

def fetch_and_summarize(url: str):
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        text = trafilatura.extract(response.text)
        if not text or len(text) < 100:
            return None
        return text[:6000] 
    except Exception:
        return None

def save_to_supabase(topic: str, original_time: str, summary: str, url: str):
    try:
        check_res = requests.get(f"{api_url}?select=topic&limit=100", headers=HEADERS)
        if check_res.status_code == 200:
            existing_topics = [item['topic'] for item in check_res.json()]
            if topic in existing_topics:
                return "exists"
    except:
        pass
        
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    final_topic = f"[快讯] {topic}"
    
    payload = {
        "topic": final_topic,
        "time": current_time,
        "summary": f"**外媒发布时间：** {original_time}\n\n{summary}\n\n🔗 **原文链接:** {url}" if summary else f"**外媒发布时间：** {original_time}\n\n🔗 **原文链接:** {url}"
    }
    
    try:
        res = requests.post(api_url, headers=HEADERS, json=payload)
        if res.status_code in [200, 201]:
            return "success"
        else:
            return f"error: {res.text}"
    except Exception as e:
        return f"error: {e}"

@st.cache_data(ttl=3600, show_spinner=False)
def translate_titles(titles_tuple):
    if not deepseek_key or not titles_tuple:
        return list(titles_tuple)
    prompt = "请将以下英文新闻标题翻译成中文。请严格按行返回翻译结果，不要包含任何序号或解释，只输出纯文本。\n\n"
    for t in titles_tuple:
        prompt += f"{t}\n"
    try:
        client = OpenAI(api_key=deepseek_key, base_url="https://api.deepseek.com")
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "system", "content": "你是一名专业的国际新闻翻译。"}, {"role": "user", "content": prompt}],
            temperature=0.1
        )
        translated = [line.strip() for line in resp.choices[0].message.content.strip().split('\n') if line.strip()]
        if len(translated) == len(titles_tuple):
            return translated
        return list(titles_tuple)
    except Exception:
        return list(titles_tuple)

def fetch_google_news(keyword: str, max_records: int = 20):
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(keyword)}&hl=en-US&gl=US&ceid=US:en"
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        res = requests.get(url, headers=headers, timeout=15)
        res.raise_for_status()
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item"):
            title = item.findtext("title")
            link = item.findtext("link")
            pub_date = item.findtext("pubDate")
            try:
                dt = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %Z")
                formatted_time = dt.strftime("%Y-%m-%d %H:%M")
            except:
                formatted_time = pub_date
            articles.append({"title": title, "url": link, "seendate": formatted_time, "sourcecountry": "Global"})
        return articles[:max_records]
    except Exception as e:
        return {"error": f"Google News 请求失败: {e}"}

# 🚀 全新升级的渲染函数：带数据看板与图表
def render_news_cards(result, tab_prefix=""):
    if isinstance(result, dict) and "error" in result:
        st.error(result["error"])
        return
    if not result:
        st.info("没有找到相关新闻。")
        return
        
    st.success(f"共获取到 {len(result)} 条最新报道！")
    
    raw_titles = [art.get("title", "") for art in result]
    
    # 1. 翻译标题
    with st.spinner("AI 正在为您翻译中文标题..."):
        translated_titles = translate_titles(tuple(raw_titles))
        
    # 2. 🚀 生成可视化图表区
    with st.container(border=True):
        col_chart_title, col_chart_btn = st.columns([3, 1])
        with col_chart_title:
            st.markdown("### 📊 媒体情绪倾向趋势分析")
        with col_chart_btn:
            if st.button("🧠 生成情绪看板", key=f"sentiment_{tab_prefix}", use_container_width=True):
                with st.spinner("DeepSeek 正在深度扫描所有新闻的情绪..."):
                    st.session_state[f"sentiments_{tab_prefix}"] = analyze_sentiment(tuple(raw_titles))
        
        if f"sentiments_{tab_prefix}" in st.session_state:
            sentiments = st.session_state[f"sentiments_{tab_prefix}"]
            df_chart = pd.DataFrame({"情绪": sentiments, "数量": 1})
            df_chart = df_chart.groupby("情绪").count().reset_index()
            
            # 绘制 Altair 柱状图
            chart = alt.Chart(df_chart).mark_bar().encode(
                x=alt.X('情绪', sort=['积极', '中立', '消极'], axis=alt.Axis(labelAngle=0)),
                y='数量',
                color=alt.Color('情绪', scale=alt.Scale(domain=['积极', '中立', '消极'], range=['#28a745', '#ffc107', '#dc3545'])),
            ).properties(height=250)
            
            # 绘制饼图
            pie = alt.Chart(df_chart).mark_arc(innerRadius=50).encode(
                theta='数量',
                color=alt.Color('情绪', scale=alt.Scale(domain=['积极', '中立', '消极'], range=['#28a745', '#ffc107', '#dc3545'])),
            ).properties(height=250)
            
            col1, col2 = st.columns([1, 1])
            with col1:
                st.altair_chart(chart, use_container_width=True)
            with col2:
                st.altair_chart(pie, use_container_width=True)
        else:
            st.info("点击右侧按钮，让 AI 为你分析这批新闻的宏观情绪（利好/利空）。")

    st.divider()

    # 3. 新闻卡片列表
    for i, art in enumerate(result):
        title_zh = translated_titles[i] if i < len(translated_titles) else "翻译失败"
        title_en = art.get("title", "无标题")
        url = art.get("url", "")
        time_str = art.get("seendate", "")
        
        with st.expander(f"🕒 {time_str} | {title_zh}"):
            st.write(f"**英文原标：** {title_en}")
            
            col1, col2, col3 = st.columns([1, 1, 1])
            with col1:
                st.link_button("🔗 阅读原文", url, use_container_width=True)
            
            with col2:
                btn_key_full = f"full_{tab_prefix}_{i}_{hash(url)}"
                if f"summarized_{btn_key_full}" not in st.session_state:
                    if st.button("📄 全文总结", key=btn_key_full, use_container_width=True):
                        with st.spinner("正在阅读并总结..."):
                            raw_text = fetch_and_summarize(url)
                            if raw_text:
                                prompt = f"请阅读以下外媒新闻正文，并用中文写一段300字左右的摘要。\n\n正文：\n{raw_text}"
                                st.session_state[f"summarized_{btn_key_full}"] = analyze_text(prompt)
                            else:
                                st.session_state[f"summarized_{btn_key_full}"] = "⚠️ 无法提取正文。"
            
            with col3:
                btn_key_save = f"save_{tab_prefix}_{i}_{hash(url)}"
                if st.button("📥 存入情报库", key=btn_key_save, use_container_width=True):
                    saved_summary = st.session_state.get(f"summarized_{btn_key_full}", "")
                    topic_to_save = f"{title_zh} | {title_en}"
                    with st.spinner("正在写入云端数据库..."):
                        save_res = save_to_supabase(topic_to_save, time_str, saved_summary, url)
                        if save_res == "success":
                            st.success("✅ 已成功存入！")
                            time.sleep(1)
                            st.rerun()
                        elif save_res == "exists":
                            st.warning("⚠️ 这条新闻已经在情报库里了。")
                        else:
                            st.error(f"❌ 存入失败: {save_res}")

            if f"summarized_{btn_key_full}" in st.session_state:
                st.info(st.session_state[f"summarized_{btn_key_full}"])

# ================= 3. 侧边栏（历史库） =================
with st.sidebar:
    st.header("🔍 手动搜索（历史库）")
    keyword = st.text_input("输入历史库关键词", placeholder="例如：台海、俄乌")
    search_limit = st.slider("最多显示条数", 5, 50, 20)
    st.divider()

    st.header("☁️ 历史情报库")
    history_data = []
    try:
        res = requests.get(f"{api_url}?select=*&order=time.desc", headers=HEADERS, timeout=10)
        if res.status_code == 200:
            history_data = res.json()
    except Exception as e:
        st.error(f"网络错误: {e}")

    if not history_data:
        st.info("暂无历史记录。")
    else:
        for item in history_data:
            topic_str = str(item.get('topic', '无标题'))
            short_title = topic_str[:20] + "..." if len(topic_str) > 20 else topic_str
            with st.expander(f"🕒 {item.get('time', '未知时间')} | {short_title}"):
                st.markdown(f"**完整标题:** {topic_str}")
                text_preview = item.get("summary") or item.get("content") or "无内容"
                st.markdown(str(text_preview)[:500] + "...")
                if st.button("🗑️ 删除", key=f"del_{item.get('id')}"):
                    requests.delete(f"{api_url}?id=eq.{item.get('id')}", headers=HEADERS)
                    st.rerun()

# ================= 4. 页面主体 =================
tab1, tab2, tab3 = st.tabs(["📊 情报指挥中心", "🎯 重点追踪 (你的关注)", "🌐 全球媒体实时搜索"])

with tab1:
    if history_data:
        col1, col2, col3 = st.columns(3)
        col1.metric("云端情报总数", f"{len(history_data)} 份")
        col2.metric("最新研判时间", history_data[0].get('time', '未知'))
        col3.metric("系统状态", "🟢 实时更新中")
        st.divider()

    if keyword:
        kw = keyword.strip().lower()
        matched = [item for item in history_data if kw in str(item.get("topic") or "").lower() or kw in str(item.get("summary") or "").lower()][:search_limit]
        st.subheader(f"🔍 历史库搜索结果：{keyword}（{len(matched)} 条）")
        for item in matched:
            item_id = item.get("id")
            full_text = str(item.get("summary") or item.get("topic") or "")
            with st.container(border=True):
                st.subheader(f"📌 {item.get('topic', '无标题')}")
                st.caption(f"时间：{item.get('time', '未知')}")
                st.markdown(full_text[:1000])
    else:
        if history_data:
            tab_internal, tab_flash = st.tabs(["📄 每日深度内参", "⚡ 外媒快讯 (手动存入)"])
            with tab_internal:
                internal_news = [item for item in history_data if not str(item.get('topic', '')).startswith("[快讯]")]
                if internal_news:
                    with st.container(border=True):
                        st.subheader(f"📌 最新深度内参：{internal_news[0].get('topic')}")
                        st.markdown(str(internal_news[0].get("summary", "")))
            with tab_flash:
                flash_news = [item for item in history_data if str(item.get('topic', '')).startswith("[快讯]")]
                if flash_news:
                    for item in flash_news:
                        with st.container(border=True):
                            st.subheader(f"⚡ {item.get('topic').replace('[快讯] ', '')}")
                            st.markdown(str(item.get('summary', ''))[:1500])

with tab2:
    st.subheader("🎯 重点人物与议题追踪")
    targets = {
        "🇺🇸 美国总统(特朗普)": "\"Donald Trump\" OR \"President Trump\" OR \"White House\"",
        "🇷🇺 普京": "\"Vladimir Putin\" OR \"President Putin\" OR Kremlin",
        "🇺🇸 黄仁勋": "\"Jensen Huang\" OR \"Nvidia CEO\"",
        "🚀 马斯克": "\"Elon Musk\" OR Tesla OR SpaceX",
        "🇪🇺 欧盟动态": "(EU OR \"European Union\") AND (policy OR summit OR regulation OR economy)",
        "💻 AI算力与芯片": "\"AI computing\" OR \"AI chips\" OR semiconductor OR \"data center\" OR \"artificial intelligence\"",
        "📈 全球经济动态": "economy OR inflation OR \"interest rate\" OR GDP OR \"global trade\" OR recession OR \"financial market\""
    }

    for title, query in targets.items():
        with st.container(border=True):
            col_title, col_btn = st.columns([3, 1])
            with col_title: st.subheader(title)
            with col_btn:
                btn_clicked = st.button("🔄 获取最新情报", key=f"btn_{title}", use_container_width=True)
            
            if btn_clicked:
                with st.spinner(f"正在获取 {title} 的最新情报..."):
                    res = fetch_google_news(query, 15)
                    st.session_state[f"track_{title}"] = res
                    # 每次重新抓取时，清空之前的情绪分析缓存
                    if f"sentiments_{title}" in st.session_state:
                        del st.session_state[f"sentiments_{title}"]
            
            if f"track_{title}" in st.session_state:
                render_news_cards(st.session_state[f"track_{title}"], tab_prefix=title)

with tab3:
    st.subheader("🌐 全球媒体实时检索")
    col1, col2 = st.columns([3, 1])
    with col1: gdelt_keyword = st.text_input("🔍 新闻关键词", "AI OR technology")
    with col2: search_source = st.selectbox("🌐 数据源", ["Google News (推荐)", "GDELT"])

    if st.button("🚀 开始抓取", type="primary", use_container_width=True):
        with st.spinner("正在请求数据..."):
            result = fetch_google_news(gdelt_keyword, 20)
            st.session_state["search_data"] = result
            if "sentiments_search" in st.session_state:
                del st.session_state["sentiments_search"]
            
    if "search_data" in st.session_state:
        render_news_cards(st.session_state["search_data"], tab_prefix="search")
