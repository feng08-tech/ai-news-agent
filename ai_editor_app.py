# app.py
# 全球政军情报指挥中心 - 完整 Streamlit 代码
# 运行: streamlit run app.py

import os
import re
import json
import time
from datetime import datetime, timedelta
from difflib import SequenceMatcher

import streamlit as st
import requests

# =========================================================
# 1. 页面基础配置
# =========================================================
st.set_page_config(
    page_title="全球政军情报指挥中心",
    page_icon="🌐",
    layout="wide",
    initial_sidebar_state="expanded",
)

# 尝试读取 secrets / 环境变量
def get_secret(key, default=""):
    try:
        return st.secrets.get(key, os.getenv(key, default))
    except Exception:
        return os.getenv(key, default)

LLM_API_KEY = get_secret("LLM_API_KEY", "")
LLM_BASE_URL = get_secret("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_MODEL = get_secret("LLM_MODEL", "gpt-4o-mini")
WECOM_WEBHOOK = get_secret("WECOM_WEBHOOK", "")

# =========================================================
# 2. 全局状态
# =========================================================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = True

if "report_date" not in st.session_state:
    st.session_state.report_date = datetime.now().strftime("%Y年%m月%d日")

if "intel_period" not in st.session_state:
    today = datetime.now()
    yesterday = today - timedelta(days=1)
    st.session_state.intel_period = (
        f"{yesterday.strftime('%Y-%m-%d')}至{today.strftime('%Y-%m-%d')}"
    )

if "political_report" not in st.session_state:
    st.session_state.political_report = None

if "equipment_report" not in st.session_state:
    st.session_state.equipment_report = None

if "dashboard_data" not in st.session_state:
    st.session_state.dashboard_data = None

# =========================================================
# 3. 情报过滤与去重工具
# =========================================================
EQUIPMENT_KEYWORDS = [
    "航母", "舰艇", "驱逐舰", "护卫舰", "巡洋舰", "潜艇", "两栖舰",
    "导弹", "弹道导弹", "巡航导弹", "高超音速", "防空系统", "反舰导弹",
    "战机", "战斗机", "轰炸机", "预警机", "运输机", "F-35", "F-16",
    "JAS-39", "鹰狮", "歼-", "苏-", "舰载机", "编队位置", "航迹",
    "部署基地", "调动路线", "打击群", "航母战斗群"
]

POLITICAL_DIMENSIONS = [
    ("大国博弈与联盟政治", "聚焦大国关系、联盟体系内部博弈、安全承诺与战略协调，不写具体装备位置调动。"),
    ("区域热点与外交斡旋", "聚焦地区冲突政治解决、外交谈判、峰会声明、斡旋进程与红线信号。"),
    ("内政变化与政策传导", "聚焦选举、内阁改组、制裁法案、财政/能源/供应链政策及其外溢影响。"),
]

def has_equipment_content(text: str) -> bool:
    if not text:
        return False
    return any(k in text for k in EQUIPMENT_KEYWORDS)

def sanitize_political_text(text: str) -> str:
    """
    对政治情报做后处理：
    如果出现装备位置/调动类词句，直接删掉对应句子，避免污染政治分析。
    实际生产中建议配合二次重写，这里做兜底。
    """
    if not text:
        return ""
    sentences = re.split(r"(?<=[。！？；])", text)
    kept = []
    for s in sentences:
        if not s.strip():
            continue
        if has_equipment_content(s):
            continue
        kept.append(s.strip())
    cleaned = "".join(kept)
    if len(cleaned) < 30:
        cleaned = "该条政治研判已过滤装备调动类细节，请重新聚焦外交、政策与联盟政治维度。"
    return cleaned

def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a or "", b or "").ratio()

def deduplicate_judgments(judgments, threshold=0.72):
    """
    三个研判小项去重：如果文本高度相似，则保留置信度高/更完整的一条。
    """
    result = []
    for item in judgments:
        text = item.get("content", "") + item.get("judgment", "")
        dup = False
        for kept in result:
            kept_text = kept.get("content", "") + kept.get("judgment", "")
            if similarity(text, kept_text) >= threshold:
                dup = True
                break
        if not dup:
            result.append(item)
    return result

# =========================================================
# 4. LLM 调用层
# =========================================================
def call_llm(system_prompt: str, user_prompt: str, temperature: float = 0.4) -> str:
    """
    兼容 OpenAI 格式接口。没有配置 API Key 时返回空字符串，走演示数据。
    """
    if not LLM_API_KEY:
        return ""

    url = LLM_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": LLM_MODEL,
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=90)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        st.warning(f"LLM 调用失败，已切换演示数据：{e}")
        return ""

# =========================================================
# 5. 演示数据（保证无 Key 也能看到正确分栏效果）
# =========================================================
def get_demo_political_report():
    return {
        "title": "全球政治与战略情报深度内参",
        "report_time": st.session_state.report_date,
        "classification": "内部参考",
        "period": st.session_state.intel_period,
        "judgments": [
            {
                "index": "研判一",
                "region": "欧洲-北欧",
                "dimension": "大国博弈与联盟政治",
                "title": "北欧多国推进联合空防协调，反映北约北翼政治互信与指挥整合提速",
                "confidence": "中高",
                "content": (
                    "瑞典、挪威、丹麦、芬兰近期围绕联合空防协调机制密集磋商，核心意义在于"
                    "北约北翼政治互信与危机决策链条的整合，而非单一装备数量变化。四国在"
                    "情报共享、预警协同与联合指挥授权上的政治让步，表明北欧安全政策正从"
                    "各自防御转向区域集体威慑。后续需关注议会授权、预算分摊以及北欧与"
                    "美欧指挥体系之间的权责边界，这些政治变量将决定联合机制的实际约束力。"
                ),
                "impact": "推动波罗的海—北极方向安全政策进一步阵营化，压缩俄欧缓和空间。",
            },
            {
                "index": "研判二",
                "region": "中东-海湾",
                "dimension": "区域热点与外交斡旋",
                "title": "海湾斡旋机制重启，地区国家更倾向以谈判管理危机外溢",
                "confidence": "中",
                "content": (
                    "近期海湾地区多方外交接触增加，地区国家在能源通道安全、停火安排与"
                    "人道议题上寻求阶段性妥协。与以往强硬表态不同，本轮互动的重点是"
                    "建立危机沟通渠道、降低误判风险，并为后续峰会与协议文本铺路。"
                    "需重点观察调停方能否形成可核查的停火与监督机制，以及国内强硬派"
                    "对妥协方案的政治掣肘。"
                ),
                "impact": "短期降低地区冲突升级概率，但协议执行仍受国内政治与外部干预制约。",
            },
            {
                "index": "研判三",
                "region": "全球-经贸与内政",
                "dimension": "内政变化与政策传导",
                "title": "选举周期与产业政策叠加，主要经济体对外政策连续性面临再校准",
                "confidence": "中高",
                "content": (
                    "主要经济体进入选举与预算博弈周期，产业补贴、出口管制与供应链审查"
                    "成为国内政治动员工具。政策讨论正从单纯安全叙事转向就业、通胀与"
                    "财政可持续性，导致对外承诺的可预期性下降。后续应跟踪内阁人事变动、"
                    "法案修订与监管细则，判断其对外政策是延续还是重新谈判。"
                ),
                "impact": "全球政策不确定性上升，经贸与科技议题更容易被国内政治周期绑架。",
            },
        ],
    }

def get_demo_equipment_report():
    return {
        "title": "全球航母/舰艇/导弹/战机当前位置与调动深度内参",
        "report_time": st.session_state.report_date,
        "classification": "内部参考",
        "period": st.session_state.intel_period,
        "sections": [
            {
                "category": "航母与大型水面舰艇",
                "items": [
                    {
                        "name": "美军航母打击群（西太方向）",
                        "status": "部署/巡弋",
                        "location": "菲律宾海—西太平洋",
                        "movement": "近期与盟友开展联合演训，舰载机出动率维持高位，后续可能经巴士海峡或宫古海峡调整位置。",
                        "confidence": "中",
                    },
                    {
                        "name": "北约航母编队（北大西洋）",
                        "status": "前沿存在",
                        "location": "挪威海—北大西洋",
                        "movement": "配合北欧联合空防演练，重点检验反潜与防空协同，航迹向巴伦支海方向保持压力。",
                        "confidence": "中高",
                    },
                ],
            },
            {
                "category": "导弹与防空系统",
                "items": [
                    {
                        "name": "远程精确打击导弹部署",
                        "status": "战备值班/前推",
                        "location": "欧洲东翼与亚太岛链",
                        "movement": "部分陆基发射单元向前沿基地轮换，重点强化快速反应与分散部署能力。",
                        "confidence": "中",
                    },
                    {
                        "name": "区域防空反导系统",
                        "status": "加固部署",
                        "location": "中东与东欧热点周边",
                        "movement": "拦截弹库存与雷达开机时段增加，配合预警体系调整覆盖扇区。",
                        "confidence": "中",
                    },
                ],
            },
            {
                "category": "战机与舰载航空兵",
                "items": [
                    {
                        "name": "北欧联合空中力量",
                        "status": "整合演训",
                        "location": "波罗的海—巴伦支海—北极",
                        "movement": "F-35A、JAS-39、F-16等机型开展跨國指挥协同，重点演练分散起降与联合拦截。",
                        "confidence": "中高",
                    },
                    {
                        "name": "舰载机联队",
                        "status": "随舰部署",
                        "location": "随航母打击群机动",
                        "movement": "训练架次增加，重点验证远程打击与海上控制科目。",
                        "confidence": "中",
                    },
                ],
            },
        ],
    }

def get_demo_dashboard():
    return {
        "political_summary": [
            "北约北翼政治整合提速，北欧联合空防从能力协同走向指挥授权整合。",
            "海湾外交斡旋重启，地区国家优先建立危机沟通与停火监督渠道。",
            "主要经济体选举与产业政策叠加，对外政策连续性面临再校准。",
        ],
        "equipment_summary": [
            "西太航母打击群保持高强度舰载机出动与联合演训。",
            "北大西洋航母编队配合北欧方向演练，反潜与防空协同加强。",
            "欧洲东翼与亚太岛链导弹/防空单元轮换前推，分散部署趋势明显。",
        ],
    }

# =========================================================
# 6. 生成逻辑：政治分析 与 装备调度 严格分离
# =========================================================
def generate_political_report(news_material: str = "") -> dict:
    """
    生成纯政治情报分析：
    - 禁止航母/舰艇/导弹/战机位置调动
    - 三个研判必须对应不同区域、不同维度、不同事件
    """
    system_prompt = """
你是一名资深地缘政治与战略情报分析师。
任务：基于输入材料，输出纯政治/外交/联盟政治/内政政策层面的深度研判。

硬性要求：
1. 严格禁止输出航母、舰艇、导弹、战机等具体装备的位置、数量清点、调动路线、基地部署细节。
2. 必须输出恰好3条研判，且3条必须来自不同区域/不同事件、对应以下三个不同维度：
   - 大国博弈与联盟政治
   - 区域热点与外交斡旋
   - 内政变化与政策传导
3. 三条研判不得内容雷同，不得把同一件事换三种说法。
4. 每条包含：region、dimension、title、confidence（高/中高/中/低）、content、impact。
5. content 聚焦政治动机、外交信号、政策约束、国内政治掣肘与战略意图，不写装备参数。
6. 仅输出 JSON，不要 Markdown 代码块。
JSON 格式：
{
  "judgments": [
    {
      "index": "研判一",
      "region": "...",
      "dimension": "...",
      "title": "...",
      "confidence": "...",
      "content": "...",
      "impact": "..."
    }
  ]
}
"""

    user_prompt = f"""
情报周期：{st.session_state.intel_period}
输入材料（可能包含混合新闻，请只抽取政治/外交/政策部分）：
{news_material if news_material else "无外部输入，请基于当前国际政治公开态势生成，但必须避免装备调动细节。"}
"""

    raw = call_llm(system_prompt, user_prompt, temperature=0.5)

    judgments = []
    if raw:
        try:
            cleaned = re.sub(r"^```json|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            data = json.loads(cleaned)
            judgments = data.get("judgments", [])
        except Exception:
            judgments = []

    # 兜底演示数据
    if len(judgments) < 3:
        judgments = get_demo_political_report()["judgments"]

    # 强制维度/区域多样化 + 去重 + 清洗装备词
    fixed = []
    for i, dim in enumerate(POLITICAL_DIMENSIONS):
        if i < len(judgments):
            item = judgments[i]
        else:
            item = get_demo_political_report()["judgments"][i]

        item["index"] = f"研判{'一二三四五六'[i]}"
        item["dimension"] = item.get("dimension") or dim[0]
        item["region"] = item.get("region") or "全球"
        item["content"] = sanitize_political_text(item.get("content", ""))
        item["impact"] = sanitize_political_text(item.get("impact", ""))
        item["confidence"] = item.get("confidence", "中")
        fixed.append(item)

    fixed = deduplicate_judgments(fixed, threshold=0.72)

    # 如果去重后不足3条，用演示数据补齐不同维度
    if len(fixed) < 3:
        demo = get_demo_political_report()["judgments"]
        existing_dims = {x.get("dimension") for x in fixed}
        for d in demo:
            if d["dimension"] not in existing_dims:
                fixed.append(d)
            if len(fixed) >= 3:
                break

    return {
        "title": "全球政治与战略情报深度内参",
        "report_time": st.session_state.report_date,
        "classification": "内部参考",
        "period": st.session_state.intel_period,
        "judgments": fixed[:3],
    }


def generate_equipment_report(news_material: str = "") -> dict:
    """
    只在这里生成航母/舰艇/导弹/战机及军事装备调度。
    """
    system_prompt = """
你是一名军事装备态势分析师。
任务：整理全球航母、舰艇、导弹、战机及军事装备的当前位置与调动情况。

要求：
1. 按三类组织：航母与大型水面舰艇、导弹与防空系统、战机与舰载航空兵。
2. 每条给出：name、status、location、movement、confidence。
3. 只谈装备位置、部署状态、调动方向与演训动态，不要展开政治内政分析。
4. 仅输出 JSON，不要 Markdown 代码块。
JSON 格式：
{
  "sections": [
    {
      "category": "航母与大型水面舰艇",
      "items": [
        {
          "name": "...",
          "status": "...",
          "location": "...",
          "movement": "...",
          "confidence": "..."
        }
      ]
    }
  ]
}
"""
    user_prompt = f"""
情报周期：{st.session_state.intel_period}
输入材料：
{news_material if news_material else "无外部输入，请按当前公开军事态势生成装备调动示例。"}
"""

    raw = call_llm(system_prompt, user_prompt, temperature=0.4)
    sections = []

    if raw:
        try:
            cleaned = re.sub(r"^```json|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            data = json.loads(cleaned)
            sections = data.get("sections", [])
        except Exception:
            sections = []

    if not sections:
        sections = get_demo_equipment_report()["sections"]

    return {
        "title": "全球航母/舰艇/导弹/战机当前位置与调动深度内参",
        "report_time": st.session_state.report_date,
        "classification": "内部参考",
        "period": st.session_state.intel_period,
        "sections": sections,
    }


def generate_dashboard():
    return get_demo_dashboard()

# =========================================================
# 7. 渲染组件
# =========================================================
def render_meta(report_time, classification, period):
    st.markdown(
        f"**报告时间：** {report_time} &nbsp;|&nbsp; "
        f"**密级：** {classification} &nbsp;|&nbsp; "
        f"**情报周期：** {period}"
    )
    st.divider()

def render_political_report(report: dict):
    st.title(f"🌐 {report['title']}")
    render_meta(report["report_time"], report["classification"], report["period"])

    st.header("一、核心研判与明确判断")

    for item in report["judgments"]:
        st.subheader(
            f"{item.get('index', '研判')}：{item.get('title', '')} "
            f"【置信度：{item.get('confidence', '中')}】"
        )
        st.caption(
            f"区域：{item.get('region', '全球')} ｜ 维度：{item.get('dimension', '政治战略')}"
        )
        st.write(item.get("content", ""))
        if item.get("impact"):
            st.info(f"影响判断：{item['impact']}")
        st.divider()

def render_equipment_report(report: dict):
    st.title(f"🚢 {report['title']}")
    render_meta(report["report_time"], report["classification"], report["period"])

    st.header("一、装备当前位置与调动情况")

    for section in report.get("sections", []):
        st.subheader(section.get("category", "装备类别"))
        for item in section.get("items", []):
            with st.container(border=True):
                st.markdown(f"**{item.get('name', '')}** ｜ 状态：{item.get('status', '')} ｜ 置信度：{item.get('confidence', '中')}")
                st.write(f"- **当前位置：** {item.get('location', '')}")
                st.write(f"- **调动动态：** {item.get('movement', '')}")
        st.divider()

def render_dashboard(data: dict):
    st.title("📊 全球政军情报指挥大屏")
    render_meta(
        st.session_state.report_date,
        "内部参考",
        st.session_state.intel_period
    )

    col1, col2 = st.columns(2)

    with col1:
        st.subheader("一、全球政治与战略态势摘要")
        for idx, text in enumerate(data.get("political_summary", []), 1):
            st.markdown(f"**{idx}.** {text}")

    with col2:
        st.subheader("二、重点装备与调动摘要")
        for idx, text in enumerate(data.get("equipment_summary", []), 1):
            st.markdown(f"**{idx}.** {text}")

# =========================================================
# 8. 企业微信测试推送（保留你截图侧边栏功能）
# =========================================================
def send_wecom_test():
    if not WECOM_WEBHOOK:
        return False, "未配置 WECOM_WEBHOOK，无法发送测试消息。"
    payload = {
        "msgtype": "text",
        "text": {
            "content": f"【全球政军情报指挥中心】企业微信推送测试成功\n时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        },
    }
    try:
        r = requests.post(WECOM_WEBHOOK, json=payload, timeout=15)
        r.raise_for_status()
        return True, "测试企业微信推送成功"
    except Exception as e:
        return False, f"推送失败：{e}"

# =========================================================
# 9. 侧边栏
# =========================================================
with st.sidebar:
    st.markdown("### 情报中心导航")

    module = st.selectbox(
        "选择模块",
        ["情报大屏", "全球情报分析", "装备与调动"],
        index=1,
    )

    st.markdown("---")
    st.markdown("### 情报周期设置")
    report_date_input = st.text_input("报告日期", st.session_state.report_date)
    period_input = st.text_input("情报周期", st.session_state.intel_period)

    if st.button("保存时间设置"):
        st.session_state.report_date = report_date_input
        st.session_state.intel_period = period_input
        st.success("时间设置已更新")

    st.markdown("---")
    if st.button("测试企业微信"):
        ok, msg = send_wecom_test()
        if ok:
            st.success(msg)
        else:
            st.warning(msg)

    st.markdown("---")
    if st.button("退出登录"):
        st.session_state.logged_in = False
        st.warning("已退出登录（演示模式，可刷新恢复）")

# =========================================================
# 10. 主界面路由
# =========================================================
if not st.session_state.logged_in:
    st.info("当前已退出登录。刷新页面可恢复演示模式。")
    st.stop()

# 顶部操作
top_col1, top_col2 = st.columns([1, 3])
with top_col1:
    if st.button("🔄 重新生成当前模块", use_container_width=True):
        if module == "全球情报分析":
            st.session_state.political_report = generate_political_report()
        elif module == "装备与调动":
            st.session_state.equipment_report = generate_equipment_report()
        else:
            st.session_state.dashboard_data = generate_dashboard()
        st.rerun()

if module == "情报大屏":
    if st.session_state.dashboard_data is None:
        st.session_state.dashboard_data = generate_dashboard()
    render_dashboard(st.session_state.dashboard_data)

elif module == "全球情报分析":
    # 纯政治分析，不含装备位置调度
    if st.session_state.political_report is None:
        st.session_state.political_report = generate_political_report()
    render_political_report(st.session_state.political_report)

elif module == "装备与调动":
    # 所有航母/舰艇/导弹/战机调度集中在这里
    if st.session_state.equipment_report is None:
        st.session_state.equipment_report = generate_equipment_report()
    render_equipment_report(st.session_state.equipment_report)
