import streamlit as st
import os
import pandas as pd
import pydeck as pdk
import requests
import time
import xml.etree.ElementTree as ET
import urllib.parse
import trafilatura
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

def render_news_cards(result, tab_prefix=""):
    if isinstance(result, dict) and "error" in result:
        st.error(result["error"])
        return
    if not result:
        st.info("没有找到相关新闻。")
        return
        
    st.success(f"共获取到 {len(result)} 条最新报道（点击卡片展开详情与AI深度解析）！")
    
    raw_titles = [art.get("title", "") for art in result]
    with st.spinner("AI 正在为您翻译中文标题..."):
        translated_titles = translate_titles(tuple(raw_titles))
        
    for i, art in enumerate(result):
        title_zh = translated_titles[i] if i < len(translated_titles) else "翻译失败"
        title_en = art.get("title", "无标题")
        url = art.get("url", "")
        time_str = art.get("seendate", "")
        
        with st.expander(f"🕒 {time_str} | {title_zh}"):
            st.write(f"**英文原标：** {title_en}")
            
            # 🚀 这里就是三个按钮的排布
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
                                prompt = f"请阅读以下外媒新闻正文，并用中文写一段300字左右的摘要，提取核心事实、数据及影响。\n\n正文：\n{raw_text}"
                                st.session_state[f"summarized_{btn_key_full}"] = analyze_text(prompt)
                            else:
                                st.session_state[f"summarized_{btn_key_full}"] = "⚠️ 无法提取该网页的正文，请直接点击原文阅读。"
            
            with col3:
                btn_key_save = f"save_{tab_prefix}_{i}_{hash(url)}"
                if st.button("📥 存入情报库", key=btn_key_save, use_container_width=True):
                    saved_summary = st.session_state.get(f"summarized_{btn_key_full}", "")
                    topic_to_save = f"{title_zh} | {title_en}"
                    
                    with st.spinner("正在写入云端数据库..."):
                        save_res = save_to_supabase(topic_to_save, time_str, saved_summary, url)
                        if save_res == "success":
                            st.success("✅ 已成功存入！已置顶于侧边栏。")
                            time.sleep(1)
                            st.rerun()
                        elif save_res == "exists":
                            st.warning("⚠️ 这条新闻已经在情报库里了。")
                        else:
                            st.error(f"❌ 存入失败: {save_res}")

            if f"summarized_{btn_key_full}" in st.session_state:
                st.info(st.session_state[f"summarized_{btn_key_full}"])

            st.divider()
            
            btn_key_analyze = f"analyze_{tab_prefix}_{i}_{hash(url)}"
            if st.button("🤖 仅根据标题推测背景与影响", key=btn_key_analyze):
                with st.spinner("AI 正在深度研判中..."):
                    prompt = f"外媒最新报道：{title_en} (中文译名：{title_zh})。请基于这条新闻标题，推测该事件的背景信息、可能产生的地缘政治/经济影响，并列出后续观察指标。"
                    try:
                        analysis = analyze_text(prompt)
                        st.markdown("### 🤖 AI 研判结果")
                        st.markdown(analysis)
                    except Exception as e:
                        st.error(f"分析失败：{e}")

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
tab1, tab2, tab3 = st.tabs(["📊 情报指挥中心 (历史库)", "🎯 重点追踪 (你的关注)", "🌐 全球媒体实时搜索"])

with tab1:
    if history_data:
        latest = history_data[0]
        col1, col2, col3 = st.columns(3)
        col1.metric("云端情报总数", f"{len(history_data)} 份")
        col2.metric("最新研判时间", latest.get('time', '未知'))
        col3.metric("系统状态", "🟢 实时更新中")
        st.divider()

    st.subheader("📍 全球热点态势分布")
    hotspot_data = pd.DataFrame({
        "name": ["基辅 (俄乌)", "加沙 (中东)", "德黑兰 (伊朗)", "台海 (印太)", "哈尔科夫 (前线)", "喀土穆 (苏丹)"],
        "lat": [50.45, 31.55, 35.69, 25.03, 49.99, 15.55],
        "lon": [30.52, 35.10, 51.39, 121.56, 36.23, 32.53]
    })
    layer = pdk.Layer("ScatterplotLayer", hotspot_data, get_position=["lon", "lat"], get_color=[255, 50, 50, 220], get_radius=80000, pickable=True)
    view_state = pdk.ViewState(latitude=25, longitude=60, zoom=1.5, pitch=0)
    st.pydeck_chart(pdk.Deck(layers=[layer], initial_view_state=view_state, map_style="https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json", tooltip={"text": "📍 {name}"}))
    st.divider()

    if keyword:
        kw = keyword.strip().lower()
        matched = [item for item in history_data if kw in str(item.get("topic") or "").lower() or kw in str(item.get("summary") or "").lower()][:search_limit]

        st.subheader(f"🔍 历史库搜索结果：{keyword}（{len(matched)} 条）")
        if not matched:
            st.info("没有找到匹配内容。")
        else:
            for item in matched:
                item_id = item.get("id")
                full_text = str(item.get("summary") or item.get("topic") or "")
                with st.container(border=True):
                    st.subheader(f"📌 {item.get('topic', '无标题')}")
                    st.caption(f"时间：{item.get('time', '未知')}")
                    st.markdown(full_text[:1000])
                    if st.button("🤖 AI 分析这条", key=f"ai_{item_id}"):
                        with st.spinner("分析中..."):
                            try: st.session_state[f"analysis_{item_id}"] = analyze_text(full_text)
                            except Exception as e: st.error(f"分析失败：{e}")
                    if st.session_state.get(f"analysis_{item_id}"):
                        st.markdown("#### 🤖 AI 分析")
                        st.markdown(st.session_state[f"analysis_{item_id}"])
    else:
        if not history_data:
            st.warning("还没有数据。")
        else:
            tab_internal, tab_flash = st.tabs(["📄 每日深度内参", "⚡ 外媒快讯 (手动存入)"])
            
            with tab_internal:
                internal_news = [item for item in history_data if not str(item.get('topic', '')).startswith("[快讯]")]
                if not internal_news:
                    st.info("暂无每日内参。")
                else:
                    with st.container(border=True):
                        latest_text = str(internal_news[0].get("summary") or internal_news[0].get("content") or "暂无内容")
                        st.subheader(f"📌 最新深度内参：{internal_news[0].get('topic')}")
                        st.caption(f"生成时间：{internal_news[0].get('time')}")
                        st.divider()
                        st.markdown(latest_text)
                        
            with tab_flash:
                flash_news = [item for item in history_data if str(item.get('topic', '')).startswith("[快讯]")]
                if not flash_news:
                    st.info("暂无手动存入的外媒快讯。去「重点追踪」里抓一条存进来试试吧！")
                else:
                    for item in flash_news:
                        with st.container(border=True):
                            st.subheader(f"⚡ {item.get('topic').replace('[快讯] ', '')}")
                            st.caption(f"存入时间：{item.get('time')}")
                            st.markdown(str(item.get('summary', '无内容'))[:1500])

with tab2:
    st.subheader("🎯 重点人物与议题追踪")
    st.write("点击下方模块获取最新动态。")
    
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
            with col_title:
                st.subheader(title)
            with col_btn:
                btn_clicked = st.button("🔄 获取最新情报", key=f"btn_{title}", use_container_width=True)
            
            if btn_clicked:
                with st.spinner(f"正在获取 {title} 的最新情报..."):
                    res = fetch_google_news(query, 15)
                    st.session_state[f"track_{title}"] = res
            
            if f"track_{title}" in st.session_state:
                render_news_cards(st.session_state[f"track_{title}"], tab_prefix=title)

with tab3:
    st.subheader("🌐 全球媒体实时检索")
    
    col1, col2 = st.columns([3, 1])
    with col1:
        gdelt_keyword = st.text_input("🔍 新闻关键词", "AI OR technology")
    with col2:
        search_source = st.selectbox("🌐 数据源", ["Google News (推荐)", "GDELT"])

    if st.button("🚀 开始抓取", type="primary", use_container_width=True):
        if not gdelt_keyword.strip():
            st.warning("请输入关键词")
        else:
            with st.spinner("正在请求数据..."):
                if "Google" in search_source:
                    result = fetch_google_news(gdelt_keyword, 20)
                else:
                    result = fetch_gdelt_news(gdelt_keyword, "", 20)
            render_news_cards(result, tab_prefix="search")
