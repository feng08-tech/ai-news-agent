import os
import re
import math
import time
import json
import urllib.parse
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st
import plotly.express as px
import streamlit.components.v1 as components
from jobs import intel_core as core
from jobs import verification as ver

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

# ================= 注入 Streamlit Secrets =================
try:
    for k in ["SUPABASE_URL", "SUPABASE_KEY", "WECOM_WEBHOOK", "DEEPSEEK_API_KEY", "SITE_URL"]:
        if k in st.secrets:
            os.environ[k] = str(st.secrets[k]).strip()
except Exception:
    pass

core.init_runtime()

# ================= 只读模式 =================
try:
    ro_param = str(st.query_params.get("readonly", "")).lower() in ["1", "true", "yes"]
except Exception:
    ro_param = False

if "readonly_mode" not in st.session_state:
    st.session_state.readonly_mode = ro_param

READONLY = bool(st.session_state.get("readonly_mode", False))

# ================= 清爽浅色 CSS =================
st.markdown("""
<style>
    .hero-title { font-size: 2.0rem; font-weight: 800; color: #1E3A8A; }
    .hero-sub { color: #64748b; margin-top: 4px; margin-bottom: 10px; font-size: 0.92rem; }
    .badge {
        display: inline-block; padding: 2px 8px; border-radius: 999px;
        font-size: 0.74rem; font-weight: 600; margin-right: 5px; margin-top: 4px;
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
        font-size: 0.78em; margin-right: 5px; display: inline-block; margin-top: 5px;
    }
    .hint-box {
        background: #f0fdf4; border: 1px solid #bbf7d0; color: #166534;
        padding: 8px 10px; border-radius: 8px; font-size: 0.9em; margin-top: 6px;
    }
</style>
""", unsafe_allow_html=True)

if st.session_state.get("compact_mode", False):
    st.markdown("""
    <style>
        .block-container { padding-top: 1rem !important; padding-bottom: 1rem !important; padding-left: 1rem !important; padding-right: 1rem !important; }
        .hero-title { font-size: 1.45rem !important; }
        .hero-sub { display: none !important; }
        h1 { font-size: 1.45rem !important; }
        h2 { font-size: 1.2rem !important; }
        h3 { font-size: 1.05rem !important; }
        .stButton button { padding: 0.25rem 0.45rem !important; font-size: 0.78rem !important; min-height: 1.8rem !important; }
        [data-testid="stMetric"] { padding: 6px !important; }
    </style>
    """, unsafe_allow_html=True)

# ================= 登录 =================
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

# ================= AI 限额 =================
MAX_DAILY_LLM = 150
if "llm_calls" not in st.session_state:
    st.session_state.llm_calls = 0

def consume_llm():
    if st.session_state.llm_calls >= MAX_DAILY_LLM:
        st.error(f"⚠️ 今日 AI 调用达到上限 {MAX_DAILY_LLM} 次。")
        return False
    st.session_state.llm_calls += 1
    return True

# ================= 数据加载 =================
all_data = core.fetch_all_news(200)
history_data = core.fetch_history()
internals = [i for i in history_data if not str(i.get("topic", "")).startswith("[快讯]")]
due_rows, pending_cnt = core.get_due_ledger_summary(notified_only=False)
gh_status = core.get_gh_status()
sources_list = sorted({str(x.get("source", "")) for x in all_data if x.get("source")})[:30] if all_data else []
subscriptions = core.fetch_subscriptions()

def fetch_push_logs(limit=100):
    if not core.BASE_URL:
        return []
    try:
        r = core.SESSION.get(
            f"{core.BASE_URL}/push_logs?select=*&order=pushed_at.desc&limit={limit}",
            headers=core.HEADERS, timeout=10
        )
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

# ================= 侧边栏 =================
with st.sidebar:
    st.header("📊 系统健康监控")
    latest_pub = str(all_data[0].get("published_at", ""))[:16] if all_data else ""
    st.caption(f"库内情报：{len(all_data)} 条 | 最近入库：{latest_pub or '未知'}")
    if gh_status:
        st.caption(f"GitHub Actions：{gh_status.get('conclusion', '未知')} | {gh_status.get('updated_at', '')}")
        if gh_status.get("url"):
            st.link_button("查看 Actions 运行日志", gh_status["url"], use_container_width=True)
    else:
        st.caption("GitHub Actions：状态获取失败/限流")
    st.caption(f"今日 AI 调用估算：{st.session_state.llm_calls} / {MAX_DAILY_LLM}")
    if due_rows:
        st.warning(f"🔔 判断台账：{len(due_rows)} 条已到期待验证")
    elif pending_cnt:
        st.caption(f"📒 判断台账：待验证 {pending_cnt} 条，暂无到期")
    st.caption(f"📮 已启用订阅：{sum(1 for s in subscriptions if s.get('enabled'))} 条")

    st.divider()
    st.header("🎛️ 全局高级筛选")
    filter_days = st.select_slider("时间范围", options=[0, 1, 3, 7, 14, 30, 90], value=0, format_func=lambda x: "全部" if x == 0 else f"近 {x} 天")
    selected_sources = st.multiselect("信源筛选（空=全部）", options=sources_list, default=[])
    min_level_label = st.selectbox("最低信源等级", ["全部", "主流媒体及以上", "通讯社/官方", "仅官方"])
    min_level_rank = {"全部": 0, "主流媒体及以上": 2, "通讯社/官方": 3, "仅官方": 4}[min_level_label]
    sort_by = st.selectbox("排序方式", ["最新优先", "热度优先", "相关性优先"])
    page_size = st.selectbox("每页条数", [5, 8, 10, 20], index=1)

    st.divider()
    st.header("⚙️ 显示与分享")
    st.session_state["compact_mode"] = st.checkbox("📱 移动端紧凑模式", value=st.session_state.get("compact_mode", False))
    st.session_state["readonly_mode"] = st.checkbox("🔗 只读分享模式", value=st.session_state.get("readonly_mode", False))
    READONLY = bool(st.session_state.get("readonly_mode", False))
    if READONLY:
        st.caption("只读模式已开启：隐藏推送、保存、删除、订阅增删等写操作。")
        try:
            st.code(f"{core.SITE_URL}/?readonly=1", language=None)
        except Exception:
            pass

    st.divider()
    st.header("📱 微信预警系统")
    if not READONLY:
        if st.button("🔔 测试推送到企业微信", use_container_width=True):
            if not core.WECOM_WEBHOOK:
                st.error("未配置 WECOM_WEBHOOK")
            else:
                res = core.send_to_wecom("### 🔔 情报系统测试\n> 企业微信推送通道已成功打通！")
                if res == "success":
                    st.success("测试消息已发送！")
                else:
                    st.error(f"发送失败: {res}")
    else:
        st.caption("只读模式下已禁用测试推送。")

    st.divider()
    st.header("🗂️ 历史内参归档")
    if not internals:
        st.info("暂无历史内参归档。")
    else:
        for idx_h, item in enumerate(internals[:10]):
            topic_str = str(item.get("topic", "无标题"))
            short_title = topic_str[:22] + "..." if len(topic_str) > 22 else topic_str
            key_id = item.get("id", core.stable_key(f"{topic_str}_{idx_h}"))
            with st.expander(f"🕒 {item.get('time', '未知')} | {short_title}"):
                st.markdown(f"**标题：** {topic_str}")
                st.markdown(str(item.get("summary") or "无内容"))
                if not READONLY:
                    if st.button("🗑️ 删除此归档", key=f"del_{idx_h}_{key_id}"):
                        try:
                            core.SESSION.delete(f"{core.BASE_URL}/history?id=eq.{item.get('id')}", headers=core.HEADERS)
                            st.rerun()
                        except Exception as e:
                            st.error(f"删除失败: {e}")

    with st.expander("🔐 安全与密钥提醒"):
        st.warning("如密钥曾暴露，请立即轮换 Supabase Key、DeepSeek API Key 和 Webhook。")

    if st.button("🚪 退出登录", use_container_width=True):
        st.session_state.logged_in = False
        st.rerun()

# ================= 通用渲染 =================
def render_confidence_badges(text):
    meta = core.parse_assessment_meta(text)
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

def render_formal_report_actions(items, title, report_text="", key_suffix=""):
    """正式 HTML 简报：下载 + 预览/打印。"""
    if not items:
        return

    html_content = core.make_formal_html_report(title, items[:30], report_text or "")
    html_bytes = html_content.encode("utf-8")

    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            "🌐 下载正式 HTML 简报（可打印/另存 PDF）",
            data=html_bytes,
            file_name=f"formal_report_{core.stable_key(title)}_{datetime.now().strftime('%Y%m%d_%H%M')}.html",
            mime="text/html",
            use_container_width=True,
            key=f"dl_html_{core.stable_key(title)}_{key_suffix}"
        )
    with c2:
        preview_key = f"html_preview_{core.stable_key(title)}_{key_suffix}"
        if st.button(
            "👁️ 预览正式 HTML 简报",
            key=f"btn_html_preview_{core.stable_key(title)}_{key_suffix}",
            use_container_width=True
        ):
            st.session_state[preview_key] = html_content

        if preview_key in st.session_state:
            if st.button(
                "🗑️ 关闭预览",
                key=f"btn_html_close_{core.stable_key(title)}_{key_suffix}",
                use_container_width=True
            ):
                st.session_state.pop(preview_key, None)
                st.rerun()

    preview_key = f"html_preview_{core.stable_key(title)}_{key_suffix}"
    if preview_key in st.session_state:
        with st.container(border=True):
            st.caption("正式 HTML 简报预览（可滚动；如需 PDF，请下载后用浏览器打开并点击“打印 / 另存为 PDF”）：")
            content = st.session_state[preview_key]
            if isinstance(content, bytes):
                content = content.decode("utf-8", errors="ignore")
            components.html(content, height=720, scrolling=True)

def render_excel_export_button(title, items, report_text="", ledger_rows=None, key_suffix=""):
    if not items and not ledger_rows:
        return
    try:
        excel_bytes = core.make_excel_bytes(title, items or [], report_text or "", ledger_rows=ledger_rows)
        st.download_button(
            "📊 导出 Excel 简报（多表）",
            data=excel_bytes,
            file_name=f"excel_report_{core.stable_key(title)}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key=f"dl_excel_{core.stable_key(title)}_{key_suffix}"
        )
    except Exception as e:
        st.warning(f"Excel 导出失败: {e}")

def render_news_item(item, prefix="item", show_similarity=False, allow_push=True, zh_title=None):
    raw_title = str(item.get("title", "无标题")).replace("\n", " ").strip()
    if zh_title is None:
        zh_title = item.get("title_zh") or (core.translate_titles((raw_title,))[0] if raw_title else raw_title)
    content = item.get("content", "")
    summary = item.get("summary", "")
    source = item.get("source", "未知")
    url = item.get("url", "")
    pub = str(item.get("published_at") or item.get("seendate") or "")[:16]
    ents = core.parse_entities(item.get("entities"))
    src_info = core.get_source_level(raw_title, source)
    k = core.stable_key(f"{prefix}|{raw_title}|{url}")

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
                    txt, st_code = core.fetch_article_content_with_cache(url, raw_title)
                    st.session_state[fulltext_key] = (txt, st_code)

        assess_key = f"assess_{k}"
        with c3:
            if st.button("🧠 智能研判", key=f"btn_assess_{k}", use_container_width=True, type="primary"):
                if consume_llm():
                    with st.spinner("正在获取正文并生成结构化研判..."):
                        cached_txt, _ = core.fetch_article_content_with_cache(url, raw_title)
                        assess_input = cached_txt if cached_txt else (content if content else summary)
                        st.session_state[assess_key] = core.generate_smart_assessment(raw_title, assess_input, source, url)

        cross_key = f"cross_{k}"
        with c4:
            if st.button("🕵️‍♂️ 多源验证", key=f"btn_cross_{k}", use_container_width=True):
                if consume_llm():
                    with st.spinner("正在多源检索并交叉验证..."):
                        clean_topic = re.sub(r"\s+-\s+[^-]{1,40}$", "", zh_title or raw_title).strip()
                        clean_topic = re.sub(r"[^\w\s\u4e00-\u9fff]", " ", clean_topic).strip()[:60]
                        related = core.fetch_google_rss(clean_topic, is_cn=True, max_records=6)
                        if not related:
                            related = core.fetch_google_rss(clean_topic, is_cn=False, max_records=6)
                        titles_tuple = tuple([raw_title] + [x.get("title", "") for x in related[:5]])
                        st.session_state[cross_key] = core.analyze_multi_source(clean_topic or zh_title or raw_title, titles_tuple)

        with c5:
            if allow_push and not READONLY:
                if st.button("📱 微信", key=f"btn_push_{k}", use_container_width=True):
                    urgency = "突发" if re.search(r"袭击|战争|导弹|制裁|军演|突发|attack|strike|war|sanction|missile", (zh_title or "") + raw_title + summary, re.I) else "情报"
                    res_push = core.send_to_wecom(f"【{urgency}】{zh_title or raw_title}\n> {raw_title}\n\n[原文]({url})")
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
                if not READONLY:
                    ledger_btn_key = f"ledger_btn_{k}"
                    if st.button("📌 存入判断台账（供后续回测）", key=ledger_btn_key, use_container_width=True):
                        ok = core.save_assessment_to_ledger(item, st.session_state[assess_key], status="待验证")
                        if ok:
                            st.success("✅ 已存入判断台账！可在『📒 判断台账与回测』中跟踪验证状态。")
                        else:
                            st.error("❌ 保存台账失败，请检查 assessment_ledger 表与权限。")

        if cross_key in st.session_state:
            with st.container(border=True):
                st.markdown("### 📊 多源情报交叉验证报告")
                st.markdown(st.session_state[cross_key])

def render_paged_results(items, prefix, show_similarity=False, page_key=None, export_title="专业情报简报", allow_push=True):
    if page_key is None:
        page_key = f"page_{prefix}"
    filtered = core.apply_filters(items, filter_days, selected_sources, min_level_rank, sort_by)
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
    with nav_c2:
        st.caption(f"第 {page} / {max_page} 页")

    d1, d2, d3 = st.columns(3)
    with d1:
        brief_md = core.make_brief_markdown(export_title, filtered[:30])
        st.download_button(
            "📥 导出 Markdown 简报",
            data=brief_md,
            file_name=f"brief_{prefix}_{datetime.now().strftime('%Y%m%d_%H%M')}.md",
            mime="text/markdown",
            use_container_width=True,
            key=f"dl_md_{page_key}"
        )
    with d2:
        docx_bytes = core.make_docx_bytes(export_title, filtered[:30])
        st.download_button(
            "📄 导出 Word 简报",
            data=docx_bytes,
            file_name=f"brief_{prefix}_{datetime.now().strftime('%Y%m%d_%H%M')}.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            use_container_width=True,
            key=f"dl_docx_{page_key}"
        )
    with d3:
        render_excel_export_button(export_title, filtered[:100], "", key_suffix=page_key)

    render_formal_report_actions(filtered[:30], export_title, "", key_suffix=page_key)

    start = (page - 1) * page_size
    page_items = filtered[start:start + page_size]

    missing_idx = [i for i, it in enumerate(page_items) if not it.get("title_zh") and re.search(r"[a-zA-Z]{4,}", str(it.get("title", "")))]
    raw_titles = tuple([str(page_items[i].get("title", "")).replace("\n", " ").strip() for i in missing_idx])
    zh_titles = core.translate_titles(raw_titles) if raw_titles else []
    zh_map = {missing_idx[i]: zh_titles[i] for i in range(min(len(missing_idx), len(zh_titles)))}

    for idx, it in enumerate(page_items):
        raw_t = str(it.get("title", "")).replace("\n", " ").strip()
        zh_t = it.get("title_zh") or zh_map.get(idx)
        unique_prefix = f"{prefix}_{start + idx}"
        render_news_item(it, prefix=unique_prefix, show_similarity=show_similarity, allow_push=allow_push, zh_title=zh_t)

# ================= 导航 =================
st.markdown("""
<div>
  <div class="hero-title">🌍 全球政军情报指挥中心</div>
  <div class="hero-sub">原文证据链 · 中文标题缓存 · 日本六板块 · 多源交叉验证 · 智能研判 · 自动验证建议 · 订阅模板 · Excel/Word/HTML 简报</div>
</div>
""", unsafe_allow_html=True)

NAV_OPTIONS = [
    "📊 情报大屏",
    "🇯🇵 日本全动态",
    "🧩 事件聚合与验证",
    "🎯 重点追踪",
    "🌐 实时检索",
    "🛰️ AI 语义检索",
    "💬 AI 情报参谋",
    "📒 判断台账与回测",
    "🏷️ 实体档案",
    "📮 订阅管理",
    "📈 推送与审计"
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

# ================= 各页面 =================
if nav == "📊 情报大屏":
    st.subheader("📈 情报态势感知大屏")
    filtered_all = core.apply_filters(all_data, filter_days, selected_sources, min_level_rank, sort_by)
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
            for e in core.parse_entities(it.get("entities")):
                if e.get("label") in ["LOC", "ORG", "PERSON", "GPE"]:
                    all_entities.append(e.get("text", ""))
        top_entity = pd.Series(all_entities).value_counts().index[0] if all_entities else "无"
        top_entity_zh = core.translate_titles((top_entity,))[0] if top_entity != "无" else "无"
        col4.metric("当前热点实体", top_entity_zh)
        today = datetime.now().strftime("%Y-%m-%d")
        col5.metric("今日新增", sum(1 for it in filtered_all if today in str(it.get("published_at", ""))))
        st.divider()

        c_left, c_right = st.columns(2)
        with c_left:
            st.markdown("**📊 情报趋势变化**")
            dates = [core.item_time(it).date() for it in filtered_all if core.item_time(it)]
            if dates:
                tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                fig_line = px.area(tdf, x="date", y="数量", color_discrete_sequence=["#3b82f6"])
                fig_line.update_traces(hovertemplate="日期: %{x}<br>情报数: %{y}<extra></extra>")
                fig_line.update_layout(height=250, margin=dict(l=0, r=0, t=10, b=0), xaxis_title="日期", yaxis_title="情报数量", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"))
                st.plotly_chart(fig_line, use_container_width=True)
            else:
                st.info("暂无有效时间数据。")
        with c_right:
            st.markdown("**📡 信源分布占比**")
            sc = pd.Series([str(it.get("source", "未知")) for it in filtered_all]).value_counts().head(6).reset_index()
            sc.columns = ["信源", "数量"]
            fig_pie = px.pie(sc, names="信源", values="数量", hole=0.42)
            fig_pie.update_traces(hovertemplate="信源: %{label}<br>数量: %{value}<extra></extra>")
            fig_pie.update_layout(height=250, margin=dict(l=0, r=0, t=10, b=0), legend_title="信源", paper_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"))
            st.plotly_chart(fig_pie, use_container_width=True)

        st.divider()
        st.markdown("**🔥 高频热词（机构/地点/人物）**")
        if all_entities:
            ec = pd.Series(all_entities).value_counts().head(10).reset_index()
            ec.columns = ["实体", "出现次数"]
            ec["实体"] = core.translate_titles(tuple(ec["实体"].tolist()))
            fig_bar = px.bar(ec, x="实体", y="出现次数", color="出现次数", color_continuous_scale="Blues")
            fig_bar.update_traces(hovertemplate="<b>%{x}</b><br>出现次数: %{y}<extra></extra>")
            fig_bar.update_layout(height=300, margin=dict(l=0, r=0, t=10, b=0), xaxis_title="实体热词", yaxis_title="提及次数", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"), coloraxis_colorbar=dict(title="次数"))
            st.plotly_chart(fig_bar, use_container_width=True)
        else:
            st.info("暂未提取到实体数据。")

        st.divider()
        col_map, col_graph = st.columns(2)
        with col_map:
            map_df = core.build_map_df(filtered_all)
            if not map_df.empty:
                fig_map = px.scatter_geo(map_df, lat="lat", lon="lon", size="count", text="name", hover_name="name", color="count", color_continuous_scale="Blues", projection="natural earth")
                fig_map.update_layout(height=360, margin=dict(l=0, r=0, t=30, b=0), title=dict(text="🌍 热点实体地理态势", font=dict(color="#1e293b", size=16)), geo=dict(bgcolor="rgba(0,0,0,0)", showland=True, landcolor="#e2e8f0", showocean=True, oceancolor="#f8fafc", showcountries=True, countrycolor="#cbd5e1", showcoastlines=True, coastlinecolor="#94a3b8", showframe=False), paper_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"), coloraxis_colorbar=dict(title="次数"))
                st.plotly_chart(fig_map, use_container_width=True)
            else:
                st.info("暂无可定位的地理实体。")
        with col_graph:
            graph_fig = core.build_entity_graph(filtered_all)
            if graph_fig:
                st.plotly_chart(graph_fig, use_container_width=True)
            else:
                st.info("暂无足够的实体共现关系。")

    st.divider()
    st.subheader("📄 最新情报内参")
    tab_in, tab_fl = st.tabs(["📄 每日深度内参", "⚡ 国内快讯"])
    with tab_in:
        scope = st.radio("内参覆盖范围", ["🌍 全球+国内综合", "🌍 全球军政与地缘战略", "🇨🇳 国内政经与战略动态"], horizontal=True, key="brief_scope")
        c_btn1, c_btn2, c_btn3, c_btn4 = st.columns(4)
        with c_btn1:
            if st.button("🧠 生成/更新今日深度内参", type="primary", use_container_width=True):
                if consume_llm():
                    with st.spinner("AI 正在撰写深度内参..."):
                        pool = core.build_daily_news_pool(scope)
                        st.session_state["deep_report"] = core.generate_deep_daily_report(pool, scope)
                        st.session_state["deep_report_scope"] = scope
        with c_btn2:
            if not READONLY and st.session_state.get("deep_report"):
                if st.button("📥 保存到侧边栏历史库", use_container_width=True):
                    with st.spinner("保存中..."):
                        save_scope = st.session_state.get("deep_report_scope", scope)
                        save_res = core.save_deep_report_to_history(st.session_state["deep_report"], save_scope)
                        if save_res == "success":
                            st.success("✅ 已保存到侧边栏历史归档！")
                            time.sleep(1)
                            st.rerun()
                        else:
                            st.error(f"❌ 保存失败: {save_res}")
        with c_btn3:
            current_report = st.session_state.get("deep_report") or (internals[0].get("summary") if internals else "")
            if current_report:
                brief_md = core.make_brief_markdown("全球军政与国内政经深度内参", filtered_all, current_report)
                st.download_button("📥 导出内参 Markdown", data=brief_md, file_name=f"daily_brief_{datetime.now().strftime('%Y%m%d')}.md", mime="text/markdown", use_container_width=True, key="dl_daily_brief_md")
        with c_btn4:
            current_report = st.session_state.get("deep_report") or (internals[0].get("summary") if internals else "")
            if current_report:
                docx_bytes = core.make_docx_bytes("全球军政与国内政经深度内参", filtered_all, current_report)
                st.download_button("📄 导出内参 Word", data=docx_bytes, file_name=f"daily_brief_{datetime.now().strftime('%Y%m%d')}.docx", mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", use_container_width=True, key="dl_daily_brief_docx")

        current_report = st.session_state.get("deep_report") or (internals[0].get("summary") if internals else "")
        if current_report:
            render_excel_export_button(
                "全球军政与国内政经深度内参", filtered_all[:100], current_report,
                ledger_rows=core.fetch_ledger(100), key_suffix="daily_brief_excel"
            )
            render_formal_report_actions(filtered_all[:30], "全球军政与国内政经深度内参", current_report, key_suffix="daily_brief")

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
                    st.session_state["domestic_live_data"] = core.fetch_domestic_news_now()
                    st.session_state["dom_page"] = 1
        with col_dom2:
            if st.session_state.get("domestic_live_data"):
                if st.button("🗑️ 清除临时抓取", use_container_width=True):
                    st.session_state.pop("domestic_live_data", None)
                    st.rerun()
        if st.session_state.get("domestic_live_data"):
            render_paged_results(st.session_state["domestic_live_data"], prefix="domestic", show_similarity=False, page_key="dom_page", export_title="国内快讯简报")
        else:
            domestic_news = [it for it in filtered_all if re.search(r"[\u4e00-\u9fff]", str(it.get("title", "")))]
            if domestic_news:
                render_paged_results(domestic_news, prefix="domestic_db", show_similarity=False, page_key="dom_db_page", export_title="国内快讯简报")
            else:
                st.info("数据库暂无国内快讯，请点击上方按钮抓取。")

elif nav == "🇯🇵 日本全动态":
    st.subheader("🇯🇵 日本全动态（政军经外 · 六大板块独立中心）")
    jp_db_items = [it for it in all_data if it.get("region_tag") == "日本" or it.get("topic_tag") == "日本动态"]
    jp_db_items.sort(key=lambda x: core.item_time(x).timestamp() if core.item_time(x) else 0, reverse=True)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("库内日本情报数", len(jp_db_items))
    c2.metric("六大板块数", len(core.JAPAN_SECTIONS))
    c3.metric("今日日本新增", sum(1 for it in jp_db_items if datetime.now().strftime("%Y-%m-%d") in str(it.get("published_at", ""))))
    c4.metric("最近入库", str(jp_db_items[0].get("published_at", ""))[:16] if jp_db_items else "未知")
    st.divider()

    with st.container(border=True):
        st.markdown("**⚡ 快捷操作**")
        b1, b2, b3 = st.columns(3)
        with b1:
            if st.button("🔄 一键抓取日本全部 6 大板块", type="primary", use_container_width=True, key="btn_jp_all_top"):
                with st.spinner("正在抓取日本 6 大板块中英双语资讯..."):
                    for sec_name in core.JAPAN_SECTIONS.keys():
                        sec_key = f"jp_sec_{core.stable_key(sec_name)}"
                        st.session_state[sec_key] = core.fetch_japan_section(sec_name)
                        st.session_state[f"{sec_key}_page"] = 1
        with b2:
            if st.button("🧠 生成日本专题深度内参", use_container_width=True, key="btn_jp_report"):
                if consume_llm():
                    with st.spinner("正在汇总日本六大板块并生成深度专题内参..."):
                        jp_pool = jp_db_items[:25] if len(jp_db_items) >= 8 else core.fetch_japan_comprehensive()
                        st.session_state["jp_report"] = core.generate_japan_report(jp_pool)
        with b3:
            if st.button("📥 导出库内日本专题简报", use_container_width=True, key="btn_jp_export"):
                if jp_db_items:
                    brief_md = core.make_brief_markdown("日本全动态专题情报简报", jp_db_items[:30])
                    st.download_button("下载日本简报 Markdown", data=brief_md, file_name=f"japan_brief_{datetime.now().strftime('%Y%m%d')}.md", mime="text/markdown", use_container_width=True, key="dl_jp_md")
                else:
                    st.info("库内暂无日本情报，请先抓取。")

    auto_jp_report = None
    auto_jp_time = ""
    for item in internals:
        if "日本" in str(item.get("topic", "")):
            auto_jp_report = str(item.get("summary", ""))
            auto_jp_time = str(item.get("time", ""))
            break
    if not auto_jp_report and st.session_state.get("jp_report"):
        auto_jp_report = st.session_state["jp_report"]

    if st.session_state.get("jp_report") or auto_jp_report:
        report_to_show = st.session_state.get("jp_report") or auto_jp_report
        with st.container(border=True):
            st.markdown("### 📄 日本专题深度内参")
            if auto_jp_time and not st.session_state.get("jp_report"):
                st.caption(f"来自后台自动生成归档：{auto_jp_time}")
            st.markdown(report_to_show)
            render_confidence_badges(report_to_show)
            if not READONLY and st.session_state.get("jp_report"):
                if st.button("📌 保存日本专题内参到历史库", key="btn_jp_save_report", use_container_width=True):
                    res = core.save_deep_report_to_history(st.session_state["jp_report"], "🇯🇵 日本全动态")
                    if res == "success":
                        st.success("✅ 已保存到侧边栏历史归档！")
                        time.sleep(1)
                        st.rerun()
                    else:
                        st.error(f"❌ 保存失败: {res}")
            render_excel_export_button("日本全动态专题深度内参", jp_db_items[:100], report_to_show, key_suffix="jp_report_excel")
            render_formal_report_actions(jp_db_items[:30] if jp_db_items else [], "日本全动态专题深度内参", report_to_show, key_suffix="jp_report")

    st.divider()
    if jp_db_items:
        st.markdown("**📊 库内日本整体趋势**")
        dates = [core.item_time(it).date() for it in jp_db_items if core.item_time(it)]
        if dates:
            jpdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
            jfig = px.area(jpdf, x="date", y="数量", color_discrete_sequence=["#ef4444"])
            jfig.update_layout(height=200, margin=dict(l=0, r=0, t=10, b=0), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"))
            st.plotly_chart(jfig, use_container_width=True)

    st.markdown("### 🗂️ 六大板块追踪")
    jp_tabs = st.tabs(list(core.JAPAN_SECTIONS.keys()))
    for sec_tab, sec_name in zip(jp_tabs, core.JAPAN_SECTIONS.keys()):
        with sec_tab:
            sec_key = f"jp_sec_{core.stable_key(sec_name)}"
            col_sec1, col_sec2 = st.columns([1, 2])
            with col_sec1:
                if st.button(f"🔄 抓取 {sec_name}", key=f"btn_jp_{core.stable_key(sec_name)}", use_container_width=True):
                    with st.spinner(f"正在抓取 {sec_name}..."):
                        st.session_state[sec_key] = core.fetch_japan_section(sec_name)
                        st.session_state[f"{sec_key}_page"] = 1
            with col_sec2:
                st.caption(f"板块关键词：{core.JAPAN_SECTIONS[sec_name][0]}")

            if sec_key in st.session_state:
                sec_arts = st.session_state[sec_key]
                if not sec_arts:
                    st.info("该板块暂无最新情报，可稍后再试。")
                else:
                    render_paged_results(sec_arts, prefix=f"jp_{core.stable_key(sec_name)}", show_similarity=False, page_key=f"{sec_key}_page", export_title=f"{sec_name} 日本专题情报简报")
            elif jp_db_items:
                st.caption("当前展示库内已入库的日本相关情报（可按需点击上方抓取最新）：")
                render_paged_results(jp_db_items, prefix=f"jp_db_{core.stable_key(sec_name)}", show_similarity=False, page_key=f"jp_db_{core.stable_key(sec_name)}_page", export_title="日本全动态专题情报简报")
            else:
                st.info("点击上方按钮抓取该板块最新中英双语情报。")

elif nav == "🧩 事件聚合与验证":
    st.subheader("🧩 事件自动聚合与多源验证")
    filtered_agg = core.apply_filters(all_data, filter_days, selected_sources, min_level_rank, sort_by)
    if not filtered_agg:
        st.info("当前筛选条件下暂无可用于聚合的情报数据。")
    else:
        clusters = core.cluster_news(filtered_agg, max_clusters=10)
        multi_src_cnt = sum(1 for cl in clusters if len({core.extract_media(x.get("title", ""), x.get("source", "")) for x in cl["items"]}) >= 2)
        c1, c2, c3 = st.columns(3)
        c1.metric("参与聚合情报数", len(filtered_agg))
        c2.metric("聚合事件簇数", len(clusters))
        c3.metric("多源交叉事件数", multi_src_cnt)
        st.divider()

        for ci, cl in enumerate(clusters):
            cluster_titles = [x.get("title", "") for x in cl["items"] if x.get("title")]
            if not cluster_titles:
                continue
            translated_cluster_titles = core.translate_titles(tuple(cluster_titles[:8]))
            main_zh = translated_cluster_titles[0] if translated_cluster_titles else cluster_titles[0]
            cluster_sources_en = sorted({core.extract_media(x.get("title", ""), x.get("source", "")) for x in cl["items"]})
            cluster_sources_zh = [core.zh_source_name(s) for s in cluster_sources_en]
            timeline_items = sorted(cl["items"], key=lambda x: core.item_time(x).timestamp() if core.item_time(x) else 0)
            times = [str(x.get("published_at", ""))[:16] for x in timeline_items if x.get("published_at")]
            ck = core.stable_key(f"cluster_page_{ci}_{str(cluster_titles[:2])}")
            with st.container(border=True):
                st.markdown(f"#### 🧩 事件聚合 #{ci+1}：{main_zh}")
                if main_zh != cluster_titles[0]:
                    st.caption(f"原文标题：{cluster_titles[0]}")
                st.caption(f"相关信源数：{len(cluster_sources_zh)} | 首现：{min(times) if times else '未知'} | 最新：{max(times) if times else '未知'}")
                st.markdown("**涉及信源：** " + "、".join(cluster_sources_zh[:8]))
                with st.expander("🕒 查看事件时间线（中文标题 + 英文原文）"):
                    for idx_t, t_item in enumerate(timeline_items[:10]):
                        t_en = t_item.get("title", "")
                        t_zh = t_item.get("title_zh") or (translated_cluster_titles[idx_t] if idx_t < len(translated_cluster_titles) else t_en)
                        t_time = str(t_item.get("published_at") or t_item.get("seendate") or "")[:16]
                        t_src = core.zh_source_name(core.extract_media(t_en, t_item.get("source", "")))
                        st.markdown(f"- **{t_time}** | {t_src} | {t_zh}")
                        if t_zh != t_en:
                            st.caption(f"  原文：{t_en}")
                cross_key = f"cluster_cross_{ck}"
                if st.button("🕵️‍♂️ 对该事件进行多源交叉研判", key=f"btn_cluster_{ci}_{ck}"):
                    if consume_llm():
                        with st.spinner("正在多源交叉研判..."):
                            st.session_state[cross_key] = core.analyze_multi_source(main_zh, tuple(translated_cluster_titles[:6]) if translated_cluster_titles else tuple(cluster_titles[:6]))
                if cross_key in st.session_state:
                    with st.container(border=True):
                        st.markdown(st.session_state[cross_key])
                        render_confidence_badges(st.session_state[cross_key])

elif nav == "🎯 重点追踪":
    st.subheader("🎯 重点人物、国内议题与全球核心赛道追踪")
    st.caption("🇯🇵 日本全动态已升级为顶部独立一级导航。")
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
        tk = f"track_{core.stable_key(title)}"
        with st.container(border=True):
            c_title, c_btn = st.columns([3, 1])
            with c_title:
                st.subheader(title)
            with c_btn:
                if st.button("🔄 获取最新情报", key=f"btn_{core.stable_key(title)}", use_container_width=True):
                    with st.spinner("抓取中..."):
                        st.session_state[tk] = core.fetch_google_rss(query, is_cn=is_cn, max_records=8)
                        st.session_state[f"{tk}_page"] = 1
            if tk in st.session_state:
                arts = st.session_state[tk]
                if not arts:
                    st.info("暂无相关最新情报。")
                else:
                    dates = [core.parse_time(a.get("seendate") or a.get("published_at")).date() for a in arts if core.parse_time(a.get("seendate") or a.get("published_at"))]
                    if dates:
                        tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                        tfig = px.bar(tdf, x="date", y="数量", title="专题热度趋势", color_discrete_sequence=["#10b981"])
                        tfig.update_layout(height=180, margin=dict(l=0, r=0, t=30, b=0), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"))
                        st.plotly_chart(tfig, use_container_width=True)
                    render_paged_results(arts, prefix=f"topic_{core.stable_key(title)}", show_similarity=False, page_key=f"{tk}_page", export_title=f"{title} 专题情报简报")

elif nav == "🌐 实时检索":
    st.subheader("🌐 国内/全球实时检索（原文 + 智能研判）")
    default_live_q = st.session_state.get("live_query", "中国 经济 OR 科技 OR 政策")
    gdelt_keyword = st.text_input("🔍 检索关键词", value=default_live_q, key="live_query_input")
    if st.button("🚀 开始抓取", type="primary", use_container_width=True, key="btn_live_search"):
        st.session_state["live_query"] = gdelt_keyword
        with st.spinner("正在实时抓取..."):
            res_cn = core.fetch_google_rss(gdelt_keyword, is_cn=True, max_records=12)
            if not res_cn:
                res_cn = core.fetch_google_rss(gdelt_keyword, is_cn=False, max_records=12)
            st.session_state["live_results"] = res_cn
            st.session_state["live_page"] = 1
    if st.session_state.get("live_results"):
        render_paged_results(st.session_state["live_results"], prefix="live", show_similarity=False, page_key="live_page", export_title="实时检索专业简报")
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
                    kw = core.clean_query_for_supabase(query_text)
                    results = []
                    if core.BASE_URL and kw:
                        try:
                            r = core.SESSION.get(f"{core.BASE_URL}/news?select=*&or=(title.ilike.*{kw}*,title_zh.ilike.*{kw}*,content.ilike.*{kw}*,summary.ilike.*{kw}*)&limit=30", headers=core.HEADERS, timeout=12)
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
                    model = core.get_embedding_model()
                    if model and core.BASE_URL:
                        try:
                            embedding = list(model.embed([query_text]))[0].tolist()
                            r = core.SESSION.post(f"{core.BASE_URL}/rpc/match_news", headers=core.HEADERS, json={"query_embedding": embedding, "match_threshold": 0.12, "match_count": 25}, timeout=12)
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
                    results, fallback = core.hybrid_search(query_text)
                    st.session_state["sem_results"] = results
                    st.session_state["sem_show_sim"] = any("similarity" in it for it in results)
                    st.session_state["sem_fallback"] = fallback
                st.session_state["sem_page"] = 1
    if st.session_state.get("sem_fallback"):
        st.warning(st.session_state["sem_fallback"])
    if st.session_state.get("sem_results"):
        render_paged_results(st.session_state["sem_results"], prefix="sem", show_similarity=st.session_state.get("sem_show_sim", False), page_key="sem_page", export_title="语义检索专业简报")
    else:
        st.info("请输入检索词并点击开始搜索。")

elif nav == "💬 AI 情报参谋":
    st.subheader("💬 AI 情报参谋（带引用来源的 RAG）")
    st.write("直接向我提问，我会基于数据库情报回答，并给出 `[1][2]` 引用来源。")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    QUICK_PROMPTS = [
        "今日全球核心风险是什么？",
        "日本最新政军经动态",
        "国内最新政策与经济重点",
        "全球 AI 算力与半导体动态",
    ]
    st.markdown("**⚡ 快捷提问：**")
    q_cols = st.columns(len(QUICK_PROMPTS))
    for qi, q_text in enumerate(QUICK_PROMPTS):
        with q_cols[qi]:
            if st.button(q_text, key=f"quick_q_{qi}", use_container_width=True):
                st.session_state["assistant_prompt_to_run"] = q_text

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("citations"):
                with st.expander("📎 引用来源"):
                    for c in msg["citations"]:
                        st.markdown(f"**[{c['idx']}] {c['title']}**  \n{c['source']} | {c['time']}  \n[原文链接]({c['url']})")

    prompt = st.chat_input("例如：最近国内有哪些重要政策和经济动向？")
    if not prompt:
        prompt = st.session_state.pop("assistant_prompt_to_run", None)

    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("正在混合检索并生成带引用的研判..."):
                result = core.rag_answer(prompt, st.session_state.messages[:-1])
                answer_text = result.get("answer", "未获得回答。")
                citations = result.get("citations", [])
                st.markdown(answer_text)
                render_confidence_badges(answer_text)
                if citations:
                    with st.expander("📎 引用来源（点击可打开原文）"):
                        for c in citations:
                            st.markdown(f"**[{c['idx']}] {c['title']}**  \n{c['source']} | {c['time']}  \n[原文链接]({c['url']})")
            st.session_state.messages.append({
                "role": "assistant",
                "content": answer_text,
                "citations": citations
            })

elif nav == "📒 判断台账与回测":
    st.subheader("📒 判断台账与研判回测")
    ledger_data = core.fetch_ledger(100)
    if not ledger_data:
        st.info("暂无判断台账记录。请先在任意情报卡片点击『🧠 智能研判』，再点『📌 存入判断台账』。")
    else:
        now = datetime.now()
        due_list = []
        for row in ledger_data:
            row["_is_overdue"] = False
            if row.get("status") == "待验证":
                remind_after = core.parse_time(row.get("remind_after"))
                if remind_after:
                    now_cmp = datetime.now(remind_after.tzinfo) if remind_after.tzinfo else now
                    if now_cmp >= remind_after and not row.get("notified_due"):
                        row["_is_overdue"] = True
                        due_list.append(row)
                    row["_due_ts"] = remind_after.timestamp()
                    continue
                created = core.parse_time(row.get("created_at"))
                tw = str(row.get("time_window", ""))
                days = 7
                if "1-3" in tw or "1-3月" in tw:
                    days = 90
                elif "长期" in tw:
                    days = 365
                if created:
                    now_cmp = datetime.now(created.tzinfo) if created.tzinfo else now
                    if now_cmp >= created + timedelta(days=days):
                        row["_is_overdue"] = True
                        due_list.append(row)
                    row["_due_ts"] = created.timestamp() + days * 86400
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
        c3.metric("已到期待验证", len(due_list))
        c4.metric("已验证", verified)
        c5.metric("证伪", falsified)
        c6.metric("准确率", f"{acc:.1f}%")
        if due_list:
            st.warning(f"🔔 有 {len(due_list)} 条判断已到时间窗口，请验证或点击『⏰ 延后 7 天提醒』。")

        render_excel_export_button("判断台账与回测", [], "", ledger_rows=ledger_data, key_suffix="ledger_excel")

        st.divider()
        sorted_rows = sorted(ledger_data, key=lambda x: (0 if x.get("_is_overdue") else 1, x.get("_due_ts", 0)))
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
            hint = str(row.get("verification_hint") or "")
            created = str(row.get("created_at", ""))[:16].replace("T", " ")
            remind_after = str(row.get("remind_after", ""))[:16].replace("T", " ")
            is_overdue = row.get("_is_overdue", False)

            badge_cls = "badge-high" if conf == "高" else ("badge-mid" if conf == "中" else "badge-low")
            status_cls = "badge-src-lv4" if status == "已验证" else ("badge-high" if status == "证伪" else ("badge-mid" if status == "部分正确" else "badge-low"))
            with st.container(border=True):
                st.markdown(f"**{title}**")
                badges = [
                    f'<span class="badge {badge_cls}">置信度：{conf or "未知"}</span>',
                    f'<span class="badge badge-low">紧迫度：{urg or "未知"}</span>',
                    f'<span class="badge badge-low">窗口：{win or "未知"}</span>',
                    f'<span class="badge {status_cls}">状态：{status}</span>'
                ]
                if is_overdue:
                    badges.append('<span class="badge badge-high">🔔 已到期，请验证</span>')
                if remind_after and status == "待验证":
                    badges.append(f'<span class="badge badge-low">下次提醒：{remind_after}</span>')
                st.markdown("".join(badges), unsafe_allow_html=True)
                st.caption(f"来源：{src} | 创建：{created}")
                with st.expander("查看研判全文"):
                    st.markdown(assess)

                if hint:
                    st.markdown(f'<div class="hint-box">🧪 <b>自动验证建议：</b>{hint}</div>', unsafe_allow_html=True)
                elif is_overdue:
                    st.caption("暂无自动验证建议，可点击下方『🧪 生成验证建议』。")

                c_a, c_b, c_c, c_d, c_e = st.columns([1, 2, 1, 1, 1])
                with c_a:
                    if url:
                        st.link_button("🔗 原文", url, use_container_width=True)
                with c_b:
                    if not READONLY:
                        new_status = st.selectbox("更新验证状态", ["待验证", "已验证", "证伪", "部分正确"], index=["待验证", "已验证", "证伪", "部分正确"].index(status) if status in ["待验证", "已验证", "证伪", "部分正确"] else 0, key=f"ledger_status_{lid}")
                    else:
                        st.caption(f"当前状态：{status}（只读不可修改）")
                with c_c:
                    if not READONLY:
                        if st.button("保存状态", key=f"ledger_save_{lid}", use_container_width=True):
                            ok = core.update_ledger_status(lid, new_status)
                            if ok:
                                st.success("✅ 已更新")
                                time.sleep(0.5)
                                st.rerun()
                            else:
                                st.error("❌ 更新失败")
                with c_d:
                    if not READONLY and status == "待验证":
                        if st.button("⏰ 延后7天", key=f"ledger_snooze_{lid}", use_container_width=True):
                            ok = core.snooze_ledger(lid, 7)
                            if ok:
                                st.success("✅ 已延后 7 天提醒")
                                time.sleep(0.5)
                                st.rerun()
                            else:
                                st.error("❌ 延后失败")
                with c_e:
                    if not READONLY:
                        if st.button("🧪 生成验证建议", key=f"ledger_hint_{lid}", use_container_width=True):
                            if consume_llm():
                                with st.spinner("正在结合最新相关情报生成验证建议..."):
                                    new_hint = ver.generate_verification_hint(row)
                                    if lid and new_hint:
                                        ver.update_verification_hint(lid, new_hint)
                                    st.success("✅ 验证建议已生成")
                                    time.sleep(0.5)
                                    st.rerun()

elif nav == "🏷️ 实体档案":
    st.subheader("🏷️ 实体档案与关联追踪")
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
            title_zh = str(it.get("title_zh", "")).lower()
            ents = core.parse_entities(it.get("entities"))
            ent_hit = any(q_lower in str(e.get("text", "")).lower() for e in ents)
            if ent_hit or q_lower in title or q_lower in title_zh:
                matched.append(it)
        if not matched:
            st.warning(f"暂未找到与「{q}」相关的情报。")
        else:
            matched_sorted = sorted(matched, key=lambda x: core.item_time(x).timestamp() if core.item_time(x) else 0, reverse=True)
            st.success(f"与「{q}」相关的情报共 {len(matched_sorted)} 条")
            dates = [core.item_time(it).date() for it in matched_sorted if core.item_time(it)]
            if dates:
                tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                fig = px.bar(tdf, x="date", y="数量", title=f"「{q}」热度趋势", color_discrete_sequence=["#3b82f6"])
                fig.update_layout(height=220, margin=dict(l=0, r=0, t=30, b=0), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"))
                st.plotly_chart(fig, use_container_width=True)
            co_entities = {}
            for it in matched_sorted:
                for e in core.parse_entities(it.get("entities")):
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
            render_paged_results(matched_sorted, prefix=f"entity_{core.stable_key(q)}", show_similarity=False, page_key="entity_page", export_title=f"{q} 实体档案情报简报")

elif nav == "📮 订阅管理":
    st.subheader("📮 专题订阅管理")
    st.caption("订阅会驱动 GitHub Actions 自动推送『订阅命中』情报到企业微信；同一条情报不会重复推送。")

    st.markdown("### 🧩 预设专题模板（一键创建）")
    templates = ver.list_templates()
    if not READONLY:
        t_cols = st.columns(min(3, len(templates)) if templates else 1)
        for idx_t, (tpl_key, tpl) in enumerate(templates):
            col = t_cols[idx_t % len(t_cols)]
            with col:
                with st.container(border=True):
                    st.markdown(f"**{tpl['name']}**")
                    st.caption(f"关键词：{tpl['keywords'][:60]}...")
                    st.caption(f"主题：{tpl['topic_tags']} | 区域：{tpl['region_tags']}")
                    if st.button(f"➕ 创建「{tpl_key}」订阅", key=f"btn_tpl_{core.stable_key(tpl_key)}", use_container_width=True):
                        ok = ver.create_template_subscription(tpl_key, enabled=True, push_enabled=True)
                        if ok:
                            st.success("✅ 模板订阅已创建")
                            time.sleep(0.6)
                            st.rerun()
                        else:
                            st.error("❌ 创建失败，请检查 subscriptions 表权限")
    else:
        st.caption("只读模式下不可创建模板订阅。")

    st.divider()

    with st.container(border=True):
        st.markdown("**➕ 手动新增订阅**")
        sub_name = st.text_input("订阅名称", placeholder="例如：日本防卫动态", key="sub_name")
        sub_keywords = st.text_input("关键词（逗号分隔）", placeholder="例如：自卫队, 防卫省, 军费", key="sub_keywords")
        sub_topics = st.text_input("主题标签（逗号分隔，空=不限）", placeholder="例如：日本动态, 大国与欧美", key="sub_topics")
        sub_regions = st.text_input("区域标签（逗号分隔，空=不限）", placeholder="例如：日本, 中国, 中东", key="sub_regions")
        c1, c2, c3 = st.columns(3)
        with c1:
            sub_min_rank = st.selectbox("最低信源等级", [1, 2, 3, 4], index=0, format_func=lambda x: {1: "1-聚合/其他", 2: "2-主流媒体及以上", 3: "3-通讯社/官方", 4: "4-仅官方"}[x])
        with c2:
            sub_push = st.checkbox("开启微信推送", value=True, key="sub_push")
        with c3:
            sub_enabled = st.checkbox("启用订阅", value=True, key="sub_enabled")

        if not READONLY:
            if st.button("➕ 保存新订阅", type="primary", use_container_width=True):
                if not sub_name.strip():
                    st.warning("请填写订阅名称")
                else:
                    ok = core.save_subscription(sub_name, sub_keywords, sub_topics, sub_regions, sub_min_rank, sub_push, sub_enabled)
                    if ok:
                        st.success("✅ 订阅已保存")
                        time.sleep(0.6)
                        st.rerun()
                    else:
                        st.error("❌ 保存订阅失败，请检查 subscriptions 表与权限")
        else:
            st.caption("只读模式下不可新增订阅。")

    st.divider()
    st.markdown("**📋 现有订阅**")
    subs = core.fetch_subscriptions()
    if not subs:
        st.info("暂无订阅。")
    else:
        for sub in subs:
            sid = sub.get("id")
            with st.container(border=True):
                st.markdown(f"**{sub.get('name', '未命名')}**")
                st.markdown(
                    f'<span class="badge badge-low">启用：{sub.get("enabled")}</span>'
                    f'<span class="badge badge-low">推送：{sub.get("push_enabled")}</span>'
                    f'<span class="badge badge-mid">最低信源等级：{sub.get("min_level_rank")}</span>'
                    f'<span class="badge badge-low">自动研判：{sub.get("auto_assess", True)}</span>',
                    unsafe_allow_html=True
                )
                st.caption(f"关键词：{sub.get('keywords') or '不限'} | 主题：{sub.get('topic_tags') or '不限'} | 区域：{sub.get('region_tags') or '不限'}")
                if not READONLY:
                    if st.button("🗑️ 删除此订阅", key=f"del_sub_{sid}", use_container_width=True):
                        ok = core.delete_subscription(sid)
                        if ok:
                            st.success("✅ 已删除")
                            time.sleep(0.5)
                            st.rerun()
                        else:
                            st.error("❌ 删除失败")

elif nav == "📈 推送与审计":
    st.subheader("📈 推送日志与系统审计")
    st.caption("查看推送去重台账、突发/订阅推送统计、自动验证建议覆盖情况与系统健康。")

    push_logs = fetch_push_logs(100)
    burst_cnt = sum(1 for x in push_logs if "burst" in str(x.get("push_type", "")))
    sub_cnt = sum(1 for x in push_logs if "sub" in str(x.get("push_type", "")))
    subs_all = core.fetch_subscriptions()
    auto_assess_cnt = sum(1 for s in subs_all if s.get("auto_assess", True))
    ledger_all = core.fetch_ledger(100)
    hint_cover = sum(1 for r in ledger_all if str(r.get("verification_hint") or "").strip())

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("推送日志总数", len(push_logs))
    c2.metric("突发警报推送", burst_cnt)
    c3.metric("订阅命中推送", sub_cnt)
    c4.metric("已启用订阅数", sum(1 for s in subs_all if s.get("enabled")))

    c5, c6 = st.columns(2)
    c5.metric("自动研判订阅数", auto_assess_cnt)
    c6.metric("判断验证建议覆盖", f"{hint_cover} / {len(ledger_all)}")
    st.divider()

    st.markdown("**🗂️ 最近推送记录（去重台账 push_logs）**")
    if not push_logs:
        st.info("暂无推送记录。")
    else:
        df_logs = pd.DataFrame(push_logs)
        display_cols = [c for c in ["pushed_at", "push_type", "title", "item_key"] if c in df_logs.columns]
        if display_cols:
            df_logs = df_logs[display_cols].rename(columns={
                "pushed_at": "推送时间",
                "push_type": "推送类型",
                "title": "标题",
                "item_key": "去重键"
            })
            st.dataframe(df_logs, use_container_width=True, hide_index=True)

    st.divider()
    st.markdown("**🛡️ 系统健康与安全审计**")
    st.write(f"- 库内情报总数：**{len(all_data)}**")
    st.write(f"- 今日 AI 调用估算：**{st.session_state.llm_calls} / {MAX_DAILY_LLM}**")
    st.write(f"- 判断台账待验证：**{pending_cnt}** 条，已到期：**{len(due_rows)}** 条")
    if gh_status:
        st.write(f"- GitHub Actions 最近运行：**{gh_status.get('conclusion')}**（{gh_status.get('updated_at')}）")
        if gh_status.get("url"):
            st.link_button("查看 Actions 运行日志", gh_status["url"])
    else:
        st.write("- GitHub Actions 状态获取失败/限流")

    st.warning("如密钥曾在截图或公开渠道暴露，请立即轮换 Supabase Key、DeepSeek API Key 和 WECOM_WEBHOOK。")
