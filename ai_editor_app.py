import os
import re
import math
import time
import html
from datetime import datetime
import pandas as pd
import requests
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
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit.components.v1 as components
from jobs import intel_core as core

core.init_runtime()

for k, v in {
    "llm_calls": 0,
    "entity_query": "航母",
    "live_query": "航母 OR 导弹 OR 战机 OR 军事部署",
    "sem_query": "",
    "readonly_mode": str(st.query_params.get("readonly", "")).lower() in ["1", "true", "yes"],
}.items():
    if k not in st.session_state:
        st.session_state[k] = v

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
.sig-ai-box{background:#eff6ff;border-left:4px solid #2563eb;padding:8px 10px;border-radius:6px;font-size:.9rem;color:#1e3a8a;margin-top:6px}
.stock-box{background:#f0fdf4;border-left:4px solid #16a34a;padding:10px 12px;border-radius:6px;font-size:.9rem;color:#14532d;margin-top:6px}
</style>""", unsafe_allow_html=True)

MAX_DAILY_LLM = 150


def consume_llm():
    if st.session_state.llm_calls >= MAX_DAILY_LLM:
        st.error("⚠️ 今日 AI 调用达到上限。")
        return False
    st.session_state.llm_calls += 1
    return True


# ================= 装备调动严格口径 =================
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

BIZ_NOISE_RE = re.compile(
    r"特斯拉|Tesla|合并传闻|否认.*合并|合并.*传闻|财报|营收|净利润|股价|A股|基金净值|楼市|房价|"
    r"娱乐|体育|明星|综艺|电影票房",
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
    if BIZ_NOISE_RE.search(title_txt) and not re.search(r"国防部|五角大楼|军费|军用卫星|星盾|Starshield|导弹|航母|军演|军售|军工", title_txt, re.I):
        return False
    eq_type = str(it.get("mil_equip_type") or "").strip()
    has_valid_equip_type = (
        eq_type not in BAD_EQUIP_TYPES
        and (eq_type in MIL_EQUIP_TYPES or any(k in eq_type for k in ["航母", "舰", "潜艇", "战机", "导弹", "军机", "防空", "雷达", "部队"]))
    )
    has_mil_kw = bool(MIL_KEYWORDS_RE.search(all_txt))
    if it.get("topic_tag") == "军事装备与调动" and (has_valid_equip_type or has_mil_kw):
        return True
    if has_valid_equip_type and has_mil_kw:
        return True
    return bool(MIL_KEYWORDS_RE.search(title_txt))


# ================= 具体型号与坐标 =================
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

LOCATION_COORDS = {
    "南海": (14.5, 114.0), "南中国海": (14.5, 114.0), "东海": (28.5, 125.0),
    "台海": (24.5, 119.5), "台湾海峡": (24.5, 119.5), "西太平洋": (18.0, 135.0),
    "菲律宾海": (20.0, 130.0), "日本海": (40.0, 135.0), "巴士海峡": (21.5, 121.0),
    "宫古海峡": (24.8, 125.5), "对马海峡": (34.5, 129.5), "黄海": (35.5, 123.5),
    "渤海": (38.5, 119.5), "鄂霍次克海": (53.0, 150.0), "珊瑚海": (-18.0, 155.0),
    "所罗门群岛": (-9.5, 160.0), "马六甲海峡": (2.5, 101.0), "波斯湾": (26.5, 52.0),
    "霍尔木兹海峡": (26.6, 56.5), "红海": (20.0, 38.5), "曼德海峡": (12.6, 43.4),
    "亚丁湾": (12.0, 47.0), "阿拉伯海": (15.0, 65.0), "孟加拉湾": (15.0, 88.0),
    "地中海": (35.0, 18.0), "黑海": (43.0, 34.0), "刻赤海峡": (45.3, 36.5),
    "波罗的海": (57.0, 19.0), "巴伦支海": (73.0, 38.0), "白令海": (58.0, -175.0),
    "北极": (80.0, 0.0), "英吉利海峡": (50.5, 0.5), "直布罗陀海峡": (35.9, -5.6),
    "关岛": (13.45, 144.79), "安德森空军基地": (13.58, 144.93), "横须贺": (35.29, 139.67),
    "佐世保": (33.16, 129.72), "冲绳": (26.33, 127.80), "嘉手纳": (26.35, 127.77),
    "岩国": (34.14, 132.24), "吴港": (34.23, 132.56), "舞鹤": (35.48, 135.38),
    "横滨": (35.45, 139.65), "珍珠港": (21.35, -157.95), "夏威夷": (21.3, -157.8),
    "圣迭戈": (32.68, -117.18), "诺福克": (36.95, -76.30), "纽波特纽斯": (37.00, -76.45),
    "布雷默顿": (47.56, -122.63), "阿拉斯加": (64.2, -149.5), "釜山": (35.10, 129.04),
    "苏比克湾": (14.79, 120.28), "新加坡": (1.26, 103.84), "樟宜": (1.35, 104.0),
    "迪戈加西亚": (-7.32, 72.42), "塔尔图斯": (34.9, 35.9), "海参崴": (43.1, 131.9),
    "符拉迪沃斯托克": (43.1, 131.9), "摩尔曼斯克": (68.97, 33.08), "塞瓦斯托波尔": (44.6, 33.5),
    "金兰湾": (11.9, 109.2), "岘港": (16.05, 108.2), "天宁岛": (15.0, 145.6),
    "塞班": (15.2, 145.75), "日本": (36.0, 138.0), "俄罗斯": (60.0, 90.0),
    "美国": (38.0, -97.0), "中国": (35.0, 105.0), "菲律宾": (13.0, 122.0),
    "澳大利亚": (-25.0, 134.0), "印度": (22.0, 79.0), "韩国": (37.5, 127.5),
    "朝鲜": (39.5, 127.0), "英国": (54.0, -2.0), "法国": (46.0, 2.0),
    "德国": (51.0, 10.0), "伊朗": (32.0, 53.0), "以色列": (31.5, 35.0),
    "乌克兰": (49.0, 32.0), "台湾": (23.7, 121.0),
}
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
    raw = str(mil_location_raw or "").strip()
    for key in SORTED_LOCATION_KEYS:
        if key in txt or (raw and key in raw):
            lat, lon = LOCATION_COORDS[key]
            display = raw if (raw and len(raw) > len(key) and key in raw) else key
            return display, lat, lon
    if raw in LOCATION_COORDS:
        lat, lon = LOCATION_COORDS[raw]
        return raw, lat, lon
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
    m = re.search(r"([\u4e00-\u9fa5A-Za-z0-9·\-]{2,14}(?:号|级|型)(?:航母|驱逐舰|护卫舰|潜艇|战机|导弹)?)", title_zh or title)
    if m:
        return m.group(1).strip()
    core_title = re.sub(r"[-_—|｜].*$", "", (title_zh or title).strip())
    if core_title:
        return core_title[:20] + ("…" if len(core_title) > 20 else "")
    return f"{equip_type}（型号待研判）"


def extract_mil_details(it):
    title_zh = str(it.get("title_zh") or it.get("title") or "").strip()
    txt = f"{it.get('title','')} {title_zh} {it.get('summary','')} {it.get('mil_location','')} {it.get('mil_equip_type','')}"
    equip_type = refine_equip_type(it, txt)
    model = extract_equip_model(it, equip_type)
    location, lat, lon = resolve_location(it.get("mil_location"), txt)
    next_move = str(it.get("mil_next_move") or "").strip() or "待智能研判（点击『🧠 智能研判』生成具体去向）"
    target = str(it.get("mil_target") or "").strip() or "待研判"
    analysis = str(it.get("summary") or "").strip() or title_zh
    return {
        "equip_type": equip_type, "model": model, "location": location, "lat": lat, "lon": lon,
        "next_move": next_move, "target": target, "analysis": analysis,
        "title": title_zh or model, "time": str(it.get("published_at") or it.get("seendate") or "")[:16],
        "source": str(it.get("source") or ""), "raw": it,
    }


# ================= 全球对外政治信号识别 =================
CN_DOMESTIC_ECON_OR_ADMIN_RE = re.compile(
    r"统计局|党组书记|局长|市长|省长|县委书记|市委书记|任免|任命|职务交接|人事调整|"
    r"地方经济|地方财政|地方债|城投|GDP|CPI|PPI|社融|M2|季度经济数据|宏观经济数据|"
    r"居民消费价格|工业增加值|固定资产投资|社会消费品零售|楼市|房地产|房价|"
    r"国务院常务会议|经济工作会议|稳增长|扩内需|促消费|地方厅局|财政局|发改委", re.I
)
CN_DOMESTIC_STRONG_EXTERNAL_RE = re.compile(
    r"外交部|外长|大使|商务部|关税|出口管制|实体清单|制裁|反制|中美|中欧|中俄|中日|中英|中法|中德|"
    r"南海|台海|台湾|涉台|涉港|涉疆|涉藏|一带一路|上合|金砖|G20|APEC|联合国|WTO|世贸|外交|峰会|元首|国际", re.I
)
SOFT_OR_MARKET_NOISE_RE = re.compile(
    r"体育|娱乐|明星|八卦|彩票|天气|交通事故|A股|股市收盘|个股|基金净值|财报|营收|净利润|楼盘|房价|综艺|电影票房|游戏版号", re.I
)
STRONG_POLITICAL_SIGNAL_RE = re.compile(
    r"外交|外长|外交部|发言人|声明|公报|联合声明|峰会|会晤|会谈|访问|制裁|反制|关税|贸易战|出口管制|"
    r"实体清单|禁运|北约|欧盟|联合国|白宫|克里姆林宫|总统|总理|首相|防长|国防部|国安|战略对话|"
    r"条约|协议|大选|议会|法案|涉台|台海|台湾|南海|东海|俄乌|乌克兰|中东|巴以|以色列|伊朗|朝鲜|"
    r"印太|亚太|欧洲|美国|俄罗斯|英国|法国|德国|印度|沙特|土耳其|核|威胁|警告|谴责|抗议|谈判|"
    r"停火|军援|援助|选举|政党|双边|多边|G7|G20|金砖|上合|APEC|东盟|非盟|阿盟|"
    r"foreign ministry|spokesperson|statement|summit|sanctions|tariff|export control|NATO|EU|UN|"
    r"White House|Kremlin|State Department|Pentagon|bilateral|treaty|agreement|election|parliament|bill|"
    r"Taiwan|South China Sea|Ukraine|Middle East|Iran|North Korea|nuclear", re.I
)
FOREIGN_POL_SIGNAL_RE = re.compile(
    r"外交|外长|外交部|发言人|声明|公报|联合声明|峰会|会晤|会谈|访问|制裁|反制|关税|贸易|出口管制|"
    r"实体清单|禁运|北约|欧盟|联合国|白宫|国务院|克里姆林宫|总统|总理|首相|防长|国防部|国安|战略|"
    r"条约|协议|大选|议会|法案|涉台|台海|台湾|南海|东海|俄乌|乌克兰|俄罗斯|中东|巴以|以色列|伊朗|"
    r"朝鲜|韩国|日本|印度|印太|亚太|欧洲|美国|英国|法国|德国|沙特|土耳其|核|威胁|警告|谴责|抗议|"
    r"谈判|停火|军援|援助|选举|政党|国际|全球|双边|多边|G7|G20|金砖|上合|APEC|东盟|非盟|阿盟|"
    r"foreign ministry|spokesperson|statement|summit|sanctions|tariff|export control|NATO|EU|UN|"
    r"White House|Kremlin|State Department|Pentagon|bilateral|treaty|agreement|election|parliament|bill|"
    r"Taiwan|South China Sea|Ukraine|Middle East|Iran|North Korea|nuclear|diplomatic|geopolitical", re.I
)

ACTOR_PATTERNS = [
    (r"美国|美方|白宫|五角大楼|美国总统|特朗普|拜登|US |United States|White House|Trump|Biden|Pentagon|State Department", "美国"),
    (r"俄罗斯|俄方|莫斯科|普京|克里姆林宫|Russia|Russian|Kremlin|Putin", "俄罗斯"),
    (r"中国|中方|北京|中国外交部|中国商务部|中国国防部|China|Chinese|Beijing", "中国"),
    (r"欧盟|欧洲理事会|欧委会|布鲁塞尔|EU|European Union", "欧盟"),
    (r"北约|NATO", "北约"),
    (r"日本|日方|东京|日本首相|外务省|防卫省|Japan|Japanese|Tokyo", "日本"),
    (r"英国|英方|伦敦|UK|Britain|British", "英国"),
    (r"法国|法方|巴黎|马克龙|France|French", "法国"),
    (r"德国|德方|柏林|Germany|German", "德国"),
    (r"印度|印方|新德里|莫迪|India|Indian", "印度"),
    (r"伊朗|德黑兰|Iran|Iranian", "伊朗"),
    (r"以色列|以方|特拉维夫|耶路撒冷|Israel|Israeli", "以色列"),
    (r"乌克兰|乌方|基辅|泽连斯基|Ukraine|Ukrainian|Zelensky", "乌克兰"),
    (r"朝鲜|朝方|平壤|North Korea|DPRK|Pyongyang", "朝鲜"),
    (r"韩国|韩方|首尔|South Korea|Seoul", "韩国"),
    (r"台湾|台当局|台北|Taiwan", "台湾地区"),
    (r"沙特|利雅得|Saudi", "沙特"),
    (r"土耳其|安卡拉|埃尔多安|Turkey|Türkiye|Erdogan", "土耳其"),
    (r"联合国|安理会|United Nations|\bUN\b", "联合国"),
    (r"东盟|ASEAN", "东盟"),
    (r"澳大利亚|澳洲|堪培拉|Australia", "澳大利亚"),
    (r"加拿大|渥太华|Canada", "加拿大"),
    (r"巴西|Brazil", "巴西"),
    (r"巴基斯坦|Islamabad|Pakistan", "巴基斯坦"),
]

SIGNAL_TYPE_PATTERNS = [
    (r"制裁|出口管制|实体清单|禁运|反制|关税|加征|贸易战|投资限制|芯片管制|断供|脱钩", "制裁/经贸施压"),
    (r"峰会|会晤|会谈|访问|联合声明|公报|协议|条约|对话|磋商|合作|签署|停火", "外交接触/协议"),
    (r"谴责|警告|抗议|威胁|强硬|红线|回应|批驳|不满|反对|施压|驱逐|断交", "外交表态/警告"),
    (r"北约|欧盟|东盟|联合国|G7|G20|金砖|上合|联盟|军援|援助|联合演训|AUKUS|QUAD", "联盟/多边动向"),
    (r"大选|选举|议会|法案|政府更迭|内阁|辞职|弹劾|宪法|法院", "内政与政局信号"),
    (r"台海|台湾|南海|东海|涉台|涉港|涉疆|涉藏|印太|钓鱼岛|南千岛", "地缘安全信号"),
    (r"俄乌|乌克兰|中东|巴以|加沙|以色列|伊朗|朝鲜|半岛|冲突|战争|空袭|停火", "热点冲突信号"),
    (r"核|导弹|军演|国防部|防长|军事|威慑|备战|军援|武器", "军事外交/威慑信号"),
    (r"贸易|关税|供应链|芯片|半导体|稀土|能源|石油|天然气|粮食|航道|航运", "经贸/能源与供应链信号"),
    (r"气候|环境|移民|难民|人权|宗教|网络|太空|科技|人工智能", "议题与全球治理信号"),
    (r"外交|外长|大使|领事|发言人|声明|国际组织|全球治理", "外交表态/声明"),
]

TONE_HARD_RE = re.compile(r"制裁|关税|出口管制|实体清单|反制|警告|谴责|威胁|禁令|红线|军事|军演|导弹|核|断供|脱钩|冲突|战争|抗议|批驳|反对|施压|禁运|驱逐|断交", re.I)
TONE_SOFT_RE = re.compile(r"会晤|会谈|访问|合作|协议|签署|对话|磋商|联合声明|停火|缓和|开放|交流|援助|军援|斡旋", re.I)

MAJOR_POWERS = {"美国", "中国", "俄罗斯", "欧盟", "北约", "英国", "法国", "德国", "日本", "印度"}
CORE_BIG_POWERS = {"美国", "中国", "俄罗斯", "欧盟", "北约"}
OTHER_MAJOR_POWERS = {"英国", "法国", "德国", "日本", "印度"}

MAJOR_POWER_ACTION_RE = re.compile(
    r"外交部|外长|大使|发言人|白宫|国务院|克里姆林宫|总统|总理|首相|防长|国防部|商务部|国安|战略对话|"
    r"制裁|反制|关税|出口管制|实体清单|禁运|贸易战|投资限制|芯片管制|峰会|会晤|会谈|访问|联合声明|公报|协议|条约|"
    r"双边|多边|G7|G20|金砖|上合|北约|欧盟|印太|国家安全战略|核威慑|军援|援助|大选|议会|法案|内阁|辞职|弹劾|"
    r"警告|谴责|抗议|施压|驱逐|断交|关税|军演|部署|威慑", re.I
)

REGION_PATTERNS = [
    ("俄乌与欧洲", re.compile(r"俄乌|乌克兰|俄罗斯|北约|NATO|欧盟|EU|欧洲|波兰|波罗的海|黑海|芬兰|瑞典|白俄罗斯|德国|法国|英国|意大利|西班牙|荷兰|捷克|斯洛伐克|匈牙利|罗马尼亚|摩尔多瓦|格鲁吉亚|亚美尼亚|阿塞拜疆", re.I)),
    ("中东与红海", re.compile(r"中东|巴以|以色列|加沙|伊朗|黎巴嫩|真主党|哈马斯|也门|胡塞|红海|叙利亚|沙特|阿联酋|卡塔尔|伊拉克|约旦|埃及|霍尔木兹|波斯湾|亚丁湾", re.I)),
    ("印太与台海南海", re.compile(r"印太|台海|台湾|南海|东海|菲律宾|日本|韩国|朝鲜|东盟|ASEAN|越南|马来西亚|印尼|新加坡|泰国|缅甸|澳大利亚|新西兰|AUKUS|QUAD|钓鱼岛|南千岛|所罗门|太平洋岛国", re.I)),
    ("美洲与非洲拉美", re.compile(r"委内瑞拉|古巴|墨西哥|巴西|阿根廷|智利|哥伦比亚|拉美|非洲|尼日尔|萨赫勒|苏丹|刚果|南非|埃塞俄比亚|索马里|利比亚|马里|布基纳法索", re.I)),
]

BLOC_ORG_RE = re.compile(
    r"北约|NATO|欧盟|EU|欧洲理事会|东盟|ASEAN|阿盟|阿拉伯联盟|非盟|非洲联盟|联合国|安理会|\bUN\b|"
    r"G7|G20|金砖|BRICS|上合|SCO|AUKUS|QUAD|五眼|集安组织|欧安组织", re.I
)


def detect_ordered_actors(it):
    title = f"{it.get('title', '')} {it.get('title_zh', '')}"
    summary = str(it.get("summary") or "")
    hits_title, hits_all = [], []
    for idx, (pat, label) in enumerate(ACTOR_PATTERNS):
        mt = re.search(pat, title, re.I)
        if mt:
            hits_title.append((mt.start(), idx, label))
        ma = re.search(pat, summary, re.I)
        if ma:
            hits_all.append((ma.start(), idx, label))
    hits_title.sort(key=lambda x: (x[0], x[1]))
    hits_all.sort(key=lambda x: (x[0], x[1]))
    actors = []
    for _, _, lab in hits_title + hits_all:
        if lab not in actors:
            actors.append(lab)
    return actors


def is_cn_domestic_econ_or_local_admin(it):
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    if CN_DOMESTIC_STRONG_EXTERNAL_RE.search(txt):
        return False
    return bool(CN_DOMESTIC_ECON_OR_ADMIN_RE.search(txt))


def is_foreign_political_signal(it):
    if not isinstance(it, dict):
        return False
    if is_mil_item(it) or is_cn_domestic_econ_or_local_admin(it):
        return False
    title_txt = f"{it.get('title','')} {it.get('title_zh','')}"
    all_txt = f"{title_txt} {it.get('summary','')}"
    if SOFT_OR_MARKET_NOISE_RE.search(all_txt) and not STRONG_POLITICAL_SIGNAL_RE.search(all_txt):
        return False
    if NON_MIL_RE.search(title_txt) and not STRONG_POLITICAL_SIGNAL_RE.search(title_txt):
        return False
    if FOREIGN_POL_SIGNAL_RE.search(all_txt):
        return True
    region = str(it.get("region_tag") or it.get("region") or "")
    topic = str(it.get("topic_tag") or it.get("category") or "")
    if region and region not in ["中国", "国内", "全国"]:
        if any(k in region + topic for k in ["国际", "全球", "美国", "欧洲", "俄罗斯", "日本", "中东", "亚太", "印太", "非洲", "拉美", "地缘", "政治", "外交", "安全"]):
            return True
    return False


def extract_signal_profile(it):
    title = str(it.get("title") or "")
    title_zh = str(it.get("title_zh") or "")
    summary = str(it.get("summary") or "")
    txt = f"{title} {title_zh} {summary}"
    actors = detect_ordered_actors(it)
    if not actors:
        region = str(it.get("region_tag") or it.get("region") or "").strip()
        actors = [region] if region else ["多国/国际"]
    if actors == ["多国/国际"] and re.search(r"外交部|商务部|国防部|发言人", txt):
        actors = ["中国"]
    sig_types = []
    for pat, label in SIGNAL_TYPE_PATTERNS:
        if re.search(pat, txt, re.I) and label not in sig_types:
            sig_types.append(label)
    if not sig_types:
        sig_types = ["国际政治信号"]
    targets = [a for a in actors[1:3]]
    if not targets:
        m = re.search(r"(?:对|向|针对|涉|关于|指责|警告)\s*([\u4e00-\u9fa5A-Za-z]{2,10})", txt)
        if m:
            targets = [m.group(1)]
    if not targets:
        targets = ["国际社会/相关方"]
    hard = bool(TONE_HARD_RE.search(txt))
    soft = bool(TONE_SOFT_RE.search(txt))
    if hard and not soft:
        tone = "强硬/对抗"
    elif soft and not hard:
        tone = "缓和/接触"
    elif hard and soft:
        tone = "强硬与接触并存"
    else:
        tone = "中性/观察"
    src_info = core.get_source_level(title, str(it.get("source") or ""))
    importance = "中"
    if src_info.get("level", 1) >= 3 or re.search(r"制裁|战争|冲突|核|台海|南海|大选|总统|峰会|北约|欧盟|联合国|外交部", txt, re.I):
        importance = "高"
    if re.search(r"谴责|警告|制裁|关税|出口管制|军援|停火|峰会", txt, re.I):
        importance = "高"
    base = summary.strip() if summary.strip() else (title_zh or title).strip()
    if len(base) > 220:
        base = base[:220] + "…"
    actor_str = "、".join(actors)
    target_str = "、".join(targets)
    type_str = "、".join(sig_types)
    ai_judgment = (
        f"【AI信号分析判断】{actor_str}通过该动作释放“{type_str}”信号，主要对象为{target_str}，基调偏{tone}。"
        f"核心信息：{base} 判断：需观察是否伴随具体外交、经贸或安全动作，以及盟友/对手的跟进反应。"
    )
    return {
        "actors": actors, "targets": targets, "sig_types": sig_types, "tone": tone,
        "importance": importance, "base": base, "ai_judgment": ai_judgment,
    }


def enrich_signal_item_for_ai(it, extra_prefix=""):
    p = extract_signal_profile(it)
    c = dict(it)
    prefix = (
        f"[信号主体:{'、'.join(p['actors'])}][类型:{'、'.join(p['sig_types'])}]"
        f"[对象:{'、'.join(p['targets'])}][倾向:{p['tone']}][重要性:{p['importance']}]{extra_prefix} "
    )
    c["summary"] = prefix + str(it.get("summary") or it.get("title_zh") or it.get("title") or "")
    c["topic_tag"] = it.get("topic_tag") or p["sig_types"][0]
    c["region_tag"] = it.get("region_tag") or p["actors"][0]
    return c


def classify_hot_regions(it):
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')} {it.get('region_tag','')}"
    return [name for name, pat in REGION_PATTERNS if pat.search(txt)]


def extract_bloc_orgs(it):
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    found = []
    for m in BLOC_ORG_RE.finditer(txt):
        g = m.group(0).upper() if m.group(0).isascii() else m.group(0)
        if g not in found:
            found.append(g)
    return found


def signal_sort_key(it):
    p = extract_signal_profile(it)
    t = core.item_time(it)
    ts = t.timestamp() if t else 0
    score = 0
    if p["importance"] == "高":
        score += 5
    if any(k in "、".join(p["sig_types"]) for k in ["制裁", "外交接触", "警告"]):
        score += 3
    if p["actors"] and p["actors"][0] in MAJOR_POWERS:
        score += 2
    return (score, ts)


def is_major_power_led(it, power_focus="全部主要大国"):
    p = extract_signal_profile(it)
    primary = p["actors"][0] if p["actors"] else ""
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    allowed = CORE_BIG_POWERS if power_focus == "美中俄欧核心大国" else (OTHER_MAJOR_POWERS if power_focus == "日英法德印及其他大国" else MAJOR_POWERS)
    if primary not in allowed:
        return False
    if not MAJOR_POWER_ACTION_RE.search(txt):
        return False
    sig_types = "、".join(p["sig_types"])
    return any(k in sig_types for k in ["制裁", "外交", "联盟", "地缘", "军事", "内政", "热点", "经贸", "议题"])


def filter_signals_by_scope(items, scope, region_focus="全部区域热点", power_focus="全部主要大国"):
    if not items:
        return []
    if "总览" in scope:
        return sorted(items, key=signal_sort_key, reverse=True)
    if "大国" in scope:
        return sorted([it for it in items if is_major_power_led(it, power_focus)], key=signal_sort_key, reverse=True)
    res = []
    for it in items:
        regions = classify_hot_regions(it)
        orgs = extract_bloc_orgs(it)
        p = extract_signal_profile(it)
        sig_types = "、".join(p["sig_types"])
        primary = p["actors"][0] if p["actors"] else ""
        if not regions and not orgs:
            continue
        if not any(k in sig_types for k in ["热点冲突", "地缘安全", "联盟/多边", "军事外交", "制裁", "外交", "议题"]):
            continue
        if primary in MAJOR_POWERS and not orgs and not regions:
            continue
        if region_focus != "全部区域热点" and region_focus not in regions:
            continue
        res.append(it)

    def reg_sort(it):
        p = extract_signal_profile(it)
        t = core.item_time(it)
        ts = t.timestamp() if t else 0
        score = 0
        if p["importance"] == "高":
            score += 5
        if any(k in "、".join(p["sig_types"]) for k in ["热点冲突", "地缘安全", "联盟/多边", "军事外交"]):
            score += 3
        if extract_bloc_orgs(it):
            score += 2
        if p["actors"] and p["actors"][0] not in MAJOR_POWERS:
            score += 1
        return (score, ts)

    return sorted(res, key=reg_sort, reverse=True)


# ================= 领域自适应智能研判 =================
TECH_BIZ_RE = re.compile(
    r"SpaceX|Tesla|特斯拉|马斯克|Elon\s*Musk|Nvidia|英伟达|黄仁勋|OpenAI|苹果|微软|谷歌|Meta|"
    r"芯片|半导体|AI算力|人工智能|合并|并购|收购|融资|上市|IPO|财报|营收|净利润|市值|股价|反垄断|监管调查|星链|Starlink|星盾|Starshield",
    re.I
)


def detect_analysis_domain(it, force_mil=False):
    if force_mil or is_mil_item(it):
        return "军事装备与调动"
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    if TECH_BIZ_RE.search(txt):
        return "科技商业与产业战略"
    if is_foreign_political_signal(it):
        return "全球政治与外交战略"
    return "综合政经与地缘战略"


def call_deepseek(prompt, max_tokens=2200):
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        return None
    try:
        r = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.3,
                "max_tokens": max_tokens,
            },
            timeout=75,
        )
        if r.status_code == 200:
            return r.json()["choices"][0]["message"]["content"]
    except Exception:
        return None
    return None


def build_fallback_assessment(it, domain):
    zh = str(it.get("title_zh") or it.get("title") or "无标题")
    summary = str(it.get("summary") or "").strip()
    if domain == "军事装备与调动":
        d = extract_mil_details(it)
        return (
            f"### 🧠 智能研判（{domain} · 本地结构化兜底）\n\n"
            f"1. **核心事实与信号提炼**：{zh}\n"
            f"2. **装备与位置**：类型 `{d['equip_type']}`｜型号 `{d['model']}`｜当前位置 `{d['location']}`\n"
            f"3. **下一步去向与针对目标**：{d['next_move']}｜{d['target']}\n"
            f"4. **多维度影响评估**：{summary or '需结合区域兵力部署与后续官方通报核实。'}\n"
            f"5. **情景推演（A/B/C）**：A基准维持部署；B升级加强演训/抵近；C缓和返港/外交沟通。\n"
            f"6. **后续关键观察指标**：官方通报、AIS/航迹、军演公告、盟友跟进。\n"
            f"7. **结论与元数据**：置信度：中；紧迫度：中；时间窗口：1-14天。"
        )
    p = extract_signal_profile(it)
    return (
        f"### 🧠 智能研判（{domain} · 本地结构化兜底）\n\n"
        f"1. **核心事实与信号提炼**：{zh}\n"
        f"2. **主体与类型**：第一主体 `{'、'.join(p['actors'])}`｜类型 `{'、'.join(p['sig_types'])}`｜基调 `{p['tone']}`\n"
        f"3. **意图与博弈对象**：主要对象 `{'、'.join(p['targets'])}`；核心信息：{summary or p['base']}\n"
        f"4. **多维度影响评估**：关注地缘政治、产业/资本、监管及盟友协调连锁反应。\n"
        f"5. **情景推演（A/B/C）**：A基准延续；B升级/监管加码；C缓和/澄清替代。\n"
        f"6. **后续关键观察指标**：官方公告、关键人物表态、监管/资本动作、主流媒体跟进。\n"
        f"7. **结论与元数据**：置信度：中；紧迫度：中；时间窗口：1-4周。"
    )


def run_smart_assessment(it, extra_text="", force_mil=False):
    raw = str(it.get("title") or "").strip()
    zh = str(it.get("title_zh") or raw).strip()
    src = str(it.get("source") or "未知")
    url = str(it.get("url") or "")
    summary = str(it.get("summary") or "").strip()
    pub = str(it.get("published_at") or it.get("seendate") or "未知")
    txt_all = f"{raw} {zh} {summary} {extra_text}"
    domain = detect_analysis_domain(it, force_mil)
    if domain == "军事装备与调动":
        d = extract_mil_details(it)
        ctx = f"装备类型:{d['equip_type']} | 具体型号:{d['model']} | 位置:{d['location']} | 已有下一步:{d['next_move']} | 目标:{d['target']}"
    else:
        p = extract_signal_profile(it)
        ctx = f"第一主体:{'、'.join(p['actors'])} | 信号类型:{'、'.join(p['sig_types'])} | 对象:{'、'.join(p['targets'])} | 基调:{p['tone']}"
    prompt = f"""你是资深全球政军、地缘战略、科技商业与产业情报研判专家。基于给定情报输出全面、准确、可核查的研判报告（Markdown），严格区分事实与推断，禁止编造。
【情报】标题：{zh}｜原标题：{raw}｜来源：{src}｜时间：{pub}｜链接：{url}｜自动定性：{domain}｜特征：{ctx}｜摘要：{summary or '无'}｜补充：{(extra_text or '无')[:2400]}
【必须包含7节】
## 1. 核心事实与信号提炼
## 2. 领域定性与战略意图
## 3. 相关方与博弈矩阵
## 4. 多维度影响评估
## 5. 情景推演（A/B/C，给概率%与触发条件，不得写“不适用”）
## 6. 后续关键观察指标（4-6个可验证信号）
## 7. 综合研判结论与元数据（结论/置信度/紧迫度/时间窗口/待核实项）
"""
    out = call_deepseek(prompt, 2200)
    if out and len(out.strip()) > 120:
        return out.strip()
    try:
        core_out = core.generate_smart_assessment(raw, txt_all, src, url)
        if core_out and ("不适用" not in core_out[:600] or domain == "军事装备与调动"):
            return core_out
    except Exception:
        pass
    return build_fallback_assessment(it, domain)


# ================= 专业股票走势与投研 =================
STOCK_SYMBOLS = {
    "标普500 (^GSPC)": {"sym": "^GSPC", "em": "100.SPX", "base": 5200, "type": "美股指数"},
    "纳斯达克 (^IXIC)": {"sym": "^IXIC", "em": "100.NDX", "base": 16500, "type": "美股指数"},
    "道琼斯 (^DJI)": {"sym": "^DJI", "em": "100.DJI", "base": 39000, "type": "美股指数"},
    "上证指数 (000001.SS)": {"sym": "000001.SS", "em": "1.000001", "base": 3050, "type": "A股指数"},
    "恒生指数 (^HSI)": {"sym": "^HSI", "em": "100.HSI", "base": 18500, "type": "港股指数"},
    "日经225 (^N225)": {"sym": "^N225", "em": "100.N225", "base": 38500, "type": "日股指数"},
    "英伟达 (NVDA)": {"sym": "NVDA", "em": "105.NVDA", "base": 130, "type": "美股个股"},
    "特斯拉 (TSLA)": {"sym": "TSLA", "em": "105.TSLA", "base": 240, "type": "美股个股"},
    "苹果 (AAPL)": {"sym": "AAPL", "em": "105.AAPL", "base": 210, "type": "美股个股"},
    "微软 (MSFT)": {"sym": "MSFT", "em": "105.MSFT", "base": 420, "type": "美股个股"},
    "台积电 (TSM)": {"sym": "TSM", "em": "106.TSM", "base": 180, "type": "美股ADR"},
    "黄金期货 (GC=F)": {"sym": "GC=F", "em": "101.GC00Y", "base": 2600, "type": "商品期货"},
}


@st.cache_data(ttl=600, show_spinner=False)
def fetch_stock_history(symbol_key, period="6mo"):
    info = STOCK_SYMBOLS.get(symbol_key)
    if not info:
        return pd.DataFrame(), "未知标的", False
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{info['sym']}?range={period}&interval=1d"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if r.status_code == 200:
            res = r.json().get("chart", {}).get("result", [])
            if res:
                ts = res[0].get("timestamp") or []
                q = res[0].get("indicators", {}).get("quote", [{}])[0]
                opens, highs, lows, closes, vols = q.get("open") or [], q.get("high") or [], q.get("low") or [], q.get("close") or [], q.get("volume") or []
                rows = []
                for i, t in enumerate(ts):
                    if i < len(closes) and closes[i] is not None:
                        c = float(closes[i])
                        o = float(opens[i]) if i < len(opens) and opens[i] is not None else c
                        h = float(highs[i]) if i < len(highs) and highs[i] is not None else c
                        l = float(lows[i]) if i < len(lows) and lows[i] is not None else c
                        v = float(vols[i]) if i < len(vols) and vols[i] is not None else 0.0
                        rows.append({"date": pd.to_datetime(t, unit="s").date(), "open": o, "high": h, "low": l, "close": c, "volume": v})
                if len(rows) >= 5:
                    df = pd.DataFrame(rows).drop_duplicates("date").sort_values("date")
                    return df, "Yahoo Finance 实时行情", True
    except Exception:
        pass
    try:
        lmt = {"1mo": 30, "3mo": 70, "6mo": 140, "1y": 260, "2y": 520}.get(period, 140)
        url = f"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid={info['em']}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58&klt=101&fqt=1&end=20500101&lmt={lmt}"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if r.status_code == 200:
            klines = r.json().get("data", {}).get("klines") or []
            rows = []
            for line in klines:
                parts = line.split(",")
                if len(parts) >= 6:
                    rows.append({"date": parts[0], "open": float(parts[1]), "close": float(parts[2]), "high": float(parts[3]), "low": float(parts[4]), "volume": float(parts[5])})
            if len(rows) >= 5:
                df = pd.DataFrame(rows)
                df["date"] = pd.to_datetime(df["date"]).dt.date
                return df.sort_values("date"), "东方财富 K线接口", True
    except Exception:
        pass
    n = {"1mo": 22, "3mo": 66, "6mo": 130, "1y": 250, "2y": 500}.get(period, 130)
    base = float(info["base"])
    seed = sum(ord(ch) for ch in symbol_key)
    rows = []
    price = base
    end_dt = pd.Timestamp.today().date()
    for i in range(n):
        d = end_dt - pd.Timedelta(days=n - 1 - i)
        wave = math.sin((i + seed) * 0.13) * 0.009 + math.cos((i + seed) * 0.05) * 0.005 + 0.0007
        prev = price
        price = max(1.0, price * (1 + wave))
        o = prev * (1 + math.sin(i * 0.7 + seed) * 0.003)
        h = max(o, price) * (1 + abs(math.sin(i * 0.3 + seed)) * 0.006)
        l = min(o, price) * (1 - abs(math.cos(i * 0.4 + seed)) * 0.006)
        v = 1e6 * (1 + abs(math.sin(i * 0.2 + seed)) * 2)
        rows.append({"date": d, "open": round(o, 2), "high": round(h, 2), "low": round(l, 2), "close": round(price, 2), "volume": round(v, 0)})
    return pd.DataFrame(rows), "模拟兜底行情（外部接口暂不可达）", False


def compute_stock_metrics(df):
    if df.empty or len(df) < 5:
        return None
    d = df.copy().sort_values("date")
    d["MA5"] = d["close"].rolling(5).mean()
    d["MA20"] = d["close"].rolling(20, min_periods=5).mean()
    d["MA60"] = d["close"].rolling(60, min_periods=10).mean()
    delta = d["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, 1e-9)
    d["RSI14"] = 100 - (100 / (1 + rs))
    ema12 = d["close"].ewm(span=12, adjust=False).mean()
    ema26 = d["close"].ewm(span=26, adjust=False).mean()
    d["DIF"] = ema12 - ema26
    d["DEA"] = d["DIF"].ewm(span=9, adjust=False).mean()
    d["MACD_HIST"] = (d["DIF"] - d["DEA"]) * 2
    last = d.iloc[-1]
    latest = float(last["close"])
    prev = float(d.iloc[-2]["close"]) if len(d) >= 2 else latest
    day_pct = (latest - prev) / prev * 100 if prev else 0.0
    first_close = float(d.iloc[0]["close"])
    period_pct = (latest - first_close) / first_close * 100 if first_close else 0.0
    ma5 = float(last["MA5"]) if pd.notna(last["MA5"]) else latest
    ma20 = float(last["MA20"]) if pd.notna(last["MA20"]) else latest
    ma60 = float(last["MA60"]) if pd.notna(last["MA60"]) else latest
    rsi = float(last["RSI14"]) if pd.notna(last["RSI14"]) else 50.0
    dif = float(last["DIF"]) if pd.notna(last["DIF"]) else 0.0
    dea = float(last["DEA"]) if pd.notna(last["DEA"]) else 0.0
    hist = float(last["MACD_HIST"]) if pd.notna(last["MACD_HIST"]) else 0.0
    if latest > ma20 and ma5 > ma20 and (ma60 <= ma20 or latest > ma60):
        ma_trend = "多头排列/上行"
    elif latest < ma20 and ma5 < ma20 and (latest < ma60):
        ma_trend = "空头排列/下行"
    else:
        ma_trend = "均线交织/震荡"
    macd_state = "金叉/红柱" if dif > dea and hist > 0 else ("死叉/绿柱" if dif < dea and hist < 0 else "收敛/粘合")
    rsi_state = "超买(>70)" if rsi >= 70 else ("超卖(<30)" if rsi <= 30 else ("偏强(55-70)" if rsi >= 55 else ("偏弱(30-45)" if rsi <= 45 else "中性")))
    rets = d["close"].pct_change().dropna()
    vol_annual = float(rets.std() * math.sqrt(252) * 100) if len(rets) >= 5 else 0.0
    cummax = d["close"].cummax()
    drawdown = (d["close"] / cummax - 1)
    max_dd = float(drawdown.min() * 100)
    high20 = float(d["close"].tail(20).max())
    low20 = float(d["close"].tail(20).min())
    score = 0
    if latest > ma20:
        score += 1
    if ma5 > ma20:
        score += 1
    if dif > dea:
        score += 1
    if 45 <= rsi <= 70:
        score += 1
    if max_dd > -15:
        score += 1
    signal = "偏多观察" if score >= 4 else ("中性/等待" if score >= 2 else "偏弱/防守")
    return {
        "df": d, "latest": latest, "day_pct": day_pct, "period_pct": period_pct,
        "ma5": ma5, "ma20": ma20, "ma60": ma60, "ma_trend": ma_trend,
        "rsi": rsi, "rsi_state": rsi_state, "dif": dif, "dea": dea, "hist": hist, "macd_state": macd_state,
        "vol_annual": vol_annual, "max_dd": max_dd, "high20": high20, "low20": low20, "signal": signal,
    }


def render_stock_chart_panel():
    st.markdown("#### 📈 专业行情与技术分析工作台")
    c1, c2, c3 = st.columns([3, 1, 1])
    with c1:
        selected_keys = st.multiselect(
            "选择标的（单标的看K线+MACD+RSI；多标的看归一化收益对比）",
            list(STOCK_SYMBOLS.keys()),
            default=["标普500 (^GSPC)", "纳斯达克 (^IXIC)", "上证指数 (000001.SS)", "英伟达 (NVDA)", "特斯拉 (TSLA)"],
            key="stock_chart_symbols"
        )
    with c2:
        period = st.selectbox("时间区间", ["1mo", "3mo", "6mo", "1y", "2y"], index=2, format_func=lambda x: {"1mo": "近1月", "3mo": "近3月", "6mo": "近6月", "1y": "近1年", "2y": "近2年"}[x], key="stock_chart_period")
    with c3:
        view_mode = st.selectbox("图表视图", ["自动（单标的K线/多标的对比）", "多标的归一化收益对比"], index=0, key="stock_chart_view")

    if not selected_keys:
        st.info("请至少选择一个标的。")
        return "", pd.DataFrame()

    all_metrics = {}
    chart_frames = []
    rows_table = []
    for key in selected_keys:
        df, src, is_real = fetch_stock_history(key, period)
        m = compute_stock_metrics(df)
        if not m:
            continue
        all_metrics[key] = (m, src, is_real)
        d = m["df"].copy()
        d["标的"] = key
        chart_frames.append(d)
        rows_table.append({
            "标的": key, "数据源": src, "最新价": round(m["latest"], 2), "日涨跌%": round(m["day_pct"], 2),
            "区间涨跌%": round(m["period_pct"], 2), "MA5": round(m["ma5"], 2), "MA20": round(m["ma20"], 2),
            "MA60": round(m["ma60"], 2), "均线趋势": m["ma_trend"], "RSI14": round(m["rsi"], 1),
            "RSI状态": m["rsi_state"], "MACD": m["macd_state"], "年化波动%": round(m["vol_annual"], 1),
            "最大回撤%": round(m["max_dd"], 1), "20日高/低": f"{m['high20']:.2f}/{m['low20']:.2f}", "综合信号": m["signal"],
        })

    if not rows_table:
        st.warning("未获取到有效行情数据。")
        return "", pd.DataFrame()

    metrics_df = pd.DataFrame(rows_table)
    st.dataframe(metrics_df, width="stretch", hide_index=True)

    use_single_kline = (len(selected_keys) == 1) or (view_mode == "自动（单标的K线/多标的对比）" and len(selected_keys) == 1)
    if use_single_kline:
        key = selected_keys[0]
        m, src, is_real = all_metrics[key]
        d = m["df"]
        fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.04, row_heights=[0.58, 0.18, 0.24], subplot_titles=(f"{key} K线 + 均线", "成交量", "RSI(14)"))
        fig.add_trace(go.Candlestick(x=d["date"], open=d["open"], high=d["high"], low=d["low"], close=d["close"], name="K线", increasing_line_color="#dc2626", decreasing_line_color="#16a34a"), row=1, col=1)
        fig.add_trace(go.Scatter(x=d["date"], y=d["MA5"], mode="lines", name="MA5", line=dict(width=1.2, color="#f59e0b")), row=1, col=1)
        fig.add_trace(go.Scatter(x=d["date"], y=d["MA20"], mode="lines", name="MA20", line=dict(width=1.2, color="#2563eb")), row=1, col=1)
        fig.add_trace(go.Scatter(x=d["date"], y=d["MA60"], mode="lines", name="MA60", line=dict(width=1.2, color="#7c3aed")), row=1, col=1)
        fig.add_trace(go.Bar(x=d["date"], y=d["volume"], name="成交量", marker_color="#94a3b8"), row=2, col=1)
        fig.add_trace(go.Scatter(x=d["date"], y=d["RSI14"], mode="lines", name="RSI14", line=dict(color="#0ea5e9", width=1.4)), row=3, col=1)
        fig.add_hline(y=70, line_dash="dot", line_color="#ef4444", row=3, col=1)
        fig.add_hline(y=30, line_dash="dot", line_color="#16a34a", row=3, col=1)
        fig.add_hline(y=50, line_dash="dot", line_color="#94a3b8", row=3, col=1)
        fig.update_layout(height=760, margin=dict(l=0, r=0, t=40, b=0), xaxis_rangeslider_visible=False, legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1), title=dict(text=f"{key} 专业K线与技术指标（{period}）"))
        st.plotly_chart(fig, width="stretch", key=f"stock_kline_{core.stable_key(key + period)}")
    else:
        fig = go.Figure()
        for key in selected_keys:
            if key not in all_metrics:
                continue
            m, src, _ = all_metrics[key]
            d = m["df"].copy()
            base = float(d["close"].iloc[0]) or 1.0
            d["norm"] = (d["close"] / base - 1) * 100
            fig.add_trace(go.Scatter(x=d["date"], y=d["norm"], mode="lines", name=key))
        fig.update_layout(height=520, margin=dict(l=0, r=0, t=40, b=0), title=dict(text=f"多标的归一化收益对比（{period}）"), xaxis_title="日期", yaxis_title="累计涨跌幅(%)", hovermode="x unified", legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1))
        st.plotly_chart(fig, width="stretch", key=f"stock_compare_{core.stable_key('|'.join(selected_keys) + period)}")

    if chart_frames:
        merged = pd.concat(chart_frames, ignore_index=True)
        st.download_button(
            "📥 下载行情与技术指标 CSV",
            data=merged.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"stock_pro_{period}.csv",
            mime="text/csv",
            width="stretch",
            key=f"dl_stock_csv_pro_{core.stable_key('|'.join(selected_keys[:3]) + period)}"
        )

    tech_lines = []
    for _, row in metrics_df.iterrows():
        tech_lines.append(
            f"{row['标的']}：最新 {row['最新价']}，日涨跌 {row['日涨跌%']}%，区间涨跌 {row['区间涨跌%']}%，"
            f"MA5 {row['MA5']}/MA20 {row['MA20']}/MA60 {row['MA60']}，{row['均线趋势']}；"
            f"RSI14 {row['RSI14']}({row['RSI状态']})；MACD {row['MACD']}；年化波动 {row['年化波动%']}%；"
            f"最大回撤 {row['最大回撤%']}%；20日高/低 {row['20日高/低']}；信号 {row['综合信号']}。"
        )
    technical_summary = "\n".join(tech_lines)
    return technical_summary, metrics_df


def run_global_stock_analysis(stock_items, technical_summary=""):
    compact_news = []
    for it in (stock_items or [])[:30]:
        t = str(it.get("title_zh") or it.get("title") or "").strip()
        s = str(it.get("summary") or "").strip()
        src = str(it.get("source") or "")
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        if t:
            compact_news.append(f"- [{pub}] {t}（{src}）{('：' + s[:180]) if s else ''}")
    news_block = "\n".join(compact_news[:25]) or "- 暂无最新抓取资讯"
    tech_block = technical_summary or "暂无技术面数据"
    prompt = f"""你是机构级全球宏观与跨市场股票投资策略师。请基于【专业技术面指标】与【最新全球股市/宏观情报】，输出专业、可执行、可核查的全球股票投研报告（Markdown）。禁止编造具体未给出的行情数字，不承诺收益，必须包含风险提示与免责声明。

【专业技术面指标（真实计算）】
{tech_block}

【最新全球股市/宏观情报】
{news_block}

【输出结构，必须包含以下二级标题】
## 1. 执行摘要与市场温度
## 2. 宏观流动性、估值与盈利框架
## 3. 核心指数与个股技术面诊断
## 4. 行业配置与风格轮动矩阵
## 5. 情景推演与概率
## 6. 组合构建与风险预算
## 7. 未来1-4周事件日历与可验证观察指标
## 8. 风险提示与免责声明
"""
    out = call_deepseek(prompt, 2400)
    if out and len(out.strip()) > 120:
        return out.strip()
    return (
        f"### 📈 全球股票专业投研报告（本地结构化兜底）\n\n"
        f"## 1. 执行摘要与市场温度\n{tech_block}\n\n"
        f"## 2. 宏观流动性、估值与盈利框架\n关注美联储路径、美债收益率、美元、通胀与盈利预期；高估值成长对利率敏感。\n\n"
        f"## 3. 技术面诊断\n依据上方均线、RSI、MACD、波动率与回撤综合判断趋势与拥挤度。\n\n"
        f"## 4. 行业配置矩阵\n- AI算力/半导体：超配（分批建仓，警惕估值与出口管制）\n- 国防安全：标配偏超配\n- 能源资源：标配（地缘与通胀对冲）\n- 高股息防御：标配\n- 关税敏感出口链：低配\n\n"
        f"## 5. 情景推演\n基准软着陆55%；再通胀/流动性收紧25%；衰退/地缘冲击20%。\n\n"
        f"## 6. 组合与风险预算\n稳健型股票35%-50%；均衡型55%-70%；进取型75%-85%。单一高波动板块不超25%，分批建仓，预设止损与再平衡。\n\n"
        f"## 7. 观察指标\n美联储议息、CPI/非农、10年期美债收益率、美元、科技巨头财报资本开支、关税与地缘事件。\n\n"
        f"## 8. 风险提示与免责声明\n本文基于公开资讯与技术指标推演，仅供研究参考，不构成个别证券买卖建议或收益承诺；市场有风险，投资需谨慎。"
    )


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
        st.download_button("🌐 下载正式 HTML", data=hc.encode("utf-8"), file_name=f"report_{core.stable_key(title)}.html", mime="text/html", width="stretch", key=f"dl_html_{tk}")
    with c2:
        if st.button("👁️ 预览正式 HTML", key=f"prev_html_btn_{tk}", width="stretch"):
            st.session_state[f"html_{tk}"] = hc
    if f"html_{tk}" in st.session_state:
        components.html(st.session_state[f"html_{tk}"], height=650, scrolling=True)


def render_signal_overview(signal_items):
    profiles = [extract_signal_profile(it) for it in signal_items]
    actor_counts, type_counts, tone_counts = {}, {}, {}
    for p in profiles:
        if p["actors"]:
            a = p["actors"][0]
            actor_counts[a] = actor_counts.get(a, 0) + 1
        for t in p["sig_types"][:2]:
            type_counts[t] = type_counts.get(t, 0) + 1
        tone_counts[p["tone"]] = tone_counts.get(p["tone"], 0) + 1
    hard_cnt = sum(v for k, v in tone_counts.items() if "强硬" in k)
    soft_cnt = sum(v for k, v in tone_counts.items() if "缓和" in k)
    high_cnt = sum(1 for p in profiles if p["importance"] == "高")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("对外政治信号", len(signal_items))
    c2.metric("涉及主体", len(actor_counts))
    c3.metric("高优先信号", high_cnt)
    c4.metric("强硬/对抗", hard_cnt)
    c5.metric("缓和/接触", soft_cnt)
    top_actors = sorted(actor_counts.items(), key=lambda x: -x[1])[:10]
    top_types = sorted(type_counts.items(), key=lambda x: -x[1])[:8]
    if top_actors or top_types:
        col1, col2 = st.columns(2)
        with col1:
            if top_actors:
                adf = pd.DataFrame([{"主体": k, "信号数": v} for k, v in top_actors])
                st.plotly_chart(px.bar(adf, x="信号数", y="主体", orientation="h", title="第一主体分布"), width="stretch")
        with col2:
            if top_types:
                tdf = pd.DataFrame([{"信号类型": k, "数量": v} for k, v in top_types])
                st.plotly_chart(px.bar(tdf, x="数量", y="信号类型", orientation="h", title="信号类型分布"), width="stretch")
    top_actor_str = "、".join([f"{k}({v})" for k, v in top_actors[:6]]) or "暂无"
    top_type_str = "、".join([f"{k}({v})" for k, v in top_types[:5]]) or "暂无"
    st.info(f"📌 **结构化信号速览：** 第一主体：{top_actor_str}；主要信号类型：{top_type_str}；基调对比：强硬/对抗 {hard_cnt} 条，缓和/接触 {soft_cnt} 条，中性/观察 {len(signal_items)-hard_cnt-soft_cnt} 条。")


def render_scope_digest(scope, scoped_signals):
    if not scoped_signals:
        return
    if "总览" in scope:
        actor_c, type_c, tone_c = {}, {}, {}
        major_led = other_led = bloc_led = 0
        for it in scoped_signals:
            p = extract_signal_profile(it)
            orgs = extract_bloc_orgs(it)
            primary = p["actors"][0] if p["actors"] else ""
            if orgs and primary not in MAJOR_POWERS:
                bloc_led += 1
            elif primary in MAJOR_POWERS:
                major_led += 1
            else:
                other_led += 1
            if primary:
                actor_c[primary] = actor_c.get(primary, 0) + 1
            for t in p["sig_types"][:2]:
                type_c[t] = type_c.get(t, 0) + 1
            tone_c[p["tone"]] = tone_c.get(p["tone"], 0) + 1
        top_a = "、".join([f"{k}({v})" for k, v in sorted(actor_c.items(), key=lambda x: -x[1])[:6]]) or "暂无"
        top_t = "、".join([f"{k}({v})" for k, v in sorted(type_c.items(), key=lambda x: -x[1])[:4]]) or "暂无"
        hard_n = sum(v for k, v in tone_c.items() if "强硬" in k)
        soft_n = sum(v for k, v in tone_c.items() if "缓和" in k)
        st.markdown(
            f'<div class="sig-ai-box">📌 <b>总览速览（全量 {len(scoped_signals)} 条）：</b>第一主体：{html.escape(top_a)}；主要信号类型：{html.escape(top_t)}；'
            f'结构：大国主导 {major_led} 条 / 中小国家及其他主体 {other_led} 条 / 多边组织与全球性 {bloc_led} 条；'
            f'基调：强硬/对抗 {hard_n} 条，缓和/接触 {soft_n} 条。</div>',
            unsafe_allow_html=True
        )
    elif "大国" in scope:
        power_counts, target_counts, type_counts, tone_counts = {}, {}, {}, {}
        for it in scoped_signals:
            p = extract_signal_profile(it)
            primary = p["actors"][0] if p["actors"] else ""
            if primary in MAJOR_POWERS:
                power_counts[primary] = power_counts.get(primary, 0) + 1
            for tg in p["targets"][:1]:
                target_counts[tg] = target_counts.get(tg, 0) + 1
            for stp in p["sig_types"][:2]:
                type_counts[stp] = type_counts.get(stp, 0) + 1
            tone_counts[p["tone"]] = tone_counts.get(p["tone"], 0) + 1
        top_p = "、".join([f"{k}({v})" for k, v in sorted(power_counts.items(), key=lambda x: -x[1])[:6]]) or "暂无"
        top_tg = "、".join([f"{k}({v})" for k, v in sorted(target_counts.items(), key=lambda x: -x[1])[:5]]) or "暂无"
        top_type = "、".join([f"{k}({v})" for k, v in sorted(type_counts.items(), key=lambda x: -x[1])[:4]]) or "暂无"
        hard_n = sum(v for k, v in tone_counts.items() if "强硬" in k)
        soft_n = sum(v for k, v in tone_counts.items() if "缓和" in k)
        st.markdown(
            f'<div class="sig-ai-box">🏛️ <b>大国视角速览（全量 {len(scoped_signals)} 条）：</b>主要大国主体：{html.escape(top_p)}；'
            f'主要针对/博弈对象：{html.escape(top_tg)}；动作类型：{html.escape(top_type)}；强硬/对抗 {hard_n} 条，缓和/接触 {soft_n} 条。</div>',
            unsafe_allow_html=True
        )
    else:
        region_counts, org_counts, tone_counts = {}, {}, {}
        for it in scoped_signals:
            regions = classify_hot_regions(it) or ["跨区域"]
            orgs = extract_bloc_orgs(it)
            for rg in regions:
                region_counts[rg] = region_counts.get(rg, 0) + 1
            for og in orgs:
                org_counts[og] = org_counts.get(og, 0) + 1
            p = extract_signal_profile(it)
            tone_counts[p["tone"]] = tone_counts.get(p["tone"], 0) + 1
        top_r = "、".join([f"{k}({v})" for k, v in sorted(region_counts.items(), key=lambda x: -x[1])[:5]]) or "暂无"
        top_o = "、".join([f"{k}({v})" for k, v in sorted(org_counts.items(), key=lambda x: -x[1])[:5]]) or "暂无"
        hard_n = sum(v for k, v in tone_counts.items() if "强硬" in k)
        soft_n = sum(v for k, v in tone_counts.items() if "缓和" in k)
        st.markdown(
            f'<div class="sig-ai-box">🌏 <b>区域热点与阵营速览（全量 {len(scoped_signals)} 条）：</b>热点区域：{html.escape(top_r)}；'
            f'阵营/多边组织：{html.escape(top_o)}；区域强硬/对抗 {hard_n} 条，缓和/斡旋 {soft_n} 条。</div>',
            unsafe_allow_html=True
        )


def render_signal_card(it, prefix="sig", show_sim=False, zh_title=None):
    raw = str(it.get("title", "无标题")).replace("\n", " ").strip()
    zh = zh_title or it.get("title_zh") or (core.translate_titles((raw,))[0] if raw else raw)
    src = it.get("source", "未知")
    url = it.get("url", "")
    pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
    ents = core.parse_entities(it.get("entities"))
    src_info = core.get_source_level(raw, src)
    k = core.stable_key(f"{prefix}|{raw}|{url}")
    p = extract_signal_profile(it)
    regions = classify_hot_regions(it)
    orgs = extract_bloc_orgs(it)
    with st.container(border=True):
        st.subheader(f"🌐 {zh}")
        if zh and zh != raw:
            st.caption(f"原文：{raw}")
        badges = (
            f'<span class="badge {src_info["css"]}">{src_info["label"]} · {src_info["media"]}</span>'
            f'<span class="badge badge-low">来源：{src}</span>'
            f'<span class="badge badge-mid">第一主体：{p["actors"][0] if p["actors"] else "多国/国际"}</span>'
            f'<span class="badge badge-high">信号类型：{"、".join(p["sig_types"])}</span>'
            f'<span class="badge badge-low">对象：{"、".join(p["targets"])}</span>'
            f'<span class="badge badge-mid">基调：{p["tone"]}</span>'
            f'<span class="badge badge-low">重要性：{p["importance"]}</span>'
        )
        if len(p["actors"]) > 1:
            badges += f'<span class="badge badge-low">其他主体：{"、".join(p["actors"][1:4])}</span>'
        if regions:
            badges += f'<span class="badge badge-low">热点区域：{"、".join(regions)}</span>'
        if orgs:
            badges += f'<span class="badge badge-low">阵营/组织：{"、".join(orgs[:3])}</span>'
        if show_sim and it.get("similarity") is not None:
            badges += f'<span class="badge badge-high">匹配 {float(it["similarity"])*100:.1f}%</span>'
        st.markdown(badges, unsafe_allow_html=True)
        st.caption(f"🕒 {pub or '未知'}")
        st.markdown(f'<div class="sig-ai-box">🧠 <b>AI信号分析判断：</b>{html.escape(p["ai_judgment"])}</div>', unsafe_allow_html=True)
        if ents:
            st.markdown("".join([f'<span class="tag-entity">{e.get("text")}({e.get("label")})</span>' for e in ents[:10]]), unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            if url:
                st.link_button("🔗 原文", url, width="stretch")
        ak = f"assess_{k}"
        with c2:
            if st.button("🧠 AI深度研判", key=f"btn_sig_a_{k}", width="stretch", type="primary") and consume_llm():
                with st.spinner("正在生成领域自适应全面研判..."):
                    txt, _ = core.fetch_article_content_with_cache(url, raw)
                    st.session_state[ak] = run_smart_assessment(it, txt or it.get("summary", ""), force_mil=False)
        with c3:
            if st.button("🕵️‍♂️ 多源验证", key=f"btn_sig_c_{k}", width="stretch") and consume_llm():
                with st.spinner("正在多源验证..."):
                    rel = core.fetch_google_rss(zh[:50], True, 5) or core.fetch_google_rss(zh[:50], False, 5)
                    st.session_state[f"cross_{k}"] = core.analyze_multi_source(zh, tuple([raw] + [x.get("title", "") for x in rel[:5]]))
        with c4:
            if not READONLY and st.button("📱 微信", key=f"btn_sig_p_{k}", width="stretch"):
                st.success("已推送" if core.send_to_wecom(f"【政治信号】{zh}\n> {p['ai_judgment'][:180]}\n[原文]({url})") == "success" else "推送失败")
        if ak in st.session_state:
            with st.container(border=True):
                st.markdown(st.session_state[ak])
                render_conf(st.session_state[ak])
                if not READONLY and st.button("📌 存入判断台账", key=f"btn_sig_l_{k}", width="stretch"):
                    ok = core.save_assessment_to_ledger(it, st.session_state[ak])
                    st.success("✅ 已存入台账" if ok else "❌ 保存失败")
        if f"cross_{k}" in st.session_state:
            with st.container(border=True):
                st.markdown("### 📊 多源交叉验证")
                st.markdown(st.session_state[f"cross_{k}"])


def render_signal_paged(items, prefix, page_key=None, export_title="全球对外政治信号清单"):
    pk = page_key or f"page_{prefix}"
    filtered = core.apply_filters(items, filter_days, selected_sources, min_rank, sort_by)
    if not filtered:
        st.info("当前筛选条件下暂无政治信号。")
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
    render_formal(filtered[:30], export_title, key_prefix=f"fmt_{prefix}")
    start = (page - 1) * page_size
    page_items = filtered[start:start + page_size]
    missing = [i for i, it in enumerate(page_items) if not it.get("title_zh") and re.search(r"[a-zA-Z]{4,}", str(it.get("title", "")))]
    zh_list = core.translate_titles(tuple([str(page_items[i].get("title", "")).strip() for i in missing])) if missing else []
    zh_map = {missing[i]: zh_list[i] for i in range(min(len(missing), len(zh_list)))}
    for i, it in enumerate(page_items):
        render_signal_card(it, f"{prefix}_{start + i}", False, it.get("title_zh") or zh_map.get(i))


def render_card(it, prefix="item", show_sim=False, zh_title=None, force_mil=False):
    raw = str(it.get("title", "无标题")).replace("\n", " ").strip()
    zh = zh_title or it.get("title_zh") or (core.translate_titles((raw,))[0] if raw else raw)
    src = it.get("source", "未知")
    url = it.get("url", "")
    pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
    ents = core.parse_entities(it.get("entities"))
    src_info = core.get_source_level(raw, src)
    k = core.stable_key(f"{prefix}|{raw}|{url}")
    mil_flag = force_mil or is_mil_item(it)
    with st.container(border=True):
        st.subheader(f"📰 {zh}")
        if zh and zh != raw:
            st.caption(f"原文：{raw}")
        badges = f'<span class="badge {src_info["css"]}">{src_info["label"]} · {src_info["media"]}</span><span class="badge badge-low">来源：{src}</span>'
        if mil_flag:
            detail = extract_mil_details(it)
            badges += f'<span class="badge badge-mid">型号：{detail["model"]}</span><span class="badge badge-low">位置：{detail["location"]}</span>'
        else:
            p = extract_signal_profile(it)
            badges += f'<span class="badge badge-mid">主体：{p["actors"][0] if p["actors"] else "多国"}</span>'
        if show_sim and it.get("similarity") is not None:
            badges += f'<span class="badge badge-high">匹配 {float(it["similarity"])*100:.1f}%</span>'
        st.markdown(badges, unsafe_allow_html=True)
        st.caption(f"🕒 {pub or '未知'}")
        if mil_flag:
            detail = extract_mil_details(it)
            st.warning(f"📍 **当前位置：** {detail['location']} | 🧭 **下一步去向：** {detail['next_move']} | 🎯 **针对目标：** {detail['target']}")
        if it.get("summary"):
            st.info(f"🤖 **摘要：** {it['summary']}")
        if ents:
            st.markdown("".join([f'<span class="tag-entity">{e.get("text")}({e.get("label")})</span>' for e in ents[:10]]), unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            if url:
                st.link_button("🔗 原文", url, width="stretch")
        ak = f"assess_{k}"
        with c2:
            if st.button("🧠 智能研判", key=f"btn_a_{k}", width="stretch", type="primary") and consume_llm():
                with st.spinner("正在生成全面准确的结构化研判..."):
                    txt, _ = core.fetch_article_content_with_cache(url, raw)
                    st.session_state[ak] = run_smart_assessment(it, txt or it.get("summary", ""), force_mil=force_mil)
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


def render_paged(items, prefix, show_sim=False, page_key=None, export_title="专业简报", include_formal=True, force_mil=False):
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
        render_card(it, f"{prefix}_{start + i}", show_sim, it.get("title_zh") or zh_map.get(i), force_mil=force_mil)


def render_mil_overview(items):
    clean_items = [it for it in items if is_mil_item(it)][:30]
    if not clean_items:
        st.info("暂无有效装备调动情报，请先抓取。")
        return
    details = [extract_mil_details(it) for it in clean_items]
    map_rows = [d for d in details if d.get("lat") is not None and d.get("lon") is not None]
    seen_coords = {}
    for d in map_rows:
        base = (round(float(d["lat"]), 1), round(float(d["lon"]), 1))
        cnt = seen_coords.get(base, 0)
        seen_coords[base] = cnt + 1
        if cnt > 0:
            angle = cnt * 1.3
            d["lat"] = float(d["lat"]) + math.sin(angle) * 0.55
            d["lon"] = float(d["lon"]) + math.cos(angle) * 0.55
    if map_rows:
        df = pd.DataFrame(map_rows)
        type_colors = {"航母": "#dc2626", "驱逐舰": "#2563eb", "舰艇": "#0ea5e9", "潜艇": "#7c3aed", "战机": "#f59e0b", "导弹": "#db2777", "部队调动": "#059669", "装备调动": "#64748b"}
        fig = px.scatter_geo(df, lat="lat", lon="lon", text="model", hover_name="title", hover_data={"equip_type": True, "model": True, "location": True, "next_move": True, "target": True, "lat": False, "lon": False}, color="equip_type", color_discrete_map=type_colors, projection="natural earth")
        fig.update_traces(marker=dict(size=14, line=dict(width=1.5, color="#ffffff")), textposition="top center", textfont=dict(size=11, color="#0f172a"))
        fig.update_layout(height=560, margin=dict(l=0, r=0, t=36, b=0), title=dict(text="全球具体装备型号与当前位置分布", font=dict(size=16)), geo=dict(bgcolor="rgba(0,0,0,0)", showland=True, landcolor="#e2e8f0", showocean=True, oceancolor="#f8fafc", showcountries=True, countrycolor="#cbd5e1", showcoastlines=True, coastlinecolor="#94a3b8", showframe=False), paper_bgcolor="rgba(0,0,0,0)", legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1))
        st.plotly_chart(fig, width="stretch", key=f"mil_map_{core.stable_key(str([r['model'] for r in map_rows[:5]]))}")
    else:
        st.info("这些情报尚未解析出具体海域/基地坐标，请查看下方装备位置清单或点击单条智能研判。")
    st.markdown("#### 📋 装备具体位置与动向清单")
    for d in details:
        raw_it = d["raw"]
        url = str(raw_it.get("url") or "")
        k = core.stable_key(f"mil_detail|{d['model']}|{d['location']}|{d['title']}")
        with st.container(border=True):
            st.markdown(f'<div class="mil-card-title">🛳️ {html.escape(d["model"])} <span class="badge badge-mid">{html.escape(d["equip_type"])}</span><span class="badge badge-low">📍 {html.escape(d["location"])}</span></div>', unsafe_allow_html=True)
            st.markdown(f'<div class="mil-card-line">🧭 <b>下一步去向：</b>{html.escape(d["next_move"])} &nbsp;|&nbsp; 🎯 <b>针对目标：</b>{html.escape(d["target"])}</div>', unsafe_allow_html=True)
            analysis_short = d["analysis"].replace("\n", " ").strip()
            if len(analysis_short) > 160:
                analysis_short = analysis_short[:160] + "…"
            st.markdown(f'<div class="mil-card-sub">📝 <b>分析判断：</b>{html.escape(analysis_short)}</div>', unsafe_allow_html=True)
            c1, c2, c3 = st.columns([1.2, 1, 1])
            with c1:
                if url:
                    st.link_button("🔗 原文", url, width="stretch")
            with c2:
                ak = f"assess_{k}"
                if st.button("🧠 补充研判", key=f"btn_mil_a_{k}", width="stretch") and consume_llm():
                    with st.spinner("正在生成全面装备调度研判..."):
                        raw_title = str(raw_it.get("title") or d["title"])
                        txt, _ = core.fetch_article_content_with_cache(url, raw_title)
                        st.session_state[ak] = run_smart_assessment(raw_it, txt or d["analysis"], force_mil=True)
            with c3:
                with st.expander("查看完整判断", expanded=False):
                    st.markdown(d["analysis"])
                    st.caption(f"时间：{d['time'] or '未知'} | 来源：{d['source'] or '未知'} | 原标题：{d['title']}")
            if f"assess_{k}" in st.session_state:
                with st.container(border=True):
                    st.markdown(st.session_state[f"assess_{k}"])
                    render_conf(st.session_state[f"assess_{k}"])


def render_mil_deep_report(mil_items):
    clean_items = [it for it in mil_items if is_mil_item(it)]
    if not clean_items:
        return
    with st.container(border=True):
        st.markdown("### 🧭 全球装备当前位置与调度深度内参")
        c1, c2 = st.columns(2)
        with c1:
            if st.button("🧠 生成/更新装备调度深度内参", type="primary", width="stretch", key="btn_gen_mil_report") and consume_llm():
                with st.spinner("正在生成全球装备当前位置与调度深度内参..."):
                    st.session_state["mil_deep_report"] = core.generate_deep_daily_report(clean_items, "全球装备当前位置、下一步去向、针对目标与准确分析判断")
        with c2:
            if not READONLY and st.session_state.get("mil_deep_report") and st.button("📥 保存历史库", width="stretch", key="btn_save_mil_report"):
                core.save_deep_report_to_history(st.session_state["mil_deep_report"], "装备当前位置与调度研判")
                st.success("已保存")
                st.rerun()
        rep = st.session_state.get("mil_deep_report")
        if rep:
            st.download_button("📥 内参 Markdown", core.make_brief_markdown("全球装备当前位置与调度深度内参", clean_items, rep), "mil_deep_report.md", width="stretch", key="dl_md_mil_report")
            st.download_button("📄 内参 Word", core.make_docx_bytes("全球装备当前位置与调度深度内参", clean_items, rep), "mil_deep_report.docx", width="stretch", key="dl_docx_mil_report")
            render_formal(clean_items[:30], "全球装备当前位置与调度深度内参", rep, key_prefix="mil_report_formal")
            st.markdown(rep)
            render_conf(rep)


st.markdown('<div class="hero-title">🌍 全球政军情报指挥中心</div><div class="hero-sub">情报大屏 · 全球对外政治信号与AI研判 · 日本动态 · 重点追踪（专业股票投研）· 装备当前位置与调度 · 检索与AI · 管理审计</div>', unsafe_allow_html=True)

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
        sig_cnt = sum(1 for x in filtered if is_foreign_political_signal(x))
        src_cnt = len({str(x.get("source", "")) for x in filtered if x.get("source")})
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("筛选情报数", len(filtered))
        c2.metric("总库情报数", len(all_data))
        c3.metric("涉及信源", src_cnt)
        c4.metric("对外政治信号", sig_cnt)
        c5.metric("装备调动情报", mil_cnt)
        dates = [core.item_time(it).date() for it in filtered if core.item_time(it)]
        if dates:
            tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
            st.plotly_chart(px.area(tdf, x="date", y="数量", title="情报趋势变化"), width="stretch")
    else:
        st.info("暂无符合筛选条件的数据。")

# ---------------- 2. 📈 全球情报分析 ----------------
elif module == "📈 全球情报分析":
    st.subheader("📈 全球情报分析（全球对外政治信号与AI研判）")
    filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)
    signal_items = [it for it in filtered if is_foreign_political_signal(it)]
    if not signal_items:
        st.info("当前筛选条件下暂无全球对外政治信号。")
    else:
        render_signal_overview(signal_items)
        with st.container(border=True):
            st.markdown("### 🧭 全球对外政治信号 AI 综合内参")
            scope = st.radio(
                "分析视角",
                ["🌍 全球对外政治信号总览", "🏛️ 大国战略与外交信号", "🌏 区域热点与阵营动向"],
                horizontal=True, key="global_analysis_scope"
            )
            region_focus = "全部区域热点"
            power_focus = "全部主要大国"
            if "区域" in scope:
                region_focus = st.selectbox("热点区域细分", ["全部区域热点", "俄乌与欧洲", "中东与红海", "印太与台海南海", "美洲与非洲拉美"], key="signal_region_focus")
            elif "大国" in scope:
                power_focus = st.selectbox("大国范围细分", ["全部主要大国", "美中俄欧核心大国", "日英法德印及其他大国"], key="signal_power_focus")
            scope_key = {"🌍 全球对外政治信号总览": "overview", "🏛️ 大国战略与外交信号": "powers", "🌏 区域热点与阵营动向": "regions"}[scope]
            sub_focus_str = power_focus if scope_key == "powers" else (region_focus if scope_key == "regions" else "全量")
            sub_key = core.stable_key(sub_focus_str)
            report_key = f"global_signal_report_{scope_key}_{sub_key}"
            scoped_signals = filter_signals_by_scope(signal_items, scope, region_focus, power_focus)
            if not scoped_signals:
                st.warning("当前视角/细分下暂无匹配信号。")
            else:
                st.caption(f"当前视角纳入 {len(scoped_signals)} 条信号（总库政治信号 {len(signal_items)} 条）")
                render_scope_digest(scope, scoped_signals)
                c1, c2 = st.columns(2)
                with c1:
                    if st.button(f"🧠 生成/更新「{scope} - {sub_focus_str}」AI分析判断", type="primary", width="stretch", key=f"btn_gen_global_report_{scope_key}_{sub_key}") and consume_llm():
                        with st.spinner("正在按当前视角整合信号并生成AI分析判断..."):
                            if scope_key == "overview":
                                scope_desc = "全球对外政治信号总览：全面整合全球各国对外政治、外交、战略与安全信号"
                                ai_src = [enrich_signal_item_for_ai(it, "[视角:总览]") for it in scoped_signals[:60]]
                            elif scope_key == "powers":
                                scope_desc = f"大国战略与外交信号专题（{power_focus}）：仅分析主要大国作为第一主体的战略、外交、制裁、峰会、军援威慑等信号"
                                ai_src = [enrich_signal_item_for_ai(it, f"[视角:大国:{power_focus}]") for it in scoped_signals[:60]]
                            else:
                                scope_desc = f"区域热点与阵营动向专题（{region_focus}）：聚焦热点冲突、区域安全、中小国家站队与阵营多边组织动向"
                                ai_src = [enrich_signal_item_for_ai(it, f"[视角:区域:{region_focus}]") for it in scoped_signals[:60]]
                            st.session_state[report_key] = core.generate_deep_daily_report(ai_src, scope_desc)
                with c2:
                    if not READONLY and st.session_state.get(report_key) and st.button("📥 保存历史库", width="stretch", key=f"btn_save_global_report_{scope_key}_{sub_key}"):
                        core.save_deep_report_to_history(st.session_state[report_key], f"{scope}-{sub_focus_str}")
                        st.success("已保存")
                        st.rerun()
                rep = st.session_state.get(report_key)
                if rep:
                    st.download_button("📥 Markdown", core.make_brief_markdown(f"全球政治信号分析-{scope}", scoped_signals, rep), f"global_political_signals_{scope_key}.md", width="stretch", key=f"dl_md_global_report_{scope_key}_{sub_key}")
                    st.download_button("📄 Word", core.make_docx_bytes(f"全球政治信号分析-{scope}", scoped_signals, rep), f"global_political_signals_{scope_key}.docx", width="stretch", key=f"dl_docx_global_report_{scope_key}_{sub_key}")
                    render_formal(scoped_signals[:30], f"全球政治信号分析-{scope}", rep, key_prefix=f"global_report_formal_{scope_key}_{sub_key}")
                    st.markdown(rep)
                    render_conf(rep)
                else:
                    st.caption("当前视角尚未生成专属内参，点击上方按钮生成。")
                if scope_key == "regions":
                    grouped = {}
                    for it in scoped_signals:
                        for rg in (classify_hot_regions(it) or ["跨区域/阵营"]):
                            grouped.setdefault(rg, []).append(it)
                    with st.container(border=True):
                        st.markdown("### 📋 区域热点与阵营动向信号明细")
                        default_open = region_focus if region_focus != "全部区域热点" else (sorted(grouped.keys(), key=lambda x: -len(grouped[x]))[0] if grouped else None)
                        for rg, rg_items in sorted(grouped.items(), key=lambda x: -len(x[1])):
                            with st.expander(f"📍 {rg}（{len(rg_items)} 条）", expanded=(rg == default_open)):
                                render_signal_paged(rg_items, f"region_{core.stable_key(rg)}", export_title=f"区域热点信号-{rg}")
                else:
                    with st.container(border=True):
                        st.markdown(f"### 📋 {scope} 明细")
                        render_signal_paged(scoped_signals, f"scope_{scope_key}_{sub_key}", export_title=f"全球政治信号-{scope}")
        with st.container(border=True):
            st.markdown("### 📋 全部全球对外政治信号（总清单）")
            render_signal_paged(signal_items, "global_signals", export_title="全球对外政治信号清单")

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

# ---------------- 4. 🎯 重点追踪（含专业股票走势与投研） ----------------
elif module == "🎯 重点追踪":
    st.subheader("🎯 重点人物与议题追踪")
    st.caption("军事装备调动已独立到「🛳️ 装备与调动」；新增专业股票K线/指标与机构级AI投研。")
    targets = [
        ("🇺🇸 美国总统/白宫", '"US President" OR "Donald Trump" OR "White House"', False),
        ("🇷🇺 普京/俄罗斯", '"Vladimir Putin" OR Kremlin', False),
        ("🇺🇸 黄仁勋/Nvidia", '"Jensen Huang" OR "Nvidia CEO"', False),
        ("🚀 马斯克/SpaceX", '"Elon Musk" OR Tesla OR SpaceX', False),
        ("🇪🇺 欧盟动态", '(EU OR "European Union") AND (policy OR summit OR regulation)', False),
        ("💻 AI算力/半导体", '"AI computing" OR "AI chips" OR semiconductor OR "artificial intelligence"', False),
        ("🌐 全球股票与市场动态", 'global stocks OR "S&P 500" OR Nasdaq OR "Federal Reserve" OR "interest rate" OR tariffs OR earnings OR "China stocks" OR Nikkei OR "European stocks"', False),
        ("🇨🇳 国内政策与宏观", '中国 政策 OR 国务院 OR 经济 OR 宏观', True),
        ("🇨🇳 国防与军事", '中国 国防部 OR 解放军 OR 军事演练 OR 台海', True),
        ("🇨🇳 科技与产业", '中国 科技 OR 芯片 OR 半导体 OR 人工智能 OR 算力 OR 产业', True),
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
            if title == "🌐 全球股票与市场动态":
                stock_items = st.session_state.get(tk) or [
                    it for it in all_data
                    if re.search(r"股票|股市|美股|A股|港股|欧股|日股|标普|纳斯达克|道指|美联储|降息|加息|财报|关税|market|stocks|S&P|Nasdaq|Fed", str(it.get("title", "")) + " " + str(it.get("title_zh", "")), re.I)
                ][:20]
                technical_summary, metrics_df = render_stock_chart_panel()
                st.markdown(
                    '<div class="stock-box">📈 <b>机构级 AI 投研：</b>将结合上方真实技术指标（均线、RSI、MACD、波动率、回撤、趋势信号）与最新宏观/股市资讯，生成行业配置矩阵、情景概率、组合仓位与风险预算建议（仅供研究参考，不构成买卖承诺）。</div>',
                    unsafe_allow_html=True
                )
                sc1, sc2 = st.columns(2)
                with sc1:
                    if st.button("🧠 生成/更新专业全球股票投研报告", type="primary", width="stretch", key="btn_gen_global_stock_advice") and consume_llm():
                        with st.spinner("正在生成机构级全球股票投研报告..."):
                            st.session_state["global_stock_advice"] = run_global_stock_analysis(stock_items, technical_summary)
                with sc2:
                    if st.session_state.get("global_stock_advice") and not READONLY and st.button("📥 保存历史库", width="stretch", key="btn_save_global_stock_advice"):
                        core.save_deep_report_to_history(st.session_state["global_stock_advice"], "全球股票专业投研报告")
                        st.success("已保存")
                        st.rerun()
                advice = st.session_state.get("global_stock_advice")
                if advice:
                    st.download_button("📥 投研报告 Markdown", core.make_brief_markdown("全球股票专业投研报告", stock_items, advice), "global_stock_pro_research.md", width="stretch", key="dl_md_stock_advice")
                    st.download_button("📄 投研报告 Word", core.make_docx_bytes("全球股票专业投研报告", stock_items, advice), "global_stock_pro_research.docx", width="stretch", key="dl_docx_stock_advice")
                    st.markdown(advice)
                    render_conf(advice)
                if stock_items:
                    render_paged(stock_items, tk, export_title=title)
                else:
                    st.info("点击右上角『🔄 抓取』获取最新全球股票资讯，或直接基于上方技术指标生成投研报告。")
            elif tk in st.session_state:
                render_paged(st.session_state[tk], tk, export_title=title)

# ---------------- 5. 🛳️ 装备与调动 ----------------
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
        st.success(f"实时抓取到 {len(live_items)} 条装备与调动情报
