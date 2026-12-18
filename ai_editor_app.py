import os
import re
import math
import time
import html
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

# 注入 Secrets（只加载环境变量，不导入重型模块）
try:
    for k in ["SUPABASE_URL", "SUPABASE_KEY", "WECOM_WEBHOOK", "DEEPSEEK_API_KEY", "SITE_URL"]:
        if k in st.secrets:
            os.environ[k] = str(st.secrets[k]).strip()
except Exception:
    pass

# ================= 登录必须在重型模块导入前 =================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "login_fails" not in st.session_state:
    st.session_state.login_fails = 0
if "lock_until" not in st.session_state:
    st.session_state.lock_until = 0

if not st.session_state.logged_in:
    st.title("🔐 全球政军情报指挥中心 - 访问受限")
    if time.time() < st.session_state.lock_until:
        st.error("❌ 登录失败次数过多，请稍后再试。")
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
                    st.error("❌ 错误次数过多，锁定 60 秒。")
                else:
                    st.error("❌ 密码错误。")
    st.stop()

# ================= 登录后才导入重型模块 =================
import plotly.express as px
import streamlit.components.v1 as components
from jobs import intel_core as core

core.init_runtime()

ro = str(st.query_params.get("readonly", "")).lower() in ["1", "true", "yes"]
if "readonly_mode" not in st.session_state:
    st.session_state.readonly_mode = ro
READONLY = bool(st.session_state.get("readonly_mode", False))

st.markdown("""<style>
.hero-title{font-size:2rem;font-weight:800;color:#1E3A8A}
.hero-sub{color:#64748b;margin:4px 0 10px;font-size:.92rem}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:.74rem;font-weight:600;margin-right:5px;margin-top:4px;border:1px solid transparent}
.badge-high{background:#fee2e2;color:#991b1b;border-color:#fca5a5}
.badge-mid{background:#fef3c7;color:#92400e;border-color:#fcd34d}
.badge-low{background:#e2e8f0;color:#475569;border-color:#cbd5e1}
.badge-src-lv4{background:#d1fae5;color:#065f46;border-color:#6ee7b7}
.badge-src-lv3{background:#dbeafe;color:#1e40af;border-color:#93c5fd}
.badge-src-lv2{background:#ede9fe;color:#5b21b6;border-color:#c4b5fd}
.badge-src-lv1{background:#f1f5f9;color:#475569;border-color:#cbd5e1}
.tag-entity{background:#e2e8f0;color:#475569;padding:2px 8px;border-radius:12px;font-size:.78em;margin-right:5px;display:inline-block;margin-top:5px}
.hint-box{background:#f0fdf4;border:1px solid #bbf7d0;color:#166534;padding:8px 10px;border-radius:8px;font-size:.9em;margin-top:6px}
</style>""", unsafe_allow_html=True)

MAX_DAILY_LLM = 150
if "llm_calls" not in st.session_state:
    st.session_state.llm_calls = 0


def consume_llm():
    if st.session_state.llm_calls >= MAX_DAILY_LLM:
        st.error("⚠️ 今日 AI 调用达到上限。")
        return False
    st.session_state.llm_calls += 1
    return True


# ================= 数据加载缓存 + 容错 =================
@st.cache_data(ttl=300, show_spinner=False)
def load_dashboard_data():
    news = core.fetch_all_news(200)
    history = core.fetch_history()
    internals_local = [i for i in history if not str(i.get("topic", "")).startswith("[快讯]")]
    try:
        due_local, pending_local = core.get_due_ledger_summary(False)
    except Exception:
        due_local, pending_local = [], 0
    try:
        gh_local = core.get_gh_status()
    except Exception:
        gh_local = None
    return news, history, internals_local, due_local, pending_local, gh_local


try:
    all_data, history_data, internals, due_rows, pending_cnt, gh_status = load_dashboard_data()
except Exception as e:
    st.error(f"数据加载失败，稍后重试: {e}")
    all_data, history_data, internals = [], [], []
    due_rows, pending_cnt, gh_status = [], 0, None

sources_list = sorted({str(x.get("source", "")) for x in all_data if x.get("source")})[:30] if all_data else []

with st.sidebar:
    st.header("📊 系统监控")
    st.caption(f"库内：{len(all_data)} 条 | AI调用：{st.session_state.llm_calls}/{MAX_DAILY_LLM}")
    if gh_status:
        st.caption(f"Actions：{gh_status.get('conclusion')} | {gh_status.get('updated_at')}")
        if gh_status.get("url"):
            st.link_button("查看 Actions", gh_status["url"], use_container_width=True)
    if due_rows:
        st.warning(f"🔔 判断台账 {len(due_rows)} 条到期")
    st.divider()
    st.header("🎛️ 筛选")
    filter_days = st.select_slider("时间范围", options=[0, 1, 3, 7, 14, 30, 90], value=0, format_func=lambda x: "全部" if x == 0 else f"近{x}天")
    selected_sources = st.multiselect("信源", sources_list, default=[])
    min_rank = {"全部": 0, "主流媒体及以上": 2, "通讯社/官方": 3, "仅官方": 4}[st.selectbox("最低信源等级", ["全部", "主流媒体及以上", "通讯社/官方", "仅官方"])]
    sort_by = st.selectbox("排序", ["最新优先", "热度优先", "相关性优先"])
    page_size = st.selectbox("每页条数", [5, 10, 20], index=1)
    st.checkbox("🔗 只读分享模式", key="readonly_mode")
    READONLY = bool(st.session_state.get("readonly_mode", False))
    if not READONLY and st.button("🔔 测试企业微信", use_container_width=True):
        st.success("已发送" if core.send_to_wecom("### 🔔 测试\n> 微信通道正常") == "success" else "发送失败")
    if st.button("🚪 退出登录", use_container_width=True):
        st.session_state.logged_in = False
        st.rerun()


def render_conf(text):
    meta = core.parse_assessment_meta(text)
    b = []
    if meta["confidence"]:
        b.append(f'<span class="badge badge-high">置信度：{meta["confidence"]}</span>')
    if meta["urgency"]:
        b.append(f'<span class="badge badge-mid">紧迫度：{meta["urgency"]}</span>')
    if meta["time_window"]:
        b.append(f'<span class="badge badge-low">窗口：{meta["time_window"]}</span>')
    if b:
        st.markdown("".join(b), unsafe_allow_html=True)


def render_formal(items, title, report="", key_prefix=None):
    if not items:
        return
    hc = core.make_formal_html_report(title, items[:30], report or "")
    tk = key_prefix or core.stable_key(f"{title}|{report[:20]}")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            "🌐 下载正式 HTML",
            data=hc.encode("utf-8"),
            file_name=f"report_{core.stable_key(title)}.html",
            mime="text/html",
            use_container_width=True,
            key=f"dl_html_{tk}",
        )
    with c2:
        if st.button(
            "👁️ 预览正式 HTML",
            key=f"prev_html_btn_{tk}",
            use_container_width=True,
        ):
            st.session_state[f"html_{tk}"] = hc
    if f"html_{tk}" in st.session_state:
        components.html(st.session_state[f"html_{tk}"], height=650, scrolling=True)


def render_card(it, prefix="item", show_sim=False, zh_title=None):
    raw = str(it.get("title", "无标题")).replace("\n", " ").strip()
    zh = zh_title or it.get("title_zh") or (core.translate_titles((raw,))[0] if raw else raw)
    src = it.get("source", "未知")
    url = it.get("url", "")
    pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
    ents = core.parse_entities(it.get("entities"))
    src_info = core.get_source_level(raw, src)
    k = core.stable_key(f"{prefix}|{raw}|{url}")
    with st.container(border=True):
        st.subheader(f"📰 {zh}")
        if zh and zh != raw:
            st.caption(f"原文：{raw}")
        badges = f'<span class="badge {src_info["css"]}">{src_info["label"]} · {src_info["media"]}</span><span class="badge badge-low">来源：{src}</span>'
        if it.get("mil_equip_type"):
            badges += f'<span class="badge badge-mid">装备：{it.get("mil_equip_type")}</span>'
        if it.get("mil_location"):
            badges += f'<span class="badge badge-low">位置：{it.get("mil_location")}</span>'
        if show_sim and it.get("similarity") is not None:
            badges += f'<span class="badge badge-high">匹配 {float(it["similarity"])*100:.1f}%</span>'
        st.markdown(badges, unsafe_allow_html=True)
        st.caption(f"🕒 {pub or '未知'}")
        if it.get("mil_next_move"):
            st.warning(f"🧭 **下一步预测：** {it['mil_next_move']} | 🎯 **针对目标：** {it.get('mil_target', '待研判')}")
        if it.get("summary"):
            st.info(f"🤖 **摘要：** {it['summary']}")
        if ents:
            st.markdown("".join([f'<span class="tag-entity">{e.get("text")}({e.get("label")})</span>' for e in ents[:10]]), unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            if url:
                st.link_button("🔗 原文", url, use_container_width=True)
        ak = f"assess_{k}"
        with c2:
            if st.button("🧠 智能研判", key=f"btn_a_{k}", use_container_width=True, type="primary") and consume_llm():
                with st.spinner("正在研判并预测下一步动向与针对目标..."):
                    txt, _ = core.fetch_article_content_with_cache(url, raw)
                    st.session_state[ak] = core.generate_smart_assessment(raw, txt or it.get("summary", ""), src, url)
        with c3:
            if st.button("🕵️‍♂️ 多源验证", key=f"btn_c_{k}", use_container_width=True) and consume_llm():
                with st.spinner("正在多源验证..."):
                    rel = core.fetch_google_rss(zh[:50], True, 5) or core.fetch_google_rss(zh[:50], False, 5)
                    st.session_state[f"cross_{k}"] = core.analyze_multi_source(zh, tuple([raw] + [x.get("title", "") for x in rel[:5]]))
        with c4:
            if not READONLY and st.button("📱 微信", key=f"btn_p_{k}", use_container_width=True):
                st.success("已推送" if core.send_to_wecom(f"【情报】{zh}\n> {it.get('summary','')[:150]}\n[原文]({url})") == "success" else "推送失败")
        if ak in st.session_state:
            with st.container(border=True):
                st.markdown(st.session_state[ak])
                render_conf(st.session_state[ak])
                if not READONLY and st.button("📌 存入判断台账", key=f"btn_l_{k}", use_container_width=True):
                    ok = core.save_assessment_to_ledger(it, st.session_state[ak])
                    st.success("✅ 已存入台账" if ok else "❌ 保存失败")
        if f"cross_{k}" in st.session_state:
            with st.container(border=True):
                st.markdown("### 📊 多源交叉验证")
                st.markdown(st.session_state[f"cross_{k}"])


def render_paged(items, prefix, show_sim=False, page_key=None, export_title="专业简报", allow_push=True):
    pk = page_key or f"page_{prefix}"
    filtered = core.apply_filters(items, filter_days, selected_sources, min_rank, sort_by)
    if not filtered:
        st.info("当前筛选条件下暂无结果。")
        return
    max_p = max(1, math.ceil(len(filtered) / page_size))
    page = min(st.session_state.get(pk, 1), max_p)
    st.session_state[pk] = page
    st.caption(f"共 {len(filtered)} 条 | 第 {page}/{max_p} 页")
    c1, c2, c3 = st.columns([1, 2, 1])
    with c1:
        if st.button("⬅️ 上一页", key=f"prev_{pk}", use_container_width=True):
            st.session_state[pk] = max(1, page - 1)
            st.rerun()
    with c3:
        if st.button("下一页 ➡️", key=f"next_{pk}", use_container_width=True):
            st.session_state[pk] = min(max_p, page + 1)
            st.rerun()
    with c2:
        st.download_button(
            "📥 Markdown",
            core.make_brief_markdown(export_title, filtered[:30]),
            f"{prefix}.md",
            use_container_width=True,
            key=f"dl_md_{prefix}",
        )
        st.download_button(
            "📄 Word",
            core.make_docx_bytes(export_title, filtered[:30]),
            f"{prefix}.docx",
            use_container_width=True,
            key=f"dl_docx_{prefix}",
        )
        st.download_button(
            "📊 Excel",
            core.make_excel_bytes(export_title, filtered[:100]),
            f"{prefix}.xlsx",
            use_container_width=True,
            key=f"dl_xlsx_{prefix}",
        )
    render_formal(filtered[:30], export_title, key_prefix=f"fmt_{prefix}")
    start = (page - 1) * page_size
    page_items = filtered[start:start + page_size]
    missing = [i for i, it in enumerate(page_items) if not it.get("title_zh") and re.search(r"[a-zA-Z]{4,}", str(it.get("title", "")))]
    zh_list = core.translate_titles(tuple([str(page_items[i].get("title", "")).strip() for i in missing])) if missing else []
    zh_map = {missing[i]: zh_list[i] for i in range(min(len(missing), len(zh_list)))}
    for i, it in enumerate(page_items):
        render_card(it, f"{prefix}_{start + i}", show_sim, it.get("title_zh") or zh_map.get(i))


def render_mil_map(items):
    rows = core.build_mil_map_items(items)
    if not rows:
        st.info("暂无可定位的装备/航母/舰艇坐标数据，请先抓取装备调动情报。")
        return
    df = pd.DataFrame(rows)
    type_colors = {"航母": "#dc2626", "舰艇": "#2563eb", "潜艇": "#7c3aed", "战机": "#f59e0b", "导弹": "#db2777", "部队/调动": "#059669"}
    fig = px.scatter_geo(
        df, lat="lat", lon="lon", text="equip_name", hover_name="title",
        color="equip_type", color_discrete_map=type_colors, projection="natural earth"
    )
    fig.update_traces(marker=dict(size=13, line=dict(width=1, color="#ffffff")))
    fig.update_layout(
        height=520, margin=dict(l=0, r=0, t=30, b=0),
        title=dict(text="全球装备与调动态势", font=dict(size=16, color="#1e293b")),
        geo=dict(bgcolor="rgba(0,0,0,0)", showland=True, landcolor="#e2e8f0",
                 showocean=True, oceancolor="#f8fafc", showcountries=True,
                 countrycolor="#cbd5e1", showcoastlines=True, coastlinecolor="#94a3b8", showframe=False),
        paper_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155")
    )
    st.plotly_chart(fig, use_container_width=True)
    st.markdown("**📋 装备当前位置与下一步预测明细**")
    show_df = df[["equip_type", "equip_name", "location", "lat", "lon", "next_move", "target", "time", "source"]].rename(columns={
        "equip_type": "类型", "equip_name": "装备", "location": "当前位置", "lat": "纬度", "lon": "经度",
        "next_move": "下一步预测", "target": "针对目标", "time": "时间", "source": "来源"
    })
    st.dataframe(show_df, use_container_width=True, hide_index=True)


st.markdown('<div class="hero-title">🌍 全球政军情报指挥中心</div><div class="hero-sub">航母/舰艇/导弹/战机当前位置地图 · 下一步动向预测 · 针对目标研判 · 日本六板块 · 多源验证 · 台账回测</div>', unsafe_allow_html=True)

NAV = ["📊 情报大屏", "🛳️ 装备与调动", "🇯🇵 日本全动态", "🎯 重点追踪", "🌐 实时检索", "🛰️ AI 语义检索", "💬 AI 参谋", "📒 判断台账", "🏷️ 实体档案", "📮 订阅管理", "📈 推送审计"]
nav = st.radio("导航", NAV, horizontal=True, key="main_nav", label_visibility="collapsed")

if nav == "📊 情报大屏":
    filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)

    # ================= 第一个框：真正的【全球情报分析】 =================
    with st.container(border=True):
        st.subheader("📈 全球情报分析")
        if not filtered:
            st.info("当前筛选条件下暂无情报数据。")
        else:
            today_str = datetime.now().strftime("%Y-%m-%d")
            today_new = sum(1 for x in filtered if today_str in str(x.get("published_at", "")))
            src_cnt = len({str(x.get("source", "")) for x in filtered if x.get("source")})
            st.caption(f"共 {len(filtered)} 条情报 | 今日新增 {today_new} | 覆盖信源 {src_cnt}")

            scope = st.radio(
                "分析范围",
                ["🌍 全球+国内综合", "🌍 全球军政与地缘战略", "🇨🇳 国内政经与战略动态"],
                horizontal=True,
                key="global_analysis_scope"
            )
            c1, c2 = st.columns(2)
            with c1:
                if st.button("🧠 生成/更新全球情报分析", type="primary", use_container_width=True, key="btn_gen_global_report") and consume_llm():
                    with st.spinner("正在生成全球情报分析..."):
                        st.session_state["deep_report"] = core.generate_deep_daily_report(filtered, scope)
            with c2:
                if not READONLY and st.session_state.get("deep_report") and st.button("📥 保存历史库", use_container_width=True, key="btn_save_global_report"):
                    core.save_deep_report_to_history(st.session_state["deep_report"], scope)
                    st.success("已保存")
                    st.rerun()

            rep = st.session_state.get("deep_report") or (internals[0].get("summary") if internals else "")
            if rep:
                st.markdown("#### 🧭 全球情报分析研判")
                st.download_button(
                    "📥 分析 Markdown",
                    core.make_brief_markdown("全球情报分析", filtered, rep),
                    "global_intel.md",
                    use_container_width=True,
                    key="dl_md_global_report",
                )
                st.download_button(
                    "📄 分析 Word",
                    core.make_docx_bytes("全球情报分析", filtered, rep),
                    "global_intel.docx",
                    use_container_width=True,
                    key="dl_docx_global_report",
                )
                render_formal(filtered[:30], "全球情报分析", rep, key_prefix="global_report_formal")
                st.markdown(rep)
                render_conf(rep)

            with st.expander("📊 全球情报趋势 / 主题分布 / 区域分布", expanded=False):
                dates = [core.item_time(it).date() for it in filtered if core.item_time(it)]
                if dates:
                    tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                    st.plotly_chart(px.area(tdf, x="date", y="数量", title="全球情报趋势"), use_container_width=True)

                topic_counts, region_counts = {}, {}
                for it in filtered:
                    tt = it.get("topic_tag") or it.get("category") or "综合情报"
                    rt = it.get("region_tag") or it.get("region") or "全球"
                    topic_counts[tt] = topic_counts.get(tt, 0) + 1
                    region_counts[rt] = region_counts.get(rt, 0) + 1

                col_t, col_r = st.columns(2)
                with col_t:
                    tpdf = pd.DataFrame([{"主题": k, "数量": v} for k, v in sorted(topic_counts.items(), key=lambda x: -x[1])[:10]])
                    if not tpdf.empty:
                        st.plotly_chart(px.bar(tpdf, x="数量", y="主题", orientation="h", title="情报主题分布"), use_container_width=True)
                with col_r:
                    rpdf = pd.DataFrame([{"区域": k, "数量": v} for k, v in sorted(region_counts.items(), key=lambda x: -x[1])[:10]])
                    if not rpdf.empty:
                        st.plotly_chart(px.bar(rpdf, x="数量", y="区域", orientation="h", title="情报区域分布"), use_container_width=True)

            st.markdown("#### 📋 全球情报分析明细")
            render_paged(filtered, "global_intel", export_title="全球情报分析")

    # ================= 第二个独立框：单独放【航母/舰艇/导弹/战机】 =================
    with st.container(border=True):
        st.subheader("🗺️ 全球航母 / 舰艇 / 导弹 / 战机位置与下一步预测地图")

        mil_filtered = [
            x for x in filtered
            if x.get("topic_tag") == "军事装备与调动"
            or x.get("mil_location")
            or re.search(
                r"航母|舰艇|驱逐舰|潜艇|战机|导弹|军演|军事部署|军事调动|carrier|warship|submarine|missile",
                str(x.get("title", "")) + " " + str(x.get("title_zh", "")),
                re.I,
            )
        ] if filtered else []

        mil_map_rows = core.build_mil_map_items(mil_filtered[:30]) if mil_filtered else []
        mil_cnt = sum(1 for x in filtered if x.get("topic_tag") == "军事装备与调动") if filtered else 0

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("装备调动情报", mil_cnt)
        m2.metric("可定位平台/态势", len(mil_map_rows))
        m3.metric("航母/舰艇/潜艇", sum(1 for r in mil_map_rows if str(r.get("equip_type", "")) in ["航母", "舰艇", "潜艇"]))
        m4.metric("导弹/战机/其他", sum(1 for r in mil_map_rows if str(r.get("equip_type", "")) not in ["航母", "舰艇", "潜艇"]))

        render_mil_map(mil_filtered[:30])

    st.divider()
    with st.expander("⚡ 国内快讯", expanded=False):
        if st.button("🔄 抓取国内快讯", type="primary", use_container_width=True, key="btn_fetch_dom"):
            st.session_state["dom_data"] = core.fetch_domestic_news_now()
        if st.session_state.get("dom_data"):
            render_paged(st.session_state["dom_data"], "dom", export_title="国内快讯")

elif nav == "🛳️ 装备与调动":
    st.subheader("🛳️ 全球航母 / 舰艇 / 导弹 / 战机与军事装备调动")
    if st.button("🔄 立即抓取全球军事装备与调动最新情报", type="primary", use_container_width=True, key="btn_fetch_mil"):
        with st.spinner("正在抓取全球航母/舰艇/导弹/战机/装备调动..."):
            st.session_state["mil_live"] = core.fetch_military_equipment_news()
    db_mil = [it for it in all_data if it.get("topic_tag") == "军事装备与调动" or it.get("mil_location")]
    if not db_mil:
        db_mil = [
            it for it in all_data
            if re.search(r"航母|舰艇|驱逐舰|潜艇|战机|导弹|军演|军事部署|军事调动|carrier|warship|submarine|missile",
                         str(it.get("title", "")) + " " + str(it.get("title_zh", "")), re.I)
        ]
    active = st.session_state.get("mil_live") or db_mil
    if active:
        render_mil_map(active[:30])
    if st.session_state.get("mil_live"):
        st.success(f"实时抓取到 {len(st.session_state['mil_live'])} 条装备与调动情报")
        render_paged(st.session_state["mil_live"], "mil_live", export_title="全球装备与调动实时简报")
    elif db_mil:
        st.caption(f"库内已有 {len(db_mil)} 条装备与调动情报：")
        render_paged(db_mil, "mil_db", export_title="全球军事装备与调动简报")
    else:
        st.info("暂无装备调动情报，请点击上方按钮抓取。")

elif nav == "🇯🇵 日本全动态":
    st.subheader("🇯🇵 日本全动态（六大板块）")
    jp_db = [it for it in all_data if it.get("region_tag") == "日本" or it.get("topic_tag") == "日本动态"]
    if st.button("🔄 一键抓取日本六大板块", type="primary", use_container_width=True, key="btn_fetch_jp_all"):
        with st.spinner("抓取日本六大板块..."):
            st.session_state["jp_all"] = core.fetch_japan_comprehensive()
    jp_tabs = st.tabs(list(core.JAPAN_SECTIONS.keys()))
    for tab, sec in zip(jp_tabs, core.JAPAN_SECTIONS.keys()):
        with tab:
            if st.button(f"🔄 抓取 {sec}", key=f"btn_jp_{core.stable_key(sec)}", use_container_width=True):
                st.session_state[f"jp_{core.stable_key(sec)}"] = core.fetch_japan_section(sec)
            if f"jp_{core.stable_key(sec)}" in st.session_state:
                render_paged(st.session_state[f"jp_{core.stable_key(sec)}"], f"jp_{core.stable_key(sec)}", export_title=f"{sec} 简报")
            elif st.session_state.get("jp_all"):
                render_paged(st.session_state["jp_all"], f"jp_all_{core.stable_key(sec)}", export_title="日本全动态")
            elif jp_db:
                render_paged(jp_db, f"jp_db_{core.stable_key(sec)}", export_title="日本库内动态")

elif nav == "🎯 重点追踪":
    st.subheader("🎯 重点人物与议题追踪")
    targets = [
        ("🛳️ 航母/舰艇/导弹/战机/装备调动", "(aircraft carrier OR carrier strike group OR warship OR destroyer OR submarine OR fighter jet OR missile OR troop deployment OR military movement)", False),
        ("🇺🇸 美国总统/白宫", '"US President" OR "Donald Trump" OR "White House"', False),
        ("🇷🇺 普京/俄罗斯", '"Vladimir Putin" OR Kremlin', False),
        ("💻 AI算力/半导体", '"AI computing" OR "AI chips" OR semiconductor', False),
        ("🇨🇳 国内政策/国防", '中国 政策 OR 国防部 OR 解放军 OR 台海', True)
    ]
    for title, q, is_cn in targets:
        tk = f"tr_{core.stable_key(title)}"
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            with c1:
                st.subheader(title)
            with c2:
                if st.button("🔄 抓取", key=f"btn_{tk}", use_container_width=True):
                    st.session_state[tk] = core.fetch_google_rss(q, is_cn, 8)
            if tk in st.session_state:
                render_paged(st.session_state[tk], tk, export_title=title)

elif nav == "🌐 实时检索":
    st.subheader("🌐 实时检索（含装备调动与预测）")
    q = st.text_input("关键词", "航母 OR 导弹 OR 战机 OR 军事部署")
    if st.button("🚀 抓取", type="primary", use_container_width=True, key="btn_fetch_live"):
        st.session_state["live_res"] = core.fetch_google_rss(q, True, 12) or core.fetch_google_rss(q, False, 12)
    if st.session_state.get("live_res"):
        render_paged(st.session_state["live_res"], "live", export_title="实时检索简报")

elif nav == "🛰️ AI 语义检索":
    st.subheader("🛰️ AI 混合检索")
    q = st.text_input("输入检索词", placeholder="例如：航母位置、导弹部署、台海战机、军事调动")
    if st.button("🚀 搜索", type="primary", key="btn_sem_search") and q.strip():
        res, fb = core.hybrid_search(q)
        if fb:
            st.warning(fb)
        st.session_state["sem_res"] = res
    if st.session_state.get("sem_res"):
        render_paged(st.session_state["sem_res"], "sem", show_sim=True, export_title="语义检索简报")

elif nav == "💬 AI 参谋":
    st.subheader("💬 AI 情报参谋（带引用与下一步预测）")
    if "messages" not in st.session_state:
        st.session_state.messages = []
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m.get("citations"):
                with st.expander("📎 引用来源"):
                    for c in m["citations"]:
                        st.markdown(f"**[{c['idx']}] {c['title']}** | {c['source']} | {c['time']} | [原文]({c['url']})")
    prompt = st.chat_input("例如：福特号航母现在在哪？下一步去哪？针对谁？")
    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            res = core.rag_answer(prompt, st.session_state.messages[:-1])
            st.markdown(res["answer"])
            if res.get("citations"):
                with st.expander("📎 引用来源"):
                    for c in res["citations"]:
                        st.markdown(f"**[{c['idx']}] {c['title']}** | {c['source']} | {c['time']} | [原文]({c['url']})")
        st.session_state.messages.append({"role": "assistant", "content": res["answer"], "citations": res.get("citations", [])})

elif nav == "📒 判断台账":
    st.subheader("📒 判断台账与回测")
    rows = core.fetch_ledger(100)
    if not rows:
        st.info("暂无判断台账。")
    for r in rows[:50]:
        lid = r.get("id")
        with st.container(border=True):
            st.markdown(f"**{r.get('title', '')}**")
            st.caption(f"状态：{r.get('status')} | 置信度：{r.get('confidence')} | 窗口：{r.get('time_window')}")
            if r.get("verification_hint"):
                st.markdown(f'<div class="hint-box">🧪 验证建议：{r["verification_hint"]}</div>', unsafe_allow_html=True)
            with st.expander("查看研判全文"):
                st.markdown(str(r.get("assessment", "")))
            if not READONLY:
                ns = st.selectbox(
                    "更新状态", ["待验证", "已验证", "证伪", "部分正确"],
                    index=["待验证", "已验证", "证伪", "部分正确"].index(r.get("status", "待验证")) if r.get("status") in ["待验证", "已验证", "证伪", "部分正确"] else 0,
                    key=f"st_{lid}"
                )
                if st.button("保存", key=f"sv_{lid}"):
                    core.update_ledger_status(lid, ns)
                    st.rerun()
                if st.button("⏰ 延后7天", key=f"sn_{lid}"):
                    core.snooze_ledger(lid, 7)
                    st.rerun()

elif nav == "🏷️ 实体档案":
    st.subheader("🏷️ 实体档案")
    q = st.text_input("实体名称", "航母")
    if q.strip():
        ql = q.lower()
        matched = [
            it for it in all_data
            if ql in str(it.get("title", "")).lower()
            or ql in str(it.get("title_zh", "")).lower()
            or any(ql in str(e.get("text", "")).lower() for e in core.parse_entities(it.get("entities")))
        ]
        if matched:
            render_paged(matched, "entity", export_title=f"{q} 实体档案")
        else:
            st.warning("未找到相关情报。")

elif nav == "📮 订阅管理":
    st.subheader("📮 订阅管理")
    if not READONLY:
        nm = st.text_input("订阅名称", placeholder="例如：全球航母导弹调动")
        kw = st.text_input("关键词", placeholder="航母, 导弹, 战机, 军事调动")
        tp = st.text_input("主题标签", placeholder="军事装备与调动")
        rg = st.text_input("区域标签", placeholder="全球")
        if st.button("➕ 保存订阅", type="primary", key="btn_save_sub"):
            if core.save_subscription(nm, kw, tp, rg, 2, True, True):
                st.success("✅ 已保存")
                st.rerun()
    st.divider()
    for s in core.fetch_subscriptions():
        with st.container(border=True):
            st.markdown(f"**{s.get('name')}** | 启用：{s.get('enabled')} | 关键词：{s.get('keywords')}")
            if not READONLY and st.button("🗑️ 删除", key=f"del_sub_{s.get('id')}"):
                core.delete_subscription(s.get("id"))
                st.rerun()

elif nav == "📈 推送审计":
    st.subheader("📈 推送与系统审计")
    logs = []
    if core.BASE_URL:
        try:
            logs = core.SESSION.get(f"{core.BASE_URL}/push_logs?select=*&order=pushed_at.desc&limit=100", headers=core.HEADERS, timeout=10).json()
        except Exception:
            pass
    st.metric("推送日志数", len(logs))
    if logs:
        st.dataframe(pd.DataFrame(logs), use_container_width=True)
    st.caption(f"库内情报：{len(all_data)} | 待验证台账：{pending_cnt} | 到期：{len(due_rows)}")
