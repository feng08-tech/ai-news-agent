import os
import re
import math
import time
import html
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

# 注入 Secrets（登录前不加载重型模块）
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

if "llm_calls" not in st.session_state:
    st.session_state.llm_calls = 0
if "entity_query" not in st.session_state:
    st.session_state.entity_query = "航母"
if "live_query" not in st.session_state:
    st.session_state.live_query = "航母 OR 导弹 OR 战机 OR 军事部署"
if "sem_query" not in st.session_state:
    st.session_state.sem_query = ""
if "readonly_mode" not in st.session_state:
    st.session_state.readonly_mode = str(st.query_params.get("readonly", "")).lower() in ["1", "true", "yes"]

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
.mil-card-title{font-size:1.05rem;font-weight:700;color:#0f172a;margin-bottom:4px}
.mil-card-line{font-size:.9rem;color:#334155;margin:3px 0}
.mil-card-sub{font-size:.86rem;color:#475569;margin-top:4px}
</style>""", unsafe_allow_html=True)

MAX_DAILY_LLM = 150


def consume_llm():
    if st.session_state.llm_calls >= MAX_DAILY_LLM:
        st.error("⚠️ 今日 AI 调用达到上限。")
        return False
    st.session_state.llm_calls += 1
    return True


# ================= 严格装备调动口径判断 =================
MIL_EQUIP_TYPES = {
    "航母", "舰艇", "驱逐舰", "护卫舰", "巡洋舰", "潜艇", "核潜艇",
    "战机", "战斗机", "轰炸机", "军机", "导弹", "弹道导弹", "巡航导弹", "高超音速导弹",
    "防空系统", "雷达", "部队/调动", "兵力调动", "舰队", "航母战斗群", "两栖攻击舰", "舰载机"
}

MIL_KEYWORDS_RE = re.compile(
    r"航母|舰艇|军舰|驱逐舰|护卫舰|巡洋舰|潜艇|核潜艇|战机|战斗机|轰炸机|军机|"
    r"导弹|弹道导弹|巡航导弹|高超音速|防空系统|反导|军演|军事部署|军事调动|兵力调动|"
    r"航母战斗群|打击群|军港|军用机场|战备警巡|联合演训|实弹射击|海空联训|航母编队|"
    r"舰载机|两栖攻击舰|补给舰|侦察机|预警机|导弹驱逐舰|导弹护卫舰|台海.*(?:舰|机|军演|警巡)|南海.*(?:舰|军演|警巡)|"
    r"carrier|warship|destroyer|frigate|submarine|missile|fighter jet|bomber|"
    r"troop deployment|military drill|naval fleet|amphibious|reconnaissance aircraft|early warning aircraft",
    re.I
)

NON_MIL_RE = re.compile(
    r"统计局|党组书记|局长|任免|任命|人事调整|职务交接|地方经济|市长|省长|县委书记|市委书记|"
    r"发改委|财政局|教育厅|卫健委|法院|检察院|政协|人大|选举|就职|辞职|免职|厅局级|地方厅局",
    re.I
)

BAD_EQUIP_TYPES = {"", "其他", "无", "未知", "综合", "其他装备", "N/A", "null", "None"}


def detect_equip_type(it):
    eq = str(it.get("mil_equip_type") or "").strip()
    if eq and eq not in BAD_EQUIP_TYPES:
        return eq
    txt = f"{it.get('title', '')} {it.get('title_zh', '')} {it.get('summary', '')}"
    for k in ["航母", "核潜艇", "潜艇", "驱逐舰", "护卫舰", "舰艇", "战机", "轰炸机", "导弹", "军演", "调动"]:
        if k in txt:
            return k
    return "装备调动"


def is_mil_item(it):
    if not isinstance(it, dict):
        return False
    title_txt = f"{it.get('title', '')} {it.get('title_zh', '')}"
    all_txt = f"{title_txt} {it.get('summary', '')}"

    if NON_MIL_RE.search(title_txt) and not MIL_KEYWORDS_RE.search(title_txt):
        return False

    eq_type = str(it.get("mil_equip_type") or "").strip()
    has_valid_equip_type = (
        eq_type not in BAD_EQUIP_TYPES
        and (
            eq_type in MIL_EQUIP_TYPES
            or any(k in eq_type for k in ["航母", "舰", "潜艇", "战机", "导弹", "军机", "防空", "雷达", "部队"])
        )
    )
    has_mil_kw = bool(MIL_KEYWORDS_RE.search(all_txt))

    if it.get("topic_tag") == "军事装备与调动" and (has_valid_equip_type or has_mil_kw):
        return True
    if has_valid_equip_type and has_mil_kw:
        return True
    return bool(MIL_KEYWORDS_RE.search(title_txt))


# ================= 具体型号识别 =================
MODEL_PATTERNS = [
    (r"福特号|杰拉尔德[·.]?福特|Gerald\s*R?\.?\s*Ford|CVN[-\s]?78", "福特号航母 (CVN-78)"),
    (r"尼米兹号|Nimitz|CVN[-\s]?68", "尼米兹号航母 (CVN-68)"),
    (r"里根号|Ronald\s*Reagan|CVN[-\s]?76", "里根号航母 (CVN-76)"),
    (r"罗斯福号|Theodore\s*Roosevelt|CVN[-\s]?71", "罗斯福号航母 (CVN-71)"),
    (r"林肯号|Abraham\s*Lincoln|CVN[-\s]?72", "林肯号航母 (CVN-72)"),
    (r"华盛顿号|George\s*Washington|CVN[-\s]?73", "华盛顿号航母 (CVN-73)"),
    (r"卡尔[·.]?文森号|Carl\s*Vinson|CVN[-\s]?70", "卡尔·文森号航母 (CVN-70)"),
    (r"杜鲁门号|Harry\s*S?\.?\s*Truman|CVN[-\s]?75", "杜鲁门号航母 (CVN-75)"),
    (r"艾森豪威尔号|Eisenhower|CVN[-\s]?69", "艾森豪威尔号航母 (CVN-69)"),
    (r"布什号|George\s*H\.?W\.?\s*Bush|CVN[-\s]?77", "布什号航母 (CVN-77)"),
    (r"斯坦尼斯号|Stennis|CVN[-\s]?74", "斯坦尼斯号航母 (CVN-74)"),
    (r"山东舰|山东号", "山东舰航母"),
    (r"辽宁舰|辽宁号", "辽宁舰航母"),
    (r"福建舰|福建号", "福建舰航母"),
    (r"出云号|出云", "出云号准航母/护卫舰"),
    (r"加贺号|加贺", "加贺号准航母/护卫舰"),
    (r"伊丽莎白女王号|伊丽莎白女王", "伊丽莎白女王号航母"),
    (r"威尔士亲王号|威尔士亲王", "威尔士亲王号航母"),
    (r"戴高乐号|戴高乐", "戴高乐号航母"),
    (r"库兹涅佐夫号|库兹涅佐夫", "库兹涅佐夫号航母"),
    (r"阿利[·.]?伯克|伯克级|Arleigh\s*Burke|DDG[-\s]?\d+", "阿利·伯克级驱逐舰"),
    (r"朱姆沃尔特|Zumwalt|DDG[-\s]?1000", "朱姆沃尔特级驱逐舰"),
    (r"055型|055驱逐舰|南昌舰|拉萨舰|鞍山舰|无锡舰|大连舰|延安舰", "055型万吨驱逐舰"),
    (r"052D|052C|昆明舰|长沙舰|合肥舰|银川舰", "052D/C型驱逐舰"),
    (r"054A|054B", "054型导弹护卫舰"),
    (r"摩耶级|摩耶号|羽黑号", "摩耶级宙斯盾驱逐舰"),
    (r"爱宕级|爱宕号|足柄号", "爱宕级宙斯盾驱逐舰"),
    (r"金刚级|金刚号|雾岛号|妙高号|鸟海号", "金刚级宙斯盾驱逐舰"),
    (r"最上型|最上号|熊野号|能代号", "最上型护卫舰"),
    (r"世宗大王级|世宗大王号", "世宗大王级驱逐舰"),
    (r"弗吉尼亚级|Virginia", "弗吉尼亚级核潜艇"),
    (r"俄亥俄级|Ohio", "俄亥俄级核潜艇"),
    (r"海狼级|Seawolf", "海狼级核潜艇"),
    (r"洛杉矶级|Los\s*Angeles", "洛杉矶级核潜艇"),
    (r"北风之神级|北风之神", "北风之神级战略核潜艇"),
    (r"亚森级|亚森", "亚森级攻击核潜艇"),
    (r"基洛级|基洛", "基洛级常规潜艇"),
    (r"苍龙级|苍龙", "苍龙级潜艇"),
    (r"大鲸级|大鲸", "大鲸级潜艇"),
    (r"094型?|晋级", "094型战略核潜艇"),
    (r"093型?|商级", "093型攻击核潜艇"),
    (r"F-35B?C?|F35", "F-35隐身战机"),
    (r"F-22|F22", "F-22隐身战机"),
    (r"F-15|F15", "F-15战机"),
    (r"F-16|F16", "F-16战机"),
    (r"B-52|B52", "B-52战略轰炸机"),
    (r"B-1B|B1B", "B-1B战略轰炸机"),
    (r"B-2|B2(?!\d)", "B-2隐身轰炸机"),
    (r"F/A-18|超级大黄蜂|Super\s*Hornet", "F/A-18舰载战机"),
    (r"EA-18G|咆哮者", "EA-18G电子战机"),
    (r"P-8A|海神", "P-8A反潜巡逻机"),
    (r"RC-135", "RC-135侦察机"),
    (r"E-3|预警机", "E-3预警机"),
    (r"歼-?20|J-?20", "歼-20隐身战机"),
    (r"歼-?16|J-?16", "歼-16战机"),
    (r"歼-?35|J-?35", "歼-35舰载隐身战机"),
    (r"轰-?6K|轰-?6N|H-?6", "轰-6K/N轰炸机"),
    (r"运-?20|Y-?20", "运-20运输机"),
    (r"苏-?57|Su-?57", "苏-57战机"),
    (r"苏-?35|Su-?35", "苏-35战机"),
    (r"苏-?34|Su-?34", "苏-34战斗轰炸机"),
    (r"图-?95|Tu-?95", "图-95战略轰炸机"),
    (r"图-?160|Tu-?160", "图-160战略轰炸机"),
    (r"战斧|Tomahawk", "战斧巡航导弹"),
    (r"标准-?6|SM-?6", "标准-6防空/反舰导弹"),
    (r"爱国者|PAC-?3", "爱国者PAC-3防空系统"),
    (r"萨德|THAAD", "萨德反导系统"),
    (r"堤丰|Typhon", "堤丰中程导弹系统"),
    (r"海马斯|HIMARS", "海马斯火箭炮/导弹系统"),
    (r"ATACMS", "ATACMS陆军战术导弹"),
    (r"东风-?21D?|DF-?21", "东风-21D反舰弹道导弹"),
    (r"东风-?26|DF-?26", "东风-26中远程弹道导弹"),
    (r"东风-?17|DF-?17", "东风-17高超音速导弹"),
    (r"东风-?41|DF-?41", "东风-41洲际导弹"),
    (r"鹰击-?21|YJ-?21", "鹰击-21高超音速反舰导弹"),
    (r"伊斯坎德尔|Iskander", "伊斯坎德尔导弹"),
    (r"匕首|Kinzhal", "匕首高超音速导弹"),
    (r"锆石|Zircon", "锆石高超音速导弹"),
    (r"口径|Kalibr", "口径巡航导弹"),
    (r"亚尔斯|Yars", "亚尔斯洲际导弹"),
    (r"萨尔马特|Sarmat", "萨尔马特洲际导弹"),
    (r"民兵-?3|Minuteman", "民兵-3洲际导弹"),
]

# ================= 具体海域/基地/港口坐标 =================
LOCATION_COORDS = {
    # 海域/海峡
    "南海": (14.5, 114.0),
    "南中国海": (14.5, 114.0),
    "东海": (28.5, 125.0),
    "台海": (24.5, 119.5),
    "台湾海峡": (24.5, 119.5),
    "西太平洋": (18.0, 135.0),
    "菲律宾海": (20.0, 130.0),
    "日本海": (40.0, 135.0),
    "巴士海峡": (21.5, 121.0),
    "宫古海峡": (24.8, 125.5),
    "对马海峡": (34.5, 129.5),
    "黄海": (35.5, 123.5),
    "渤海": (38.5, 119.5),
    "鄂霍次克海": (53.0, 150.0),
    "珊瑚海": (-18.0, 155.0),
    "所罗门群岛": (-9.5, 160.0),
    "马六甲海峡": (2.5, 101.0),
    "波斯湾": (26.5, 52.0),
    "霍尔木兹海峡": (26.6, 56.5),
    "红海": (20.0, 38.5),
    "曼德海峡": (12.6, 43.4),
    "亚丁湾": (12.0, 47.0),
    "阿拉伯海": (15.0, 65.0),
    "孟加拉湾": (15.0, 88.0),
    "地中海": (35.0, 18.0),
    "黑海": (43.0, 34.0),
    "刻赤海峡": (45.3, 36.5),
    "波罗的海": (57.0, 19.0),
    "巴伦支海": (73.0, 38.0),
    "白令海": (58.0, -175.0),
    "北极": (80.0, 0.0),
    "英吉利海峡": (50.5, 0.5),
    "直布罗陀海峡": (35.9, -5.6),
    # 基地/港口/城市
    "关岛": (13.45, 144.79),
    "安德森空军基地": (13.58, 144.93),
    "横须贺": (35.29, 139.67),
    "佐世保": (33.16, 129.72),
    "冲绳": (26.33, 127.80),
    "嘉手纳": (26.35, 127.77),
    "岩国": (34.14, 132.24),
    "吴港": (34.23, 132.56),
    "舞鹤": (35.48, 135.38),
    "横滨": (35.45, 139.65),
    "珍珠港": (21.35, -157.95),
    "夏威夷": (21.3, -157.8),
    "圣迭戈": (32.68, -117.18),
    "诺福克": (36.95, -76.30),
    "纽波特纽斯": (37.00, -76.45),
    "布雷默顿": (47.56, -122.63),
    "阿拉斯加": (64.2, -149.5),
    "釜山": (35.10, 129.04),
    "苏比克湾": (14.79, 120.28),
    "新加坡": (1.26, 103.84),
    "樟宜": (1.35, 104.0),
    "迪戈加西亚": (-7.32, 72.42),
    "塔尔图斯": (34.9, 35.9),
    "海参崴": (43.1, 131.9),
    "符拉迪沃斯托克": (43.1, 131.9),
    "摩尔曼斯克": (68.97, 33.08),
    "塞瓦斯托波尔": (44.6, 33.5),
    "金兰湾": (11.9, 109.2),
    "岘港": (16.05, 108.2),
    "天宁岛": (15.0, 145.6),
    "塞班": (15.2, 145.75),
    # 国家兜底（尽量靠后匹配）
    "日本": (36.0, 138.0),
    "俄罗斯": (60.0, 90.0),
    "美国": (38.0, -97.0),
    "中国": (35.0, 105.0),
    "菲律宾": (13.0, 122.0),
    "澳大利亚": (-25.0, 134.0),
    "印度": (22.0, 79.0),
    "韩国": (37.5, 127.5),
    "朝鲜": (39.5, 127.0),
    "英国": (54.0, -2.0),
    "法国": (46.0, 2.0),
    "德国": (51.0, 10.0),
    "伊朗": (32.0, 53.0),
    "以色列": (31.5, 35.0),
    "乌克兰": (49.0, 32.0),
    "台湾": (23.7, 121.0),
}

# 长键优先，避免“台湾海峡”被“台湾”、“南海”被“中国”抢先
SORTED_LOCATION_KEYS = sorted(LOCATION_COORDS.keys(), key=len, reverse=True)


def refine_equip_type(it, txt):
    if re.search(r"航母|carrier|福特号|尼米兹|里根号|山东舰|辽宁舰|福建舰|出云|加贺|伊丽莎白女王", txt, re.I):
        return "航母"
    if re.search(r"潜艇|核潜艇|submarine|弗吉尼亚|俄亥俄|北风之神|基洛|苍龙|094|093", txt, re.I):
        return "潜艇"
    if re.search(r"驱逐舰|destroyer|阿利[·.]?伯克|伯克级|055型|052D|052C|摩耶|爱宕|金刚|世宗大王", txt, re.I):
        return "驱逐舰"
    if re.search(r"护卫舰|frigate|054A|054B|最上型|巡洋舰", txt, re.I):
        return "舰艇"
    if re.search(r"战机|战斗机|轰炸机|军机|侦察机|预警机|fighter|bomber|F-35|F-22|歼-20|轰-6|B-52|B-1B|B-2|苏-57|图-95|图-160", txt, re.I):
        return "战机"
    if re.search(r"导弹|防空|反导|missile|萨德|爱国者|战斧|东风|伊斯坎德尔|堤丰|海马斯|ATACMS|锆石|匕首", txt, re.I):
        return "导弹"
    if re.search(r"军演|部署|调动|兵力|troop|drill|deployment", txt, re.I):
        return "部队调动"
    return detect_equip_type(it)


def resolve_location(mil_location_raw, txt):
    """优先按具体海域/基地匹配坐标，其次用 mil_location，最后国家兜底。"""
    raw = str(mil_location_raw or "").strip()
    # 1. 具体文本匹配（长键优先）
    for key in SORTED_LOCATION_KEYS:
        if key in txt or (raw and key in raw):
            lat, lon = LOCATION_COORDS[key]
            # 如果 key 是国家名但 raw 更具体，显示 raw
            display = raw if (raw and len(raw) > len(key) and key in raw) else key
            return display, lat, lon
    # 2. raw 本身在字典
    if raw in LOCATION_COORDS:
        lat, lon = LOCATION_COORDS[raw]
        return raw, lat, lon
    # 3. 有 raw 但无坐标
    if raw:
        return raw, None, None
    return "全球（位置待研判）", None, None


def extract_equip_model(it, equip_type):
    title = str(it.get("title") or "")
    title_zh = str(it.get("title_zh") or "")
    summary = str(it.get("summary") or "")
    txt = f"{title} {title_zh} {summary}"

    for pat, label in MODEL_PATTERNS:
        if re.search(pat, txt, re.I):
            return label

    # 正则兜底提取“XX号/XX级/XX型”
    m = re.search(r"([\u4e00-\u9fa5A-Za-z0-9·\-]{2,14}(?:号|级|型)(?:航母|驱逐舰|护卫舰|潜艇|战机|导弹)?)", title_zh or title)
    if m:
        return m.group(1).strip()

    # 最后用标题核心词
    core_title = re.sub(r"[-_—|｜].*$", "", (title_zh or title).strip())
    if core_title:
        return core_title[:20] + ("…" if len(core_title) > 20 else "")
    return f"{equip_type}（型号待研判）"


def extract_mil_details(it):
    """从单条情报中提取：类型、具体型号、具体位置、坐标、下一步、目标、研判。"""
    title_zh = str(it.get("title_zh") or it.get("title") or "").strip()
    txt = f"{it.get('title','')} {title_zh} {it.get('summary','')} {it.get('mil_location','')} {it.get('mil_equip_type','')}"
    equip_type = refine_equip_type(it, txt)
    model = extract_equip_model(it, equip_type)
    location, lat, lon = resolve_location(it.get("mil_location"), txt)

    next_move = str(it.get("mil_next_move") or "").strip() or "待智能研判（点击下方卡片『🧠 智能研判』生成具体去向）"
    target = str(it.get("mil_target") or "").strip() or "待研判"
    analysis = str(it.get("summary") or "").strip() or title_zh

    return {
        "equip_type": equip_type,
        "model": model,
        "location": location,
        "lat": lat,
        "lon": lon,
        "next_move": next_move,
        "target": target,
        "analysis": analysis,
        "title": title_zh or model,
        "time": str(it.get("published_at") or it.get("seendate") or "")[:16],
        "source": str(it.get("source") or ""),
        "raw": it,
    }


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
            st.link_button("查看 Actions", gh_status["url"], width="stretch")
    if due_rows:
        st.warning(f"🔔 判断台账 {len(due_rows)} 条到期")

    st.divider()
    st.header("🎛️ 筛选")
    filter_days = st.select_slider("时间范围", options=[0, 1, 3, 7, 14, 30, 90], value=0, format_func=lambda x: "全部" if x == 0 else f"近{x}天")
    selected_sources = st.multiselect("信源", sources_list, default=[])
    min_rank_label = st.selectbox("最低信源等级", ["全部", "主流媒体及以上", "通讯社/官方", "仅官方"])
    min_rank = {"全部": 0, "主流媒体及以上": 2, "通讯社/官方": 3, "仅官方": 4}[min_rank_label]
    sort_by = st.selectbox("排序", ["最新优先", "热度优先", "相关性优先"])
    page_size = st.selectbox("每页条数", [5, 10, 20], index=1)
    st.checkbox("🔗 只读分享模式", key="readonly_mode")
    READONLY = bool(st.session_state.get("readonly_mode", False))

    if not READONLY and st.button("🔔 测试企业微信", width="stretch", key="btn_test_wecom"):
        st.success("已发送" if core.send_to_wecom("### 🔔 测试\n> 微信通道正常") == "success" else "发送失败")
    if st.button("🚪 退出登录", width="stretch", key="btn_logout"):
        st.session_state.logged_in = False
        st.rerun()


def render_conf(text):
    meta = core.parse_assessment_meta(str(text or ""))
    b = []
    if meta.get("confidence"):
        b.append(f'<span class="badge badge-high">置信度：{meta["confidence"]}</span>')
    if meta.get("urgency"):
        b.append(f'<span class="badge badge-mid">紧迫度：{meta["urgency"]}</span>')
    if meta.get("time_window"):
        b.append(f'<span class="badge badge-low">窗口：{meta["time_window"]}</span>')
    if b:
        st.markdown("".join(b), unsafe_allow_html=True)


def render_formal(items, title, report="", key_prefix=None):
    if not items:
        return
    hc = core.make_formal_html_report(title, items[:30], report or "")
    tk = key_prefix or core.stable_key(f"{title}|{(report or '')[:20]}")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            "🌐 下载正式 HTML",
            data=hc.encode("utf-8"),
            file_name=f"report_{core.stable_key(title)}.html",
            mime="text/html",
            width="stretch",
            key=f"dl_html_{tk}",
        )
    with c2:
        if st.button("👁️ 预览正式 HTML", key=f"prev_html_btn_{tk}", width="stretch"):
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
    mil_flag = is_mil_item(it)

    with st.container(border=True):
        st.subheader(f"📰 {zh}")
        if zh and zh != raw:
            st.caption(f"原文：{raw}")
        badges = f'<span class="badge {src_info["css"]}">{src_info["label"]} · {src_info["media"]}</span><span class="badge badge-low">来源：{src}</span>'
        if mil_flag:
            detail = extract_mil_details(it)
            badges += f'<span class="badge badge-mid">型号：{detail["model"]}</span>'
            badges += f'<span class="badge badge-low">位置：{detail["location"]}</span>'
        if show_sim and it.get("similarity") is not None:
            badges += f'<span class="badge badge-high">匹配 {float(it["similarity"])*100:.1f}%</span>'
        st.markdown(badges, unsafe_allow_html=True)
        st.caption(f"🕒 {pub or '未知'}")
        if mil_flag:
            detail = extract_mil_details(it)
            st.warning(f"📍 **当前位置：** {detail['location']} | 🧭 **下一步去向：** {detail['next_move']} | 🎯 **针对目标：** {detail['target']}")
        if it.get("summary"):
            st.info(f"🤖 **分析判断：** {it['summary']}")
        if ents:
            st.markdown("".join([f'<span class="tag-entity">{e.get("text")}({e.get("label")})</span>' for e in ents[:10]]), unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            if url:
                st.link_button("🔗 原文", url, width="stretch")
        ak = f"assess_{k}"
        with c2:
            if st.button("🧠 智能研判", key=f"btn_a_{k}", width="stretch", type="primary") and consume_llm():
                with st.spinner("正在研判当前位置、下一步去向与针对目标..."):
                    txt, _ = core.fetch_article_content_with_cache(url, raw)
                    st.session_state[ak] = core.generate_smart_assessment(raw, txt or it.get("summary", ""), src, url)
        with c3:
            if st.button("🕵️‍♂️ 多源验证", key=f"btn_c_{k}", width="stretch") and consume_llm():
                with st.spinner("正在多源验证..."):
                    rel = core.fetch_google_rss(zh[:50], True, 5) or core.fetch_google_rss(zh[:50], False, 5)
                    st.session_state[f"cross_{k}"] = core.analyze_multi_source(zh, tuple([raw] + [x.get("title", "") for x in rel[:5]]))
        with c4:
            if not READONLY and st.button("📱 微信", key=f"btn_p_{k}", width="stretch"):
                st.success("已推送" if core.send_to_wecom(f"【情报】{zh}\n> {it.get('summary','')[:150]}\n[原文]({url})") == "success" else "推送失败")
        if ak in st.session_state:
            with st.container(border=True):
                st.markdown(st.session_state[ak])
                render_conf(st.session_state[ak])
                if not READONLY and st.button("📌 存入判断台账", key=f"btn_l_{k}", width="stretch"):
                    ok = core.save_assessment_to_ledger(it, st.session_state[ak])
                    st.success("✅ 已存入台账" if ok else "❌ 保存失败")
        if f"cross_{k}" in st.session_state:
            with st.container(border=True):
                st.markdown("### 📊 多源交叉验证")
                st.markdown(st.session_state[f"cross_{k}"])


def render_paged(items, prefix, show_sim=False, page_key=None, export_title="专业简报", include_formal=True):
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
        if st.button("⬅️ 上一页", key=f"prev_{pk}", width="stretch"):
            st.session_state[pk] = max(1, page - 1)
            st.rerun()
    with c3:
        if st.button("下一页 ➡️", key=f"next_{pk}", width="stretch"):
            st.session_state[pk] = min(max_p, page + 1)
            st.rerun()
    with c2:
        st.download_button("📥 Markdown", core.make_brief_markdown(export_title, filtered[:30]), f"{prefix}.md", width="stretch", key=f"dl_md_{prefix}")
        st.download_button("📄 Word", core.make_docx_bytes(export_title, filtered[:30]), f"{prefix}.docx", width="stretch", key=f"dl_docx_{prefix}")
        st.download_button("📊 Excel", core.make_excel_bytes(export_title, filtered[:100]), f"{prefix}.xlsx", width="stretch", key=f"dl_xlsx_{prefix}")
    if include_formal:
        render_formal(filtered[:30], export_title, key_prefix=f"fmt_{prefix}")
    start = (page - 1) * page_size
    page_items = filtered[start:start + page_size]
    missing = [i for i, it in enumerate(page_items) if not it.get("title_zh") and re.search(r"[a-zA-Z]{4,}", str(it.get("title", "")))]
    zh_list = core.translate_titles(tuple([str(page_items[i].get("title", "")).strip() for i in missing])) if missing else []
    zh_map = {missing[i]: zh_list[i] for i in range(min(len(missing), len(zh_list)))}
    for i, it in enumerate(page_items):
        render_card(it, f"{prefix}_{start + i}", show_sim, it.get("title_zh") or zh_map.get(i))


def render_mil_overview(items):
    """地图展示具体型号与具体位置；下方用紧凑卡片列表替代难看的宽表格。"""
    clean_items = [it for it in items if is_mil_item(it)][:30]
    if not clean_items:
        st.info("暂无有效装备调动情报，请先抓取。")
        return

    details = [extract_mil_details(it) for it in clean_items]

    # 只把有真实坐标的放到地图
    map_rows = [d for d in details if d.get("lat") is not None and d.get("lon") is not None]

    # 同一坐标轻微错开，避免叠成一个点
    seen_coords = {}
    for i, d in enumerate(map_rows):
        base = (round(float(d["lat"]), 1), round(float(d["lon"]), 1))
        cnt = seen_coords.get(base, 0)
        seen_coords[base] = cnt + 1
        if cnt > 0:
            angle = cnt * 1.3
            d["lat"] = float(d["lat"]) + math.sin(angle) * 0.55
            d["lon"] = float(d["lon"]) + math.cos(angle) * 0.55

    if map_rows:
        df = pd.DataFrame(map_rows)
        type_colors = {
            "航母": "#dc2626",
            "驱逐舰": "#2563eb",
            "舰艇": "#0ea5e9",
            "潜艇": "#7c3aed",
            "战机": "#f59e0b",
            "导弹": "#db2777",
            "部队调动": "#059669",
            "装备调动": "#64748b",
        }
        fig = px.scatter_geo(
            df,
            lat="lat",
            lon="lon",
            text="model",
            hover_name="title",
            hover_data={
                "equip_type": True,
                "model": True,
                "location": True,
                "next_move": True,
                "target": True,
                "lat": False,
                "lon": False,
            },
            color="equip_type",
            color_discrete_map=type_colors,
            projection="natural earth",
        )
        fig.update_traces(
            marker=dict(size=14, line=dict(width=1.5, color="#ffffff")),
            textposition="top center",
            textfont=dict(size=11, color="#0f172a"),
        )
        fig.update_layout(
            height=560,
            margin=dict(l=0, r=0, t=36, b=0),
            title=dict(text="全球具体装备型号与当前位置分布（悬停查看下一步去向与目标）", font=dict(size=16, color="#1e293b")),
            geo=dict(
                bgcolor="rgba(0,0,0,0)", showland=True, landcolor="#e2e8f0",
                showocean=True, oceancolor="#f8fafc", showcountries=True,
                countrycolor="#cbd5e1", showcoastlines=True, coastlinecolor="#94a3b8", showframe=False,
            ),
            paper_bgcolor="rgba(0,0,0,0)", font=dict(color="#334155"),
            legend=dict(title="装备类型", orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1),
        )
        st.plotly_chart(fig, width="stretch", key=f"mil_map_{core.stable_key(str([r['model'] for r in map_rows[:5]]))}")
    else:
        st.info("这些情报尚未解析出具体海域/基地坐标，请查看下方装备位置清单或点击单条智能研判。")

    st.markdown("#### 📋 装备具体位置与动向清单")
    st.caption("紧凑卡片展示：具体型号 · 当前位置 · 下一步去向 · 针对目标 · 分析判断。")

    for idx, d in enumerate(details):
        raw = d["raw"]
        url = str(raw.get("url") or "")
        k = core.stable_key(f"mil_detail|{d['model']}|{d['location']}|{d['title']}")
        with st.container(border=True):
            st.markdown(
                f'<div class="mil-card-title">🛳️ {html.escape(d["model"])} '
                f'<span class="badge badge-mid">{html.escape(d["equip_type"])}</span>'
                f'<span class="badge badge-low">📍 {html.escape(d["location"])}</span></div>',
                unsafe_allow_html=True
            )
            st.markdown(
                f'<div class="mil-card-line">🧭 <b>下一步去向：</b>{html.escape(d["next_move"])} '
                f'&nbsp;|&nbsp; 🎯 <b>针对目标：</b>{html.escape(d["target"])}</div>',
                unsafe_allow_html=True
            )
            analysis_short = d["analysis"].replace("\n", " ").strip()
            if len(analysis_short) > 160:
                analysis_short = analysis_short[:160] + "…"
            st.markdown(
                f'<div class="mil-card-sub">📝 <b>分析判断：</b>{html.escape(analysis_short)}</div>',
                unsafe_allow_html=True
            )

            c1, c2, c3 = st.columns([1.2, 1, 1])
            with c1:
                if url:
                    st.link_button("🔗 原文", url, width="stretch")
            with c2:
                ak = f"assess_{k}"
                if st.button("🧠 补充研判", key=f"btn_mil_a_{k}", width="stretch"):
                    if consume_llm():
                        with st.spinner("正在研判具体位置、下一步去向与针对目标..."):
                            raw_title = str(raw.get("title") or d["title"])
                            txt, _ = core.fetch_article_content_with_cache(url, raw_title)
                            st.session_state[ak] = core.generate_smart_assessment(
                                raw_title, txt or d["analysis"], str(raw.get("source") or ""), url
                            )
            with c3:
                with st.expander("查看完整判断", expanded=False):
                    st.markdown(d["analysis"])
                    st.caption(f"时间：{d['time'] or '未知'} | 来源：{d['source'] or '未知'} | 原标题：{d['title']}")

            if f"assess_{k}" in st.session_state:
                with st.container(border=True):
                    st.markdown(st.session_state[f"assess_{k}"])
                    render_conf(st.session_state[f"assess_{k}"])


def render_mil_deep_report(mil_items):
    """装备与调动专用深度内参：与之前『全球情报分析』内参同款风格，聚焦当前位置、下一步去向与目标。"""
    clean_items = [it for it in mil_items if is_mil_item(it)]
    if not clean_items:
        return

    with st.container(border=True):
        st.markdown("### 🧭 全球装备当前位置与调度深度内参")
        st.caption("基于航母/舰艇/潜艇/战机/导弹情报，研判：现在在哪 → 下一步去哪 → 针对谁 → 分析判断。")

        c1, c2 = st.columns(2)
        with c1:
            if st.button("🧠 生成/更新装备调度深度内参", type="primary", width="stretch", key="btn_gen_mil_report") and consume_llm():
                with st.spinner("正在生成全球装备当前位置与调度深度内参..."):
                    st.session_state["mil_deep_report"] = core.generate_deep_daily_report(
                        clean_items,
                        "全球装备当前位置、下一步去向、针对目标与准确分析判断"
                    )
        with c2:
            if not READONLY and st.session_state.get("mil_deep_report") and st.button("📥 保存历史库", width="stretch", key="btn_save_mil_report"):
                core.save_deep_report_to_history(st.session_state["mil_deep_report"], "装备当前位置与调度研判")
                st.success("已保存")
                st.rerun()

        rep = st.session_state.get("mil_deep_report")
        if rep:
            st.download_button(
                "📥 内参 Markdown",
                core.make_brief_markdown("全球装备当前位置与调度深度内参", clean_items, rep),
                "mil_deep_report.md",
                width="stretch",
                key="dl_md_mil_report"
            )
            st.download_button(
                "📄 内参 Word",
                core.make_docx_bytes("全球装备当前位置与调度深度内参", clean_items, rep),
                "mil_deep_report.docx",
                width="stretch",
                key="dl_docx_mil_report"
            )
            render_formal(clean_items[:30], "全球装备当前位置与调度深度内参", rep, key_prefix="mil_report_formal")
            st.markdown(rep)
            render_conf(rep)


st.markdown('<div class="hero-title">🌍 全球政军情报指挥中心</div><div class="hero-sub">情报大屏 · 事件分析 · 日本动态 · 重点追踪 · 装备当前位置与调度研判 · 检索与AI · 管理审计</div>', unsafe_allow_html=True)

# ================= 平铺模块风格（12 个模块） =================
MODULES = [
    "📊 情报大屏",
    "📈 全球情报分析",
    "🇯🇵 日本全动态",
    "🎯 重点追踪",
    "🛳️ 装备与调动",
    "🌐 实时检索",
    "🛰️ AI 语义检索",
    "🏷️ 实体档案",
    "💬 AI 参谋",
    "📒 判断台账",
    "📮 订阅管理",
    "📈 推送审计",
]
module = st.radio("模块", MODULES, horizontal=True, key="main_module", label_visibility="collapsed")

# ---------------- 1. 📊 情报大屏 ----------------
if module == "📊 情报大屏":
    st.subheader("📈 情报态势感知大屏")
    filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)

    if filtered:
        today_str = datetime.now().strftime("%Y-%m-%d")
        today_new = sum(1 for x in filtered if today_str in str(x.get("published_at", "")))
        mil_cnt = sum(1 for x in filtered if is_mil_item(x))
        src_cnt = len({str(x.get("source", "")) for x in filtered if x.get("source")})

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("筛选情报数", len(filtered))
        c2.metric("总库情报数", len(all_data))
        c3.metric("涉及信源", src_cnt)
        c4.metric("装备调动情报", mil_cnt)
        c5.metric("今日新增", today_new)

        dates = [core.item_time(it).date() for it in filtered if core.item_time(it)]
        if dates:
            tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
            st.plotly_chart(px.area(tdf, x="date", y="数量", title="情报趋势变化"), width="stretch")
    else:
        st.info("暂无符合筛选条件的数据。")

# ---------------- 2. 📈 全球情报分析（当前事件分析，排除装备调动） ----------------
elif module == "📈 全球情报分析":
    st.subheader("📈 全球情报分析（当前事件分析）")
    st.caption("本模块聚焦当前发生的事件分析（政经/地缘/安全/科技/人事等），已排除装备调动内容；装备地图与调度研判请前往「🛳️ 装备与调动」。")

    filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)
    event_filtered = [it for it in filtered if not is_mil_item(it)]

    with st.container(border=True):
        st.markdown("### 🧭 当前事件分析内参")
        scope = st.radio(
            "分析范围",
            ["🌍 全球+国内综合", "🌍 全球军政与地缘战略", "🇨🇳 国内政经与战略动态"],
            horizontal=True,
            key="global_analysis_scope"
        )

        c1, c2 = st.columns(2)
        with c1:
            if st.button("🧠 生成/更新事件分析内参", type="primary", width="stretch", key="btn_gen_global_report") and consume_llm():
                with st.spinner("正在生成当前事件分析..."):
                    st.session_state["deep_report"] = core.generate_deep_daily_report(event_filtered, scope)
        with c2:
            if not READONLY and st.session_state.get("deep_report") and st.button("📥 保存历史库", width="stretch", key="btn_save_global_report"):
                core.save_deep_report_to_history(st.session_state["deep_report"], scope)
                st.success("已保存")
                st.rerun()

        rep = st.session_state.get("deep_report")
        if rep:
            st.download_button(
                "📥 分析 Markdown",
                core.make_brief_markdown("全球事件分析", event_filtered, rep),
                "global_event_intel.md",
                width="stretch",
                key="dl_md_global_report"
            )
            st.download_button(
                "📄 分析 Word",
                core.make_docx_bytes("全球事件分析", event_filtered, rep),
                "global_event_intel.docx",
                width="stretch",
                key="dl_docx_global_report"
            )
            render_formal(event_filtered[:30], "全球事件分析", rep, key_prefix="global_report_formal")
            st.markdown(rep)
            render_conf(rep)

        with st.expander("📊 趋势 / 主题分布 / 区域分布", expanded=False):
            dates = [core.item_time(it).date() for it in event_filtered if core.item_time(it)]
            if dates:
                tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                st.plotly_chart(px.area(tdf, x="date", y="数量", title="事件趋势"), width="stretch")

            topic_counts, region_counts = {}, {}
            for it in event_filtered:
                tt = it.get("topic_tag") or it.get("category") or "综合情报"
                rt = it.get("region_tag") or it.get("region") or "全球"
                topic_counts[tt] = topic_counts.get(tt, 0) + 1
                region_counts[rt] = region_counts.get(rt, 0) + 1

            col_t, col_r = st.columns(2)
            with col_t:
                tpdf = pd.DataFrame([{"主题": k, "数量": v} for k, v in sorted(topic_counts.items(), key=lambda x: -x[1])[:10]])
                if not tpdf.empty:
                    st.plotly_chart(px.bar(tpdf, x="数量", y="主题", orientation="h", title="事件主题分布"), width="stretch")
            with col_r:
                rpdf = pd.DataFrame([{"区域": k, "数量": v} for k, v in sorted(region_counts.items(), key=lambda x: -x[1])[:10]])
                if not rpdf.empty:
                    st.plotly_chart(px.bar(rpdf, x="数量", y="区域", orientation="h", title="事件区域分布"), width="stretch")

    with st.container(border=True):
        st.markdown("### 📋 当前事件明细列表")
        render_paged(event_filtered, "global_intel", export_title="全球事件明细", include_formal=False)

# ---------------- 3. 🇯🇵 日本全动态 ----------------
elif module == "🇯🇵 日本全动态":
    st.subheader("🇯🇵 日本全动态（六大板块）")
    jp_db = [it for it in all_data if it.get("region_tag") == "日本" or it.get("topic_tag") == "日本动态"]

    if st.button("🔄 一键抓取日本六大板块", type="primary", width="stretch", key="btn_fetch_jp_all"):
        with st.spinner("抓取日本六大板块..."):
            st.session_state["jp_all"] = core.fetch_japan_comprehensive()

    if st.session_state.get("jp_all"):
        with st.container(border=True):
            st.markdown("**📚 最近抓取日本全动态汇总**")
            render_paged(st.session_state["jp_all"], "jp_all_summary", export_title="日本全动态汇总")

    jp_tabs = st.tabs(list(core.JAPAN_SECTIONS.keys()))
    for tab, sec in zip(jp_tabs, core.JAPAN_SECTIONS.keys()):
        with tab:
            sec_key = f"jp_{core.stable_key(sec)}"
            if st.button(f"🔄 抓取 {sec}", key=f"btn_jp_{core.stable_key(sec)}", width="stretch"):
                st.session_state[sec_key] = core.fetch_japan_section(sec)
            if sec_key in st.session_state:
                render_paged(st.session_state[sec_key], sec_key, export_title=f"{sec} 简报")
            elif jp_db:
                render_paged(jp_db, f"jp_db_{core.stable_key(sec)}", export_title="日本库内动态")

# ---------------- 4. 🎯 重点追踪 ----------------
elif module == "🎯 重点追踪":
    st.subheader("🎯 重点人物与议题追踪")
    st.caption("军事装备调动已独立到「🛳️ 装备与调动」，这里不再重复。")

    targets = [
        ("🇺🇸 美国总统/白宫", '"US President" OR "Donald Trump" OR "White House"', False),
        ("🇷🇺 普京/俄罗斯", '"Vladimir Putin" OR Kremlin', False),
        ("🇺🇸 黄仁勋/Nvidia", '"Jensen Huang" OR "Nvidia CEO"', False),
        ("🚀 马斯克/SpaceX", '"Elon Musk" OR Tesla OR SpaceX', False),
        ("🇪🇺 欧盟动态", '(EU OR "European Union") AND (policy OR summit OR regulation)', False),
        ("💻 AI算力/半导体", '"AI computing" OR "AI chips" OR semiconductor OR "artificial intelligence"', False),
        ("📈 全球经济", 'economy OR inflation OR "interest rate" OR GDP OR recession', False),
        ("🇨🇳 国内政策与宏观", '中国 政策 OR 国务院 OR 经济 OR 宏观', True),
        ("🇨🇳 国防与军事", '中国 国防部 OR 解放军 OR 军事演练 OR 台海', True),
        ("🇨🇳 科技与产业", '中国 科技 OR 芯片 OR 半导体 OR 人工智能 OR 算力 OR 产业', True)
    ]
    for title, q, is_cn in targets:
        tk = f"tr_{core.stable_key(title)}"
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            with c1:
                st.subheader(title)
            with c2:
                if st.button("🔄 抓取", key=f"btn_{tk}", width="stretch"):
                    st.session_state[tk] = core.fetch_google_rss(q, is_cn, 8)
            if tk in st.session_state:
                render_paged(st.session_state[tk], tk, export_title=title)

# ---------------- 5. 🛳️ 装备与调动（具体型号/具体位置地图 + 紧凑卡片清单 + 深度内参） ----------------
elif module == "🛳️ 装备与调动":
    st.subheader("🛳️ 全球装备当前位置与调度研判")
    st.caption("显示具体航母/驱逐舰/舰艇/潜艇/战机/导弹型号、真实海域/基地位置、下一步去向与针对目标。")

    if st.button("🔄 立即抓取全球军事装备与调动最新情报", type="primary", width="stretch", key="btn_fetch_mil"):
        with st.spinner("正在抓取全球航母/舰艇/导弹/战机/装备调动..."):
            raw_live = core.fetch_military_equipment_news()
            st.session_state["mil_live"] = [it for it in raw_live if is_mil_item(it)]

    filtered_all = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)

    live_items = [it for it in (st.session_state.get("mil_live") or []) if is_mil_item(it)]
    db_mil = [it for it in filtered_all if is_mil_item(it)]

    active = live_items or db_mil

    if active:
        render_mil_overview(active[:30])
        render_mil_deep_report(active[:30])

    if live_items:
        st.success(f"实时抓取到 {len(live_items)} 条装备与调动情报")
        render_paged(live_items, "mil_live", export_title="全球装备与调动实时简报")
    elif db_mil:
        st.caption(f"库内已有 {len(db_mil)} 条装备与调动情报：")
        render_paged(db_mil, "mil_db", export_title="全球军事装备与调动简报")
    else:
        st.info("暂无装备调动情报，请点击上方按钮抓取。")

# ---------------- 6. 🌐 实时检索 ----------------
elif module == "🌐 实时检索":
    st.subheader("🌐 实时检索")
    q = st.text_input("关键词", key="live_query")
    if st.button("🚀 抓取", type="primary", width="stretch", key="btn_fetch_live"):
        st.session_state["live_res"] = core.fetch_google_rss(q, True, 12) or core.fetch_google_rss(q, False, 12)
    if st.session_state.get("live_res"):
        render_paged(st.session_state["live_res"], "live", export_title="实时检索简报")

# ---------------- 7. 🛰️ AI 语义检索 ----------------
elif module == "🛰️ AI 语义检索":
    st.subheader("🛰️ AI 混合检索")
    q = st.text_input("输入检索词", key="sem_query", placeholder="例如：航母位置、导弹部署、台海战机、军事调动")
    if st.button("🚀 搜索", type="primary", key="btn_sem_search") and q.strip():
        res, fb = core.hybrid_search(q)
        if fb:
            st.warning(fb)
        st.session_state["sem_res"] = res
    if st.session_state.get("sem_res"):
        render_paged(st.session_state["sem_res"], "sem", show_sim=True, export_title="语义检索简报")

# ---------------- 8. 🏷️ 实体档案 ----------------
elif module == "🏷️ 实体档案":
    st.subheader("🏷️ 实体档案")
    q = st.text_input("实体名称", key="entity_query")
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

# ---------------- 9. 💬 AI 参谋 ----------------
elif module == "💬 AI 参谋":
    st.subheader("💬 AI 情报参谋（带引用与下一步预测）")
    if "messages" not in st.session_state:
        st.session_state.messages = []

    quick_prompts = ["今日全球核心风险是什么？", "全球航母/导弹最新动向？", "日本最新政军经动态", "国内最新政策与经济重点"]
    st.markdown("**⚡ 快捷提问：**")
    qcols = st.columns(len(quick_prompts))
    for i, text in enumerate(quick_prompts):
        with qcols[i]:
            if st.button(text, key=f"quick_q_{i}", width="stretch"):
                st.session_state["assistant_prompt_to_run"] = text

    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m.get("citations"):
                with st.expander("📎 引用来源"):
                    for c in m["citations"]:
                        st.markdown(f"**[{c['idx']}] {c['title']}** | {c['source']} | {c['time']} | [原文]({c['url']})")

    prompt = st.chat_input("例如：福特号航母现在在哪？下一步去哪？针对谁？")
    if not prompt:
        prompt = st.session_state.pop("assistant_prompt_to_run", None)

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
        st.session_state.messages.append({
            "role": "assistant",
            "content": res["answer"],
            "citations": res.get("citations", [])
        })

# ---------------- 10. 📒 判断台账 ----------------
elif module == "📒 判断台账":
    st.subheader("📒 判断台账与回测")
    rows = core.fetch_ledger(100)
    if not rows:
        st.info("暂无判断台账。请先在情报卡片点击『🧠 智能研判』，再点『📌 存入判断台账』。")
    else:
        st.download_button(
            "📊 导出判断台账 Excel",
            data=core.make_excel_bytes("判断台账与回测", [], ledger_rows=rows),
            file_name="assessment_ledger.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key="dl_ledger_xlsx",
        )
        st.divider()

        for idx, r in enumerate(rows[:50], 1):
            lid = r.get("id") or f"idx{idx}"
            with st.container(border=True):
                st.markdown(f"**{r.get('title', '')}**")
                st.caption(f"状态：{r.get('status')} | 置信度：{r.get('confidence')} | 窗口：{r.get('time_window')}")
                if r.get("verification_hint"):
                    st.markdown(f'<div class="hint-box">🧪 验证建议：{r["verification_hint"]}</div>', unsafe_allow_html=True)
                with st.expander("查看研判全文"):
                    st.markdown(str(r.get("assessment", "")))
                if not READONLY:
                    c1, c2, c3 = st.columns([2, 1, 1])
                    with c1:
                        ns = st.selectbox(
                            "更新状态",
                            ["待验证", "已验证", "证伪", "部分正确"],
                            index=["待验证", "已验证", "证伪", "部分正确"].index(r.get("status", "待验证")) if r.get("status") in ["待验证", "已验证", "证伪", "部分正确"] else 0,
                            key=f"st_{lid}"
                        )
                    with c2:
                        if st.button("保存", key=f"sv_{lid}", width="stretch"):
                            core.update_ledger_status(r.get("id"), ns)
                            st.rerun()
                    with c3:
                        if st.button("⏰ 延后7天", key=f"sn_{lid}", width="stretch"):
                            core.snooze_ledger(r.get("id"), 7)
                            st.rerun()

# ---------------- 11. 📮 订阅管理 ----------------
elif module == "📮 订阅管理":
    st.subheader("📮 订阅管理")
    if not READONLY:
        nm = st.text_input("订阅名称", placeholder="例如：全球航母导弹调动", key="sub_name")
        kw = st.text_input("关键词", placeholder="航母, 导弹, 战机, 军事调动", key="sub_keywords")
        tp = st.text_input("主题标签", placeholder="军事装备与调动", key="sub_topics")
        rg = st.text_input("区域标签", placeholder="全球", key="sub_regions")
        if st.button("➕ 保存订阅", type="primary", key="btn_save_sub"):
            if nm.strip() and core.save_subscription(nm, kw, tp, rg, 2, True, True):
                st.success("✅ 已保存")
                st.rerun()

    st.divider()
    for s in core.fetch_subscriptions():
        sid = s.get("id")
        with st.container(border=True):
            st.markdown(f"**{s.get('name')}** | 启用：{s.get('enabled')} | 关键词：{s.get('keywords')}")
            if not READONLY and st.button("🗑️ 删除", key=f"del_sub_{sid}", width="stretch"):
                core.delete_subscription(sid)
                st.rerun()

# ---------------- 12. 📈 推送审计 ----------------
elif module == "📈 推送审计":
    st.subheader("📈 推送与系统审计")
    logs = []
    if core.BASE_URL:
        try:
            logs = core.SESSION.get(
                f"{core.BASE_URL}/push_logs?select=*&order=pushed_at.desc&limit=100",
                headers=core.HEADERS,
                timeout=10
            ).json()
        except Exception:
            pass

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("推送日志数", len(logs))
    c2.metric("库内情报", len(all_data))
    c3.metric("待验证台账", pending_cnt)
    c4.metric("到期台账", len(due_rows))

    if logs:
        st.dataframe(pd.DataFrame(logs), width="stretch")
    else:
        st.info("暂无推送日志。")

    st.warning("如密钥曾在截图或公开渠道暴露，请立即轮换 Supabase Key、DeepSeek API Key 和 WECOM_WEBHOOK。")
