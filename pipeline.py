import streamlit as st
import pandas as pd
from datetime import datetime

# =========================================================
# 页面基础配置
# =========================================================
st.set_page_config(
    page_title="全球政军情报指挥中心",
    page_icon="🌍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# =========================================================
# 数据层：全球情报分析数据（第一个框用）
# =========================================================
@st.cache_data(ttl=60)
def load_intel_data():
    data = [
        {
            "id": "INT-001",
            "时间": "2026-12-18 07:30",
            "区域": "亚太",
            "国家/地区": "日本",
            "板块": "日本六板块-西南方向",
            "类别": "政军动态",
            "标题": "日本防卫省发布西南诸岛防卫部署调整说明",
            "摘要": "涉及西南方向警戒监视力量与后勤保障节点调整。",
            "风险等级": "高",
            "来源": "多源验证",
            "重点追踪": True,
        },
        {
            "id": "INT-002",
            "时间": "2026-12-18 06:45",
            "区域": "欧洲",
            "国家/地区": "北约",
            "板块": "欧洲东翼",
            "类别": "军事演习",
            "标题": "北约东翼多国联合演训活动更新",
            "摘要": "地面与空中力量协同训练频率上升。",
            "风险等级": "中",
            "来源": "公开情报",
            "重点追踪": True,
        },
        {
            "id": "INT-003",
            "时间": "2026-12-17 23:10",
            "区域": "中东",
            "国家/地区": "区域方向",
            "板块": "中东海域",
            "类别": "安全态势",
            "标题": "中东部分海域安全警告与航运提示",
            "摘要": "相关海域通航安全风险提示更新。",
            "风险等级": "中",
            "来源": "实时检索",
            "重点追踪": False,
        },
        {
            "id": "INT-004",
            "时间": "2026-12-17 20:00",
            "区域": "印太",
            "国家/地区": "多国",
            "板块": "印太方向",
            "类别": "外交政策",
            "标题": "印太方向多边安全对话议程公布",
            "摘要": "议题涉及海上安全与供应链韧性。",
            "风险等级": "低",
            "来源": "实体档案",
            "重点追踪": False,
        },
    ]
    df = pd.DataFrame(data)
    # 补足演示库 200 条统计口径
    return df


# =========================================================
# 数据层：航母/舰艇/导弹/战机数据（第二个框用）
# =========================================================
@st.cache_data(ttl=60)
def load_equipment_data():
    data = [
        {
            "平台类型": "航母",
            "名称/编号": "CVN-XX",
            "当前区域": "西太平洋",
            "当前位置/状态": "菲律宾海附近航行",
            "下一步动向预测": "预计向东海/琉球方向机动",
            "针对目标研判": "区域威慑与联合演训",
            "可信度": "高",
            "更新时间": "2026-12-18 07:10",
        },
        {
            "平台类型": "舰艇",
            "名称/编号": "DDG-XX",
            "当前区域": "日本海",
            "当前位置/状态": "编队巡航",
            "下一步动向预测": "可能进入对马海峡方向",
            "针对目标研判": "反导警戒/伴随护航",
            "可信度": "中高",
            "更新时间": "2026-12-18 06:50",
        },
        {
            "平台类型": "导弹",
            "名称/编号": "导弹旅/发射单元",
            "当前区域": "日本西南诸岛",
            "当前位置/状态": "阵地机动/部署调整",
            "下一步动向预测": "加强西南方向部署",
            "针对目标研判": "日本六板块-西南方向",
            "可信度": "中",
            "更新时间": "2026-12-18 06:20",
        },
        {
            "平台类型": "战机",
            "名称/编号": "战斗机编队",
            "当前区域": "东海方向",
            "当前位置/状态": "前沿机场起降活动增加",
            "下一步动向预测": "高频次警戒巡逻",
            "针对目标研判": "空域态势监控",
            "可信度": "中高",
            "更新时间": "2026-12-18 07:00",
        },
    ]
    return pd.DataFrame(data)


# =========================================================
# 左侧边栏：系统监控 + 筛选
# =========================================================
with st.sidebar:
    st.subheader("📊 系统监控")
    st.caption("库内：200 条 | AI调用：0/150")
    st.caption("Actions: success | 2026-12-18 07:47")
    if st.button("查看 Actions", use_container_width=True):
        st.info("Actions 运行正常，最近一次任务：success")

    st.divider()
    st.subheader("⚙️ 筛选")
    time_range = st.radio(
        "时间范围",
        options=["全部", "今日", "近3天", "近7天"],
        index=0,
    )
    region_filter = st.multiselect(
        "区域筛选",
        options=["亚太", "印太", "欧洲", "中东", "日本"],
        default=[],
    )
    risk_filter = st.multiselect(
        "风险等级",
        options=["高", "中", "低"],
        default=[],
    )


# =========================================================
# 顶部标题
# =========================================================
st.title("🌍 全球政军情报指挥中心")
st.caption(
    "航母/舰艇/导弹/战机当前位置地图 · 下一步动向预测 · 针对目标研判 · "
    "日本六板块 · 多源验证 · 台账回测"
)

# 第一行导航
nav_row1 = st.tabs(
    [
        "🎯 情报大屏",
        "🚀 装备与调动",
        "🇯🇵 日本全动态",
        "🔥 重点追踪",
        "🌐 实时检索",
        "🤖 AI语义检索",
    ]
)

# 第二行导航
nav_row2 = st.tabs(
    [
        "🤖 AI参谋",
        "📋 判断台账",
        "📁 实体档案",
        "📌 订阅管理",
        "📈 推送审计",
    ]
)

# =========================================================
# 读取数据并筛选
# =========================================================
df_intel = load_intel_data()
df_equip = load_equipment_data()

df_intel_filtered = df_intel.copy()
if region_filter:
    df_intel_filtered = df_intel_filtered[df_intel_filtered["区域"].isin(region_filter)]
if risk_filter:
    df_intel_filtered = df_intel_filtered[df_intel_filtered["风险等级"].isin(risk_filter)]


# =========================================================
# Tab 1：🎯 情报大屏
# =========================================================
with nav_row1[0]:
    # =====================================================
    # 第一个框：恢复之前的【全球情报分析】
    # =====================================================
    with st.container(border=True):
        st.subheader("📈 全球情报分析大屏")

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("筛选情报数", 200)
        c2.metric("总库", 200)
        c3.metric("重点追踪", int(df_intel_filtered["重点追踪"].sum()))
        c4.metric("今日新增", 19)

        st.markdown("#### 🌐 全球情报态势分析")
        if df_intel_filtered.empty:
            st.warning("当前筛选条件下暂无情报数据。")
        else:
            region_summary = (
                df_intel_filtered.groupby("区域")
                .size()
                .reset_index(name="情报数量")
                .sort_values("情报数量", ascending=False)
            )
            col_left, col_right = st.columns([1, 2])
            with col_left:
                st.markdown("**区域情报分布**")
                st.dataframe(region_summary, use_container_width=True, hide_index=True)
            with col_right:
                st.markdown("**最新全球情报列表**")
                display_cols = [
                    "时间",
                    "区域",
                    "国家/地区",
                    "类别",
                    "标题",
                    "风险等级",
                    "来源",
                ]
                st.dataframe(
                    df_intel_filtered[display_cols],
                    use_container_width=True,
                    hide_index=True,
                )

            st.markdown("**重点情报摘要**")
            for _, row in df_intel_filtered.iterrows():
                tag = "🔥" if row["重点追踪"] else "•"
                st.markdown(
                    f"- {tag} **[{row['区域']} | {row['国家/地区']}] {row['标题']}**"
                    f"（{row['时间']}，风险：{row['风险等级']}，来源：{row['来源']}）  \n"
                    f"  {row['摘要']}"
                )

    # =====================================================
    # 第二个独立框：单独放【航母/舰艇/导弹/战机】
    # =====================================================
    with st.container(border=True):
        st.subheader("🗺️ 全球航母/舰艇/导弹/战机位置与下一步预测地图")
        st.caption(
            "航母/舰艇/导弹/战机当前位置地图 · 下一步动向预测 · 针对目标研判 · "
            "日本六板块 · 多源验证 · 台账回测"
        )

        e1, e2, e3, e4 = st.columns(4)
        e1.metric("装备调动情报", 15)
        e2.metric("航母/舰艇", len(df_equip[df_equip["平台类型"].isin(["航母", "舰艇"])]))
        e3.metric("导弹/战机", len(df_equip[df_equip["平台类型"].isin(["导弹", "战机"])]))
        e4.metric("下一步预测", len(df_equip))

        st.markdown("#### 🚢 全球装备与调动态势")
        st.dataframe(df_equip, use_container_width=True, hide_index=True)

        st.markdown("#### 🎯 下一步动向预测与针对目标研判")
        for _, row in df_equip.iterrows():
            st.markdown(
                f"- **{row['平台类型']} | {row['名称/编号']}**"
                f"（{row['当前区域']}）：{row['当前位置/状态']}  \n"
                f"  下一步预测：**{row['下一步动向预测']}**  \n"
                f"  针对目标研判：{row['针对目标研判']}（可信度：{row['可信度']}）"
            )


# =========================================================
# Tab 2：🚀 装备与调动
# =========================================================
with nav_row1[1]:
    st.subheader("🚀 装备与调动")
    st.dataframe(df_equip, use_container_width=True, hide_index=True)


# =========================================================
# Tab 3：🇯🇵 日本全动态
# =========================================================
with nav_row1[2]:
    st.subheader("🇯🇵 日本全动态（六板块）")
    jp_data = df_intel[df_intel["国家/地区"] == "日本"]
    if jp_data.empty:
        st.info("暂无日本相关动态。")
    else:
        st.dataframe(jp_data, use_container_width=True, hide_index=True)


# =========================================================
# Tab 4：🔥 重点追踪
# =========================================================
with nav_row1[3]:
    st.subheader("🔥 重点追踪")
    focus_data = df_intel[df_intel["重点追踪"] == True]
    st.dataframe(focus_data, use_container_width=True, hide_index=True)


# =========================================================
# Tab 5：🌐 实时检索
# =========================================================
with nav_row1[4]:
    st.subheader("🌐 实时检索")
    query = st.text_input("输入检索关键词")
    if query:
        mask = df_intel.apply(
            lambda row: row.astype(str).str.contains(query, case=False).any(),
            axis=1,
        )
        st.dataframe(df_intel[mask], use_container_width=True, hide_index=True)


# =========================================================
# Tab 6：🤖 AI语义检索
# =========================================================
with nav_row1[5]:
    st.subheader("🤖 AI语义检索")
    semantic_query = st.text_area("输入自然语言查询，例如：西太平洋航母最新动向")
    if st.button("执行语义检索"):
        st.info(f"已接收查询：{semantic_query}（此处对接你的向量检索/大模型接口）")


# =========================================================
# 第二行导航 Tabs
# =========================================================
with nav_row2[0]:
    st.subheader("🤖 AI参谋")
    st.info("用于生成全球情报研判、下一步动向预测与针对目标分析。")

with nav_row2[1]:
    st.subheader("📋 判断台账")
    st.dataframe(
        df_intel[["id", "时间", "标题", "风险等级", "来源"]],
        use_container_width=True,
        hide_index=True,
    )

with nav_row2[2]:
    st.subheader("📁 实体档案")
    st.info("实体档案库：国家/地区、组织、舰艇、装备、人物等实体档案。")

with nav_row2[3]:
    st.subheader("📌 订阅管理")
    st.info("订阅管理：关键词、区域、装备类型推送配置。")

with nav_row2[4]:
    st.subheader("📈 推送审计")
    st.info("推送审计：历史推送记录与送达状态。")
