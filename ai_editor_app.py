import os, re, math, time, html
from datetime import datetime
import pandas as pd
import streamlit as st

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide")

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
import requests
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit.components.v1 as components
from jobs import intel_core as core

core.init_runtime()

for k, v in {
    "llm_calls": 0, "entity_query": "航母",
    "live_query": "航母 OR 导弹 OR 战机 OR 军事部署", "sem_query": "",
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

# ================= 装备口径与型号/坐标解析 =================
MIL_EQUIP_TYPES = {
    "航母","舰艇","驱逐舰","护卫舰","巡洋舰","潜艇","核潜艇","战机","战斗机","轰炸机","军机",
    "导弹","弹道导弹","巡航导弹","高超音速导弹","防空系统","雷达","部队/调动","兵力调动","舰队","航母战斗群","两栖攻击舰","舰载机"
}
MIL_KW_RE = re.compile(
    r"航母|舰艇|军舰|驱逐舰|护卫舰|巡洋舰|潜艇|核潜艇|战机|战斗机|轰炸机|军机|导弹|弹道导弹|巡航导弹|高超音速|"
    r"防空系统|反导|军演|军事部署|军事调动|兵力调动|航母战斗群|打击群|军港|军用机场|战备警巡|联合演训|实弹射击|"
    r"海空联训|航母编队|舰载机|两栖攻击舰|补给舰|侦察机|预警机|台海.*(?:舰|机|军演|警巡)|南海.*(?:舰|军演|警巡)|"
    r"carrier|warship|destroyer|frigate|submarine|missile|fighter jet|bomber|troop deployment|military drill|naval fleet|amphibious",
    re.I
)
NON_MIL_RE = re.compile(r"统计局|党组书记|局长|任免|任命|人事调整|职务交接|地方经济|市长|省长|县委书记|市委书记|发改委|财政局|教育厅|卫健委|法院|检察院|政协|人大|选举|就职|辞职|免职|厅局级|地方厅局", re.I)
BIZ_NOISE_RE = re.compile(r"特斯拉|Tesla|合并传闻|否认.*合并|合并.*传闻|财报|营收|净利润|股价|A股|基金净值|楼市|房价|娱乐|体育|明星|综艺|电影票房", re.I)
BAD_EQUIP_TYPES = {"","其他","无","未知","综合","其他装备","N/A","null","None"}

def detect_equip_type(it):
    eq = str(it.get("mil_equip_type") or "").strip()
    if eq and eq not in BAD_EQUIP_TYPES:
        return eq
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    for k in ["航母","核潜艇","潜艇","驱逐舰","护卫舰","舰艇","战机","轰炸机","导弹","军演","调动"]:
        if k in txt:
            return k
    return "装备调动"

def is_mil_item(it):
    if not isinstance(it, dict):
        return False
    title_txt = f"{it.get('title','')} {it.get('title_zh','')}"
    all_txt = f"{title_txt} {it.get('summary','')}"
    if NON_MIL_RE.search(title_txt) and not MIL_KW_RE.search(title_txt):
        return False
    if BIZ_NOISE_RE.search(title_txt) and not re.search(r"国防部|五角大楼|军费|军用卫星|星盾|Starshield|导弹|航母|军演|军售|军工", title_txt, re.I):
        return False
    eq_type = str(it.get("mil_equip_type") or "").strip()
    has_valid = eq_type not in BAD_EQUIP_TYPES and (eq_type in MIL_EQUIP_TYPES or any(k in eq_type for k in ["航母","舰","潜艇","战机","导弹","军机","防空","雷达","部队"]))
    has_kw = bool(MIL_KW_RE.search(all_txt))
    if it.get("topic_tag") == "军事装备与调动" and (has_valid or has_kw):
        return True
    if has_valid and has_kw:
        return True
    return bool(MIL_KW_RE.search(title_txt))

MODEL_ITEMS = [
    ("福特号|Gerald\\s*R?\\.?\\s*Ford|CVN[-\\s]?78","福特号航母 (CVN-78)"),
    ("尼米兹号|Nimitz|CVN[-\\s]?68","尼米兹号航母 (CVN-68)"),
    ("里根号|Ronald\\s*Reagan|CVN[-\\s]?76","里根号航母 (CVN-76)"),
    ("罗斯福号|CVN[-\\s]?71","罗斯福号航母 (CVN-71)"),
    ("林肯号|CVN[-\\s]?72","林肯号航母 (CVN-72)"),
    ("华盛顿号|CVN[-\\s]?73","华盛顿号航母 (CVN-73)"),
    ("卡尔[·.]?文森号|CVN[-\\s]?70","卡尔·文森号航母 (CVN-70)"),
    ("杜鲁门号|CVN[-\\s]?75","杜鲁门号航母 (CVN-75)"),
    ("艾森豪威尔号|CVN[-\\s]?69","艾森豪威尔号航母 (CVN-69)"),
    ("布什号|CVN[-\\s]?77","布什号航母 (CVN-77)"),
    ("斯坦尼斯号|CVN[-\\s]?74","斯坦尼斯号航母 (CVN-74)"),
    ("山东舰|山东号","山东舰航母"),("辽宁舰|辽宁号","辽宁舰航母"),("福建舰|福建号","福建舰航母"),
    ("出云号|出云","出云号准航母/护卫舰"),("加贺号|加贺","加贺号准航母/护卫舰"),
    ("伊丽莎白女王","伊丽莎白女王号航母"),("威尔士亲王","威尔士亲王号航母"),
    ("戴高乐","戴高乐号航母"),("库兹涅佐夫","库兹涅佐夫号航母"),
    ("阿利[·.]?伯克|伯克级|DDG[-\\s]?\\d+","阿利·伯克级驱逐舰"),
    ("朱姆沃尔特|DDG[-\\s]?1000","朱姆沃尔特级驱逐舰"),
    ("055型|南昌舰|拉萨舰|鞍山舰|无锡舰|大连舰|延安舰","055型万吨驱逐舰"),
    ("052D|052C|昆明舰|长沙舰|合肥舰|银川舰","052D/C型驱逐舰"),
    ("054A|054B","054型导弹护卫舰"),("摩耶级|摩耶号|羽黑号","摩耶级宙斯盾驱逐舰"),
    ("爱宕级|爱宕号|足柄号","爱宕级宙斯盾驱逐舰"),("金刚级|金刚号|雾岛号|妙高号|鸟海号","金刚级宙斯盾驱逐舰"),
    ("最上型|最上号|熊野号|能代号","最上型护卫舰"),("世宗大王","世宗大王级驱逐舰"),
    ("弗吉尼亚级|Virginia","弗吉尼亚级核潜艇"),("俄亥俄级|Ohio","俄亥俄级核潜艇"),
    ("海狼级|Seawolf","海狼级核潜艇"),("洛杉矶级","洛杉矶级核潜艇"),
    ("北风之神","北风之神级战略核潜艇"),("亚森级","亚森级攻击核潜艇"),
    ("基洛级","基洛级常规潜艇"),("苍龙级","苍龙级潜艇"),("大鲸级","大鲸级潜艇"),
    ("094型?|晋级","094型战略核潜艇"),("093型?|商级","093型攻击核潜艇"),
    ("F-35B?C?|F35","F-35隐身战机"),("F-22|F22","F-22隐身战机"),
    ("F-15|F15","F-15战机"),("F-16|F16","F-16战机"),
    ("B-52|B52","B-52战略轰炸机"),("B-1B|B1B","B-1B战略轰炸机"),("B-2|B2(?!\\d)","B-2隐身轰炸机"),
    ("F/A-18|超级大黄蜂","F/A-18舰载战机"),("EA-18G|咆哮者","EA-18G电子战机"),
    ("P-8A|海神","P-8A反潜巡逻机"),("RC-135","RC-135侦察机"),("E-3|预警机","E-3预警机"),
    ("歼-?20|J-?20","歼-20隐身战机"),("歼-?16|J-?16","歼-16战机"),("歼-?35|J-?35","歼-35舰载隐身战机"),
    ("轰-?6K|轰-?6N|H-?6","轰-6K/N轰炸机"),("运-?20|Y-?20","运-20运输机"),
    ("苏-?57|Su-?57","苏-57战机"),("苏-?35|Su-?35","苏-35战机"),("苏-?34|Su-?34","苏-34战斗轰炸机"),
    ("图-?95|Tu-?95","图-95战略轰炸机"),("图-?160|Tu-?160","图-160战略轰炸机"),
    ("战斧|Tomahawk","战斧巡航导弹"),("标准-?6|SM-?6","标准-6防空/反舰导弹"),
    ("爱国者|PAC-?3","爱国者PAC-3防空系统"),("萨德|THAAD","萨德反导系统"),
    ("堤丰|Typhon","堤丰中程导弹系统"),("海马斯|HIMARS","海马斯火箭炮/导弹系统"),
    ("ATACMS","ATACMS陆军战术导弹"),("东风-?21D?|DF-?21","东风-21D反舰弹道导弹"),
    ("东风-?26|DF-?26","东风-26中远程弹道导弹"),("东风-?17|DF-?17","东风-17高超音速导弹"),
    ("东风-?41|DF-?41","东风-41洲际导弹"),("鹰击-?21|YJ-?21","鹰击-21高超音速反舰导弹"),
    ("伊斯坎德尔","伊斯坎德尔导弹"),("匕首|Kinzhal","匕首高超音速导弹"),("锆石|Zircon","锆石高超音速导弹"),
    ("口径|Kalibr","口径巡航导弹"),("亚尔斯","亚尔斯洲际导弹"),("萨尔马特","萨尔马特洲际导弹"),("民兵-?3","民兵-3洲际导弹"),
]
MODEL_PATTERNS = [(re.compile(p, re.I), label) for p, label in MODEL_ITEMS]

LOCATION_COORDS = {
    "南海":(14.5,114.0),"南中国海":(14.5,114.0),"东海":(28.5,125.0),"台海":(24.5,119.5),"台湾海峡":(24.5,119.5),
    "西太平洋":(18.0,135.0),"菲律宾海":(20.0,130.0),"日本海":(40.0,135.0),"巴士海峡":(21.5,121.0),"宫古海峡":(24.8,125.5),
    "对马海峡":(34.5,129.5),"黄海":(35.5,123.5),"渤海":(38.5,119.5),"鄂霍次克海":(53.0,150.0),"珊瑚海":(-18.0,155.0),
    "所罗门群岛":(-9.5,160.0),"马六甲海峡":(2.5,101.0),"波斯湾":(26.5,52.0),"霍尔木兹海峡":(26.6,56.5),"红海":(20.0,38.5),
    "曼德海峡":(12.6,43.4),"亚丁湾":(12.0,47.0),"阿拉伯海":(15.0,65.0),"孟加拉湾":(15.0,88.0),"地中海":(35.0,18.0),
    "黑海":(43.0,34.0),"刻赤海峡":(45.3,36.5),"波罗的海":(57.0,19.0),"巴伦支海":(73.0,38.0),"白令海":(58.0,-175.0),
    "北极":(80.0,0.0),"英吉利海峡":(50.5,0.5),"直布罗陀海峡":(35.9,-5.6),"关岛":(13.45,144.79),"安德森空军基地":(13.58,144.93),
    "横须贺":(35.29,139.67),"佐世保":(33.16,129.72),"冲绳":(26.33,127.80),"嘉手纳":(26.35,127.77),"岩国":(34.14,132.24),
    "吴港":(34.23,132.56),"舞鹤":(35.48,135.38),"横滨":(35.45,139.65),"珍珠港":(21.35,-157.95),"夏威夷":(21.3,-157.8),
    "圣迭戈":(32.68,-117.18),"诺福克":(36.95,-76.30),"纽波特纽斯":(37.00,-76.45),"布雷默顿":(47.56,-122.63),"阿拉斯加":(64.2,-149.5),
    "釜山":(35.10,129.04),"苏比克湾":(14.79,120.28),"新加坡":(1.26,103.84),"樟宜":(1.35,104.0),"迪戈加西亚":(-7.32,72.42),
    "塔尔图斯":(34.9,35.9),"海参崴":(43.1,131.9),"符拉迪沃斯托克":(43.1,131.9),"摩尔曼斯克":(68.97,33.08),"塞瓦斯托波尔":(44.6,33.5),
    "金兰湾":(11.9,109.2),"岘港":(16.05,108.2),"天宁岛":(15.0,145.6),"塞班":(15.2,145.75),
    "日本":(36.0,138.0),"俄罗斯":(60.0,90.0),"美国":(38.0,-97.0),"中国":(35.0,105.0),"菲律宾":(13.0,122.0),
    "澳大利亚":(-25.0,134.0),"印度":(22.0,79.0),"韩国":(37.5,127.5),"朝鲜":(39.5,127.0),"英国":(54.0,-2.0),
    "法国":(46.0,2.0),"德国":(51.0,10.0),"伊朗":(32.0,53.0),"以色列":(31.5,35.0),"乌克兰":(49.0,32.0),"台湾":(23.7,121.0),
}
SORTED_LOCATION_KEYS = sorted(LOCATION_COORDS.keys(), key=len, reverse=True)

def refine_equip_type(it, txt):
    if re.search(r"航母|carrier|福特号|尼米兹|里根号|山东舰|辽宁舰|福建舰|出云|加贺|伊丽莎白女王", txt, re.I): return "航母"
    if re.search(r"潜艇|核潜艇|submarine|弗吉尼亚|俄亥俄|北风之神|基洛|苍龙|094|093", txt, re.I): return "潜艇"
    if re.search(r"驱逐舰|destroyer|阿利[·.]?伯克|伯克级|055型|052D|052C|摩耶|爱宕|金刚|世宗大王", txt, re.I): return "驱逐舰"
    if re.search(r"护卫舰|frigate|054A|054B|最上型|巡洋舰", txt, re.I): return "舰艇"
    if re.search(r"战机|战斗机|轰炸机|军机|侦察机|预警机|fighter|bomber|F-35|F-22|歼-20|轰-6|B-52|B-1B|B-2|苏-57|图-95|图-160", txt, re.I): return "战机"
    if re.search(r"导弹|防空|反导|missile|萨德|爱国者|战斧|东风|伊斯坎德尔|堤丰|海马斯|ATACMS|锆石|匕首", txt, re.I): return "导弹"
    if re.search(r"军演|部署|调动|兵力|troop|drill|deployment", txt, re.I): return "部队调动"
    return detect_equip_type(it)

def resolve_location(raw_loc, txt):
    raw = str(raw_loc or "").strip()
    for key in SORTED_LOCATION_KEYS:
        if key in txt or (raw and key in raw):
            lat, lon = LOCATION_COORDS[key]
            display = raw if (raw and len(raw) > len(key) and key in raw) else key
            return display, lat, lon
    if raw in LOCATION_COORDS:
        lat, lon = LOCATION_COORDS[raw]
        return raw, lat, lon
    return (raw, None, None) if raw else ("全球（位置待研判）", None, None)

def extract_equip_model(it, equip_type):
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    for pat, label in MODEL_PATTERNS:
        if pat.search(txt):
            return label
    m = re.search(r"([\u4e00-\u9fa5A-Za-z0-9·\-]{2,14}(?:号|级|型)(?:航母|驱逐舰|护卫舰|潜艇|战机|导弹)?)", str(it.get("title_zh") or it.get("title") or ""))
    if m:
        return m.group(1).strip()
    core_title = re.sub(r"[-_—|｜].*$", "", str(it.get("title_zh") or it.get("title") or "").strip())
    return (core_title[:20] + "…" if len(core_title) > 20 else core_title) or f"{equip_type}（型号待研判）"

def extract_mil_details(it):
    title_zh = str(it.get("title_zh") or it.get("title") or "").strip()
    txt = f"{it.get('title','')} {title_zh} {it.get('summary','')} {it.get('mil_location','')} {it.get('mil_equip_type','')}"
    equip_type = refine_equip_type(it, txt)
    model = extract_equip_model(it, equip_type)
    location, lat, lon = resolve_location(it.get("mil_location"), txt)
    return {
        "equip_type": equip_type, "model": model, "location": location, "lat": lat, "lon": lon,
        "next_move": str(it.get("mil_next_move") or "").strip() or "待智能研判（点击『🧠 补充研判』生成具体去向）",
        "target": str(it.get("mil_target") or "").strip() or "待研判",
        "analysis": str(it.get("summary") or "").strip() or title_zh,
        "title": title_zh or model, "time": str(it.get("published_at") or it.get("seendate") or "")[:16],
        "source": str(it.get("source") or ""), "raw": it,
    }

# ================= 全球对外政治信号识别 =================
CN_DOMESTIC_RE = re.compile(r"统计局|党组书记|局长|市长|省长|县委书记|市委书记|任免|任命|职务交接|人事调整|地方经济|地方财政|地方债|城投|GDP|CPI|PPI|社融|M2|季度经济数据|宏观经济数据|居民消费价格|工业增加值|固定资产投资|社会消费品零售|楼市|房地产|房价|国务院常务会议|经济工作会议|稳增长|扩内需|促消费|地方厅局|财政局|发改委", re.I)
CN_EXT_RE = re.compile(r"外交部|外长|大使|商务部|关税|出口管制|实体清单|制裁|反制|中美|中欧|中俄|中日|中英|中法|中德|南海|台海|台湾|涉台|涉港|涉疆|涉藏|一带一路|上合|金砖|G20|APEC|联合国|WTO|世贸|外交|峰会|元首|国际", re.I)
NOISE_RE = re.compile(r"体育|娱乐|明星|八卦|彩票|天气|交通事故|A股|股市收盘|个股|基金净值|财报|营收|净利润|楼盘|房价|综艺|电影票房|游戏版号", re.I)
STRONG_SIG_RE = re.compile(r"外交|外长|外交部|发言人|声明|公报|联合声明|峰会|会晤|会谈|访问|制裁|反制|关税|贸易战|出口管制|实体清单|禁运|北约|欧盟|联合国|白宫|克里姆林宫|总统|总理|首相|防长|国防部|国安|战略对话|条约|协议|大选|议会|法案|涉台|台海|台湾|南海|东海|俄乌|乌克兰|中东|巴以|以色列|伊朗|朝鲜|印太|亚太|欧洲|美国|俄罗斯|英国|法国|德国|印度|沙特|土耳其|核|威胁|警告|谴责|抗议|谈判|停火|军援|援助|选举|政党|双边|多边|G7|G20|金砖|上合|APEC|东盟|非盟|阿盟|foreign ministry|spokesperson|statement|summit|sanctions|tariff|export control|NATO|EU|UN|White House|Kremlin|State Department|Pentagon|bilateral|treaty|agreement|election|parliament|bill|Taiwan|South China Sea|Ukraine|Middle East|Iran|North Korea|nuclear", re.I)
FOREIGN_SIG_RE = re.compile(r"外交|外长|外交部|发言人|声明|公报|联合声明|峰会|会晤|会谈|访问|制裁|反制|关税|贸易|出口管制|实体清单|禁运|北约|欧盟|联合国|白宫|国务院|克里姆林宫|总统|总理|首相|防长|国防部|国安|战略|条约|协议|大选|议会|法案|涉台|台海|台湾|南海|东海|俄乌|乌克兰|俄罗斯|中东|巴以|以色列|伊朗|朝鲜|韩国|日本|印度|印太|亚太|欧洲|美国|英国|法国|德国|沙特|土耳其|核|威胁|警告|谴责|抗议|谈判|停火|军援|援助|选举|政党|国际|全球|双边|多边|G7|G20|金砖|上合|APEC|东盟|非盟|阿盟|foreign ministry|spokesperson|statement|summit|sanctions|tariff|export control|NATO|EU|UN|White House|Kremlin|State Department|Pentagon|bilateral|treaty|agreement|election|parliament|bill|Taiwan|South China Sea|Ukraine|Middle East|Iran|North Korea|nuclear|diplomatic|geopolitical", re.I)

ACTOR_ITEMS = [
    (r"美国|美方|白宫|五角大楼|美国总统|特朗普|拜登|US |United States|White House|Trump|Biden|Pentagon|State Department","美国"),
    (r"俄罗斯|俄方|莫斯科|普京|克里姆林宫|Russia|Russian|Kremlin|Putin","俄罗斯"),
    (r"中国|中方|北京|中国外交部|中国商务部|中国国防部|China|Chinese|Beijing","中国"),
    (r"欧盟|欧洲理事会|欧委会|布鲁塞尔|EU|European Union","欧盟"),(r"北约|NATO","北约"),
    (r"日本|日方|东京|日本首相|外务省|防卫省|Japan|Japanese|Tokyo","日本"),
    (r"英国|英方|伦敦|UK|Britain|British","英国"),(r"法国|法方|巴黎|马克龙|France|French","法国"),
    (r"德国|德方|柏林|Germany|German","德国"),(r"印度|印方|新德里|莫迪|India|Indian","印度"),
    (r"伊朗|德黑兰|Iran|Iranian","伊朗"),(r"以色列|以方|特拉维夫|耶路撒冷|Israel|Israeli","以色列"),
    (r"乌克兰|乌方|基辅|泽连斯基|Ukraine|Ukrainian|Zelensky","乌克兰"),
    (r"朝鲜|朝方|平壤|North Korea|DPRK|Pyongyang","朝鲜"),(r"韩国|韩方|首尔|South Korea|Seoul","韩国"),
    (r"台湾|台当局|台北|Taiwan","台湾地区"),(r"沙特|利雅得|Saudi","沙特"),
    (r"土耳其|安卡拉|埃尔多安|Turkey|Türkiye|Erdogan","土耳其"),
    (r"联合国|安理会|United Nations|\bUN\b","联合国"),(r"东盟|ASEAN","东盟"),
    (r"澳大利亚|澳洲|堪培拉|Australia","澳大利亚"),(r"加拿大|渥太华|Canada","加拿大"),
    (r"巴西|Brazil","巴西"),(r"巴基斯坦|Islamabad|Pakistan","巴基斯坦"),
]
ACTOR_PATTERNS = [(re.compile(p, re.I), l) for p, l in ACTOR_ITEMS]

SIG_TYPE_ITEMS = [
    (r"制裁|出口管制|实体清单|禁运|反制|关税|加征|贸易战|投资限制|芯片管制|断供|脱钩","制裁/经贸施压"),
    (r"峰会|会晤|会谈|访问|联合声明|公报|协议|条约|对话|磋商|合作|签署|停火","外交接触/协议"),
    (r"谴责|警告|抗议|威胁|强硬|红线|回应|批驳|不满|反对|施压|驱逐|断交","外交表态/警告"),
    (r"北约|欧盟|东盟|联合国|G7|G20|金砖|上合|联盟|军援|援助|联合演训|AUKUS|QUAD","联盟/多边动向"),
    (r"大选|选举|议会|法案|政府更迭|内阁|辞职|弹劾|宪法|法院","内政与政局信号"),
    (r"台海|台湾|南海|东海|涉台|涉港|涉疆|涉藏|印太|钓鱼岛|南千岛","地缘安全信号"),
    (r"俄乌|乌克兰|中东|巴以|加沙|以色列|伊朗|朝鲜|半岛|冲突|战争|空袭|停火","热点冲突信号"),
    (r"核|导弹|军演|国防部|防长|军事|威慑|备战|军援|武器","军事外交/威慑信号"),
    (r"贸易|关税|供应链|芯片|半导体|稀土|能源|石油|天然气|粮食|航道|航运","经贸/能源与供应链信号"),
    (r"气候|环境|移民|难民|人权|宗教|网络|太空|科技|人工智能","议题与全球治理信号"),
    (r"外交|外长|大使|领事|发言人|声明|国际组织|全球治理","外交表态/声明"),
]
SIG_TYPE_PATTERNS = [(re.compile(p, re.I), l) for p, l in SIG_TYPE_ITEMS]
TONE_HARD_RE = re.compile(r"制裁|关税|出口管制|实体清单|反制|警告|谴责|威胁|禁令|红线|军事|军演|导弹|核|断供|脱钩|冲突|战争|抗议|批驳|反对|施压|禁运|驱逐|断交", re.I)
TONE_SOFT_RE = re.compile(r"会晤|会谈|访问|合作|协议|签署|对话|磋商|联合声明|停火|缓和|开放|交流|援助|军援|斡旋", re.I)
MAJOR_POWERS = {"美国","中国","俄罗斯","欧盟","北约","英国","法国","德国","日本","印度"}
CORE_POWERS = {"美国","中国","俄罗斯","欧盟","北约"}
OTHER_POWERS = {"英国","法国","德国","日本","印度"}
MAJOR_ACTION_RE = re.compile(r"外交部|外长|大使|发言人|白宫|国务院|克里姆林宫|总统|总理|首相|防长|国防部|商务部|国安|战略对话|制裁|反制|关税|出口管制|实体清单|禁运|贸易战|投资限制|芯片管制|峰会|会晤|会谈|访问|联合声明|公报|协议|条约|双边|多边|G7|G20|金砖|上合|北约|欧盟|印太|国家安全战略|核威慑|军援|援助|大选|议会|法案|内阁|辞职|弹劾|警告|谴责|抗议|施压|驱逐|断交|军演|部署|威慑", re.I)

REGION_ITEMS = [
    ("俄乌与欧洲", r"俄乌|乌克兰|俄罗斯|北约|NATO|欧盟|EU|欧洲|波兰|波罗的海|黑海|芬兰|瑞典|白俄罗斯|德国|法国|英国|意大利|西班牙|荷兰|捷克|斯洛伐克|匈牙利|罗马尼亚|摩尔多瓦|格鲁吉亚|亚美尼亚|阿塞拜疆"),
    ("中东与红海", r"中东|巴以|以色列|加沙|伊朗|黎巴嫩|真主党|哈马斯|也门|胡塞|红海|叙利亚|沙特|阿联酋|卡塔尔|伊拉克|约旦|埃及|霍尔木兹|波斯湾|亚丁湾"),
    ("印太与台海南海", r"印太|台海|台湾|南海|东海|菲律宾|日本|韩国|朝鲜|东盟|ASEAN|越南|马来西亚|印尼|新加坡|泰国|缅甸|澳大利亚|新西兰|AUKUS|QUAD|钓鱼岛|南千岛|所罗门|太平洋岛国"),
    ("美洲与非洲拉美", r"委内瑞拉|古巴|墨西哥|巴西|阿根廷|智利|哥伦比亚|拉美|非洲|尼日尔|萨赫勒|苏丹|刚果|南非|埃塞俄比亚|索马里|利比亚|马里|布基纳法索"),
]
REGION_PATTERNS = [(name, re.compile(pat, re.I)) for name, pat in REGION_ITEMS]
BLOC_ORG_RE = re.compile(r"北约|NATO|欧盟|EU|欧洲理事会|东盟|ASEAN|阿盟|阿拉伯联盟|非盟|非洲联盟|联合国|安理会|\bUN\b|G7|G20|金砖|BRICS|上合|SCO|AUKUS|QUAD|五眼|集安组织|欧安组织", re.I)

def detect_ordered_actors(it):
    title = f"{it.get('title','')} {it.get('title_zh','')}"
    summary = str(it.get("summary") or "")
    ht, ha = [], []
    for idx, (pat, label) in enumerate(ACTOR_PATTERNS):
        mt = pat.search(title)
        if mt: ht.append((mt.start(), idx, label))
        ma = pat.search(summary)
        if ma: ha.append((ma.start(), idx, label))
    ht.sort(key=lambda x: (x[0], x[1]))
    ha.sort(key=lambda x: (x[0], x[1]))
    actors = []
    for _, _, lab in ht + ha:
        if lab not in actors: actors.append(lab)
    return actors

def is_cn_domestic(it):
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    if CN_EXT_RE.search(txt): return False
    return bool(CN_DOMESTIC_RE.search(txt))

def is_foreign_political_signal(it):
    if not isinstance(it, dict) or is_mil_item(it) or is_cn_domestic(it):
        return False
    title_txt = f"{it.get('title','')} {it.get('title_zh','')}"
    all_txt = f"{title_txt} {it.get('summary','')}"
    if NOISE_RE.search(all_txt) and not STRONG_SIG_RE.search(all_txt):
        return False
    if NON_MIL_RE.search(title_txt) and not STRONG_SIG_RE.search(title_txt):
        return False
    if FOREIGN_SIG_RE.search(all_txt):
        return True
    region = str(it.get("region_tag") or it.get("region") or "")
    topic = str(it.get("topic_tag") or it.get("category") or "")
    if region and region not in ["中国","国内","全国"]:
        if any(k in region + topic for k in ["国际","全球","美国","欧洲","俄罗斯","日本","中东","亚太","印太","非洲","拉美","地缘","政治","外交","安全"]):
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
    for pat, label in SIG_TYPE_PATTERNS:
        if pat.search(txt) and label not in sig_types:
            sig_types.append(label)
    if not sig_types:
        sig_types = ["国际政治信号"]
    targets = [a for a in actors[1:3]]
    if not targets:
        m = re.search(r"(?:对|向|针对|涉|关于|指责|警告)\s*([\u4e00-\u9fa5A-Za-z]{2,10})", txt)
        targets = [m.group(1)] if m else ["国际社会/相关方"]
    hard, soft = bool(TONE_HARD_RE.search(txt)), bool(TONE_SOFT_RE.search(txt))
    tone = "强硬/对抗" if (hard and not soft) else ("缓和/接触" if (soft and not hard) else ("强硬与接触并存" if (hard and soft) else "中性/观察"))
    src_info = core.get_source_level(title, str(it.get("source") or ""))
    importance = "高" if (src_info.get("level", 1) >= 3 or re.search(r"制裁|战争|冲突|核|台海|南海|大选|总统|峰会|北约|欧盟|联合国|外交部|谴责|警告|关税|出口管制|军援|停火", txt, re.I)) else "中"
    base = summary.strip() if summary.strip() else (title_zh or title).strip()
    if len(base) > 220: base = base[:220] + "…"
    ai_judgment = f"【AI信号分析判断】{'、'.join(actors)}通过该动作释放“{'、'.join(sig_types)}”信号，主要对象为{'、'.join(targets)}，基调偏{tone}。核心信息：{base} 判断：需观察是否伴随具体外交、经贸或安全动作，以及盟友/对手的跟进反应。"
    return {"actors": actors, "targets": targets, "sig_types": sig_types, "tone": tone, "importance": importance, "base": base, "ai_judgment": ai_judgment}

def enrich_signal_for_ai(it, extra=""):
    p = extract_signal_profile(it)
    c = dict(it)
    c["summary"] = f"[信号主体:{'、'.join(p['actors'])}][类型:{'、'.join(p['sig_types'])}][对象:{'、'.join(p['targets'])}][倾向:{p['tone']}][重要性:{p['importance']}]{extra} " + str(it.get("summary") or it.get("title_zh") or it.get("title") or "")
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
        if g not in found: found.append(g)
    return found

def signal_sort_key(it):
    p = extract_signal_profile(it)
    t = core.item_time(it)
    ts = t.timestamp() if t else 0
    score = (5 if p["importance"] == "高" else 0) + (3 if any(k in "、".join(p["sig_types"]) for k in ["制裁","外交接触","警告"]) else 0) + (2 if p["actors"] and p["actors"][0] in MAJOR_POWERS else 0)
    return (score, ts)

def is_major_power_led(it, power_focus="全部主要大国"):
    p = extract_signal_profile(it)
    primary = p["actors"][0] if p["actors"] else ""
    allowed = CORE_POWERS if power_focus == "美中俄欧核心大国" else (OTHER_POWERS if power_focus == "日英法德印及其他大国" else MAJOR_POWERS)
    if primary not in allowed: return False
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    if not MAJOR_ACTION_RE.search(txt): return False
    return any(k in "、".join(p["sig_types"]) for k in ["制裁","外交","联盟","地缘","军事","内政","热点","经贸","议题"])

def filter_signals_by_scope(items, scope, region_focus="全部区域热点", power_focus="全部主要大国"):
    if not items: return []
    if "总览" in scope: return sorted(items, key=signal_sort_key, reverse=True)
    if "大国" in scope: return sorted([it for it in items if is_major_power_led(it, power_focus)], key=signal_sort_key, reverse=True)
    res = []
    for it in items:
        regions, orgs = classify_hot_regions(it), extract_bloc_orgs(it)
        p = extract_signal_profile(it)
        primary = p["actors"][0] if p["actors"] else ""
        if not regions and not orgs: continue
        if not any(k in "、".join(p["sig_types"]) for k in ["热点冲突","地缘安全","联盟/多边","军事外交","制裁","外交","议题"]): continue
        if primary in MAJOR_POWERS and not orgs and not regions: continue
        if region_focus != "全部区域热点" and region_focus not in regions: continue
        res.append(it)
    def reg_sort(it):
        p = extract_signal_profile(it)
        t = core.item_time(it)
        ts = t.timestamp() if t else 0
        score = (5 if p["importance"] == "高" else 0) + (3 if any(k in "、".join(p["sig_types"]) for k in ["热点冲突","地缘安全","联盟/多边","军事外交"]) else 0) + (2 if extract_bloc_orgs(it) else 0) + (1 if p["actors"] and p["actors"][0] not in MAJOR_POWERS else 0)
        return (score, ts)
    return sorted(res, key=reg_sort, reverse=True)

# ================= 领域自适应智能研判 =================
TECH_BIZ_RE = re.compile(r"SpaceX|Tesla|特斯拉|马斯克|Elon\s*Musk|Nvidia|英伟达|黄仁勋|OpenAI|苹果|微软|谷歌|Meta|芯片|半导体|AI算力|人工智能|合并|并购|收购|融资|上市|IPO|财报|营收|净利润|市值|股价|反垄断|监管调查|星链|Starlink|星盾|Starshield", re.I)

def detect_analysis_domain(it, force_mil=False):
    if force_mil or is_mil_item(it): return "军事装备与调动"
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    if TECH_BIZ_RE.search(txt): return "科技商业与产业战略"
    if is_foreign_political_signal(it): return "全球政治与外交战略"
    return "综合政经与地缘战略"

def call_deepseek(prompt, max_tokens=2200):
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key: return None
    try:
        r = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}], "temperature": 0.3, "max_tokens": max_tokens},
            timeout=75,
        )
        if r.status_code == 200:
            data = r.json()
            choices = data.get("choices") or []
            if choices:
                msg = choices[0].get("message") or {}
                content = msg.get("content")
                if isinstance(content, str) and content.strip():
                    return content
    except Exception:
        return None
    return None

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
    return f"### 🧠 智能研判（{domain} · 本地兜底）\n\n1. **核心事实**：{zh}\n2. **特征**：{ctx}\n3. **摘要与影响**：{summary or '需结合后续官方通报核实。'}\n4. **情景推演**：A基准延续；B升级/监管加码；C缓和/澄清替代。\n5. **结论与元数据**：置信度：中；紧迫度：中；时间窗口：1-4周。"

# ================= 专业股票走势与投研 =================
STOCK_SYMBOLS = {
    "标普500 (^GSPC)": {"sym":"^GSPC","em":"100.SPX","base":5200},
    "纳斯达克 (^IXIC)": {"sym":"^IXIC","em":"100.NDX","base":16500},
    "道琼斯 (^DJI)": {"sym":"^DJI","em":"100.DJI","base":39000},
    "上证指数 (000001.SS)": {"sym":"000001.SS","em":"1.000001","base":3050},
    "恒生指数 (^HSI)": {"sym":"^HSI","em":"100.HSI","base":18500},
    "日经225 (^N225)": {"sym":"^N225","em":"100.N225","base":38500},
    "英伟达 (NVDA)": {"sym":"NVDA","em":"105.NVDA","base":130},
    "特斯拉 (TSLA)": {"sym":"TSLA","em":"105.TSLA","base":240},
    "苹果 (AAPL)": {"sym":"AAPL","em":"105.AAPL","base":210},
    "微软 (MSFT)": {"sym":"MSFT","em":"105.MSFT","base":420},
    "台积电 (TSM)": {"sym":"TSM","em":"106.TSM","base":180},
    "黄金期货 (GC=F)": {"sym":"GC=F","em":"101.GC00Y","base":2600},
}

@st.cache_data(ttl=600, show_spinner=False)
def fetch_stock_history(symbol_key, period="6mo"):
    info = STOCK_SYMBOLS.get(symbol_key)
    if not info: return pd.DataFrame(), "未知标的", False
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{info['sym']}?range={period}&interval=1d"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if r.status_code == 200:
            res = r.json().get("chart", {}).get("result", [])
            if res:
                ts = res[0].get("timestamp") or []
                q = res[0].get("indicators", {}).get("quote", [{}])[0]
                o_l, h_l, l_l, c_l, v_l = q.get("open") or [], q.get("high") or [], q.get("low") or [], q.get("close") or [], q.get("volume") or []
                rows = []
                for i, t in enumerate(ts):
                    if i < len(c_l) and c_l[i] is not None:
                        c = float(c_l[i])
                        rows.append({
                            "date": pd.to_datetime(t, unit="s").date(),
                            "open": float(o_l[i]) if i < len(o_l) and o_l[i] is not None else c,
                            "high": float(h_l[i]) if i < len(h_l) and h_l[i] is not None else c,
                            "low": float(l_l[i]) if i < len(l_l) and l_l[i] is not None else c,
                            "close": c,
                            "volume": float(v_l[i]) if i < len(v_l) and v_l[i] is not None else 0.0,
                        })
                if len(rows) >= 5:
                    return pd.DataFrame(rows).drop_duplicates("date").sort_values("date"), "Yahoo Finance 实时行情", True
    except Exception:
        pass
    try:
        lmt = {"1mo":30,"3mo":70,"6mo":140,"1y":260,"2y":520}.get(period, 140)
        url = f"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid={info['em']}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58&klt=101&fqt=1&end=20500101&lmt={lmt}"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if r.status_code == 200:
            klines = r.json().get("data", {}).get("klines") or []
            rows = []
            for line in klines:
                parts = line.split(",")
                if len(parts) >= 6:
                    rows.append({"date": pd.to_datetime(parts[0]).date(), "open": float(parts[1]), "close": float(parts[2]), "high": float(parts[3]), "low": float(parts[4]), "volume": float(parts[5])})
            if len(rows) >= 5:
                return pd.DataFrame(rows).sort_values("date"), "东方财富 K线接口", True
    except Exception:
        pass
    n = {"1mo":22,"3mo":66,"6mo":130,"1y":250,"2y":500}.get(period, 130)
    base = float(info["base"])
    seed = sum(ord(ch) for ch in symbol_key)
    rows, price, end_dt = [], base, pd.Timestamp.today().date()
    for i in range(n):
        d = end_dt - pd.Timedelta(days=n - 1 - i)
        wave = math.sin((i + seed) * 0.13) * 0.009 + math.cos((i + seed) * 0.05) * 0.005 + 0.0007
        prev = price
        price = max(1.0, price * (1 + wave))
        o = prev * (1 + math.sin(i * 0.7 + seed) * 0.003)
        h = max(o, price) * (1 + abs(math.sin(i * 0.3 + seed)) * 0.006)
        l = min(o, price) * (1 - abs(math.cos(i * 0.4 + seed)) * 0.006)
        rows.append({"date": d, "open": round(o, 2), "high": round(h, 2), "low": round(l, 2), "close": round(price, 2), "volume": round(1e6 * (1 + abs(math.sin(i * 0.2 + seed)) * 2), 0)})
    return pd.DataFrame(rows), "模拟兜底行情（外部接口暂不可达）", False

def compute_stock_metrics(df):
    if df.empty or len(df) < 5: return None
    d = df.copy().sort_values("date")
    d["MA5"] = d["close"].rolling(5).mean()
    d["MA20"] = d["close"].rolling(20, min_periods=5).mean()
    d["MA60"] = d["close"].rolling(60, min_periods=10).mean()
    delta = d["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    d["RSI14"] = 100 - (100 / (1 + gain / loss.replace(0, 1e-9)))
    ema12, ema26 = d["close"].ewm(span=12, adjust=False).mean(), d["close"].ewm(span=26, adjust=False).mean()
    d["DIF"] = ema12 - ema26
    d["DEA"] = d["DIF"].ewm(span=9, adjust=False).mean()
    d["MACD_HIST"] = (d["DIF"] - d["DEA"]) * 2
    last = d.iloc[-1]
    latest = float(last["close"])
    prev = float(d.iloc[-2]["close"]) if len(d) >= 2 else latest
    day_pct = (latest - prev) / prev * 100 if prev else 0.0
    first_c = float(d.iloc[0]["close"])
    period_pct = (latest - first_c) / first_c * 100 if first_c else 0.0
    ma5, ma20, ma60 = [float(last[m]) if pd.notna(last[m]) else latest for m in ("MA5","MA20","MA60")]
    rsi = float(last["RSI14"]) if pd.notna(last["RSI14"]) else 50.0
    dif, dea, hist = [float(last[m]) if pd.notna(last[m]) else 0.0 for m in ("DIF","DEA","MACD_HIST")]
    ma_trend = "多头排列/上行" if (latest > ma20 and ma5 > ma20 and (ma60 <= ma20 or latest > ma60)) else ("空头排列/下行" if (latest < ma20 and ma5 < ma20 and latest < ma60) else "均线交织/震荡")
    macd_state = "金叉/红柱" if (dif > dea and hist > 0) else ("死叉/绿柱" if (dif < dea and hist < 0) else "收敛/粘合")
    rsi_state = "超买(>70)" if rsi >= 70 else ("超卖(<30)" if rsi <= 30 else ("偏强(55-70)" if rsi >= 55 else ("偏弱(30-45)" if rsi <= 45 else "中性")))
    rets = d["close"].pct_change().dropna()
    vol_annual = float(rets.std() * math.sqrt(252) * 100) if len(rets) >= 5 else 0.0
    max_dd = float((d["close"] / d["close"].cummax() - 1).min() * 100)
    high20, low20 = float(d["close"].tail(20).max()), float(d["close"].tail(20).min())
    score = int(latest > ma20) + int(ma5 > ma20) + int(dif > dea) + int(45 <= rsi <= 70) + int(max_dd > -15)
    signal = "偏多观察" if score >= 4 else ("中性/等待" if score >= 2 else "偏弱/防守")
    return {"df": d, "latest": latest, "day_pct": day_pct, "period_pct": period_pct, "ma5": ma5, "ma20": ma20, "ma60": ma60, "ma_trend": ma_trend, "rsi": rsi, "rsi_state": rsi_state, "dif": dif, "dea": dea, "hist": hist, "macd_state": macd_state, "vol_annual": vol_annual, "max_dd": max_dd, "high20": high20, "low20": low20, "signal": signal}

def render_stock_chart_panel():
    st.markdown("#### 📈 专业行情与技术分析工作台")
    c1, c2, c3 = st.columns([3, 1, 1])
    with c1:
        selected_keys = st.multiselect("选择标的（单标的看K线+MACD+RSI；多标的看归一化收益对比）", list(STOCK_SYMBOLS.keys()), default=["标普500 (^GSPC)","纳斯达克 (^IXIC)","上证指数 (000001.SS)","英伟达 (NVDA)","特斯拉 (TSLA)"], key="stock_chart_symbols")
    with c2:
        period = st.selectbox("时间区间", ["1mo","3mo","6mo","1y","2y"], index=2, format_func=lambda x: {"1mo":"近1月","3mo":"近3月","6mo":"近6月","1y":"近1年","2y":"近2年"}[x], key="stock_chart_period")
    with c3:
        view_mode = st.selectbox("图表视图", ["自动（单标的K线/多标的对比）","多标的归一化收益对比"], index=0, key="stock_chart_view")
    if not selected_keys:
        st.info("请至少选择一个标的。")
        return "", pd.DataFrame()
    all_metrics, chart_frames, rows_table = {}, [], []
    for key in selected_keys:
        df, src, is_real = fetch_stock_history(key, period)
        m = compute_stock_metrics(df)
        if not m: continue
        all_metrics[key] = (m, src, is_real)
        d = m["df"].copy(); d["标的"] = key; chart_frames.append(d)
        rows_table.append({
            "标的": key, "数据源": src, "最新价": round(m["latest"],2), "日涨跌%": round(m["day_pct"],2),
            "区间涨跌%": round(m["period_pct"],2), "MA5": round(m["ma5"],2), "MA20": round(m["ma20"],2), "MA60": round(m["ma60"],2),
            "均线趋势": m["ma_trend"], "RSI14": round(m["rsi"],1), "RSI状态": m["rsi_state"], "MACD": m["macd_state"],
            "年化波动%": round(m["vol_annual"],1), "最大回撤%": round(m["max_dd"],1), "20日高/低": f"{m['high20']:.2f}/{m['low20']:.2f}", "综合信号": m["signal"]
        })
    if not rows_table:
        st.warning("未获取到有效行情数据。")
        return "", pd.DataFrame()
    metrics_df = pd.DataFrame(rows_table)
    st.dataframe(metrics_df, width="stretch", hide_index=True)
    force_compare = view_mode == "多标的归一化收益对比"
    use_compare = force_compare or len(selected_keys) > 1
    if not use_compare:
        key = selected_keys[0]; m, src, _ = all_metrics[key]; d = m["df"]
        fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.04, row_heights=[0.58,0.18,0.24], subplot_titles=(f"{key} K线 + 均线","成交量","RSI(14)"))
        fig.add_trace(go.Candlestick(x=d["date"], open=d["open"], high=d["high"], low=d["low"], close=d["close"], name="K线", increasing_line_color="#dc2626", decreasing_line_color="#16a34a"), row=1, col=1)
        for ma_col, color in [("MA5","#f59e0b"),("MA20","#2563eb"),("MA60","#7c3aed")]:
            fig.add_trace(go.Scatter(x=d["date"], y=d[ma_col], mode="lines", name=ma_col, line=dict(width=1.2, color=color)), row=1, col=1)
        fig.add_trace(go.Bar(x=d["date"], y=d["volume"], name="成交量", marker_color="#94a3b8"), row=2, col=1)
        fig.add_trace(go.Scatter(x=d["date"], y=d["RSI14"], mode="lines", name="RSI14", line=dict(color="#0ea5e9", width=1.4)), row=3, col=1)
        for yv, colr in [(70,"#ef4444"),(30,"#16a34a"),(50,"#94a3b8")]:
            fig.add_hline(y=yv, line_dash="dot", line_color=colr, row=3, col=1)
        fig.update_layout(height=760, margin=dict(l=0,r=0,t=40,b=0), xaxis_rangeslider_visible=False, legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1), title=dict(text=f"{key} 专业K线与技术指标（{period}）"))
        st.plotly_chart(fig, width="stretch", key=f"stock_kline_{core.stable_key(key + period)}")
    else:
        fig = go.Figure()
        for key in selected_keys:
            if key not in all_metrics: continue
            m, _, _ = all_metrics[key]; d = m["df"].copy()
            base = float(d["close"].iloc[0]) or 1.0
            fig.add_trace(go.Scatter(x=d["date"], y=(d["close"]/base - 1)*100, mode="lines", name=key))
        fig.update_layout(height=520, margin=dict(l=0,r=0,t=40,b=0), title=dict(text=f"多标的归一化收益对比（{period}）"), xaxis_title="日期", yaxis_title="累计涨跌幅(%)", hovermode="x unified", legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1))
        st.plotly_chart(fig, width="stretch", key=f"stock_compare_{core.stable_key('|'.join(sorted(selected_keys)) + period)}")
    if chart_frames:
        merged = pd.concat(chart_frames, ignore_index=True)
        csv_key_factor = core.stable_key("|".join(sorted(selected_keys)) + "|" + period)
        st.download_button("📥 下载行情与技术指标 CSV", data=merged.to_csv(index=False).encode("utf-8-sig"), file_name=f"stock_pro_{period}.csv", mime="text/csv", width="stretch", key=f"dl_stock_csv_pro_{csv_key_factor}")
    tech_lines = [
        f"{r['标的']}：最新 {r['最新价']}，日涨跌 {r['日涨跌%']}%，区间涨跌 {r['区间涨跌%']}%，MA5 {r['MA5']}/MA20 {r['MA20']}/MA60 {r['MA60']}，{r['均线趋势']}；RSI14 {r['RSI14']}({r['RSI状态']})；MACD {r['MACD']}；年化波动 {r['年化波动%']}%；最大回撤 {r['最大回撤%']}%；20日高/低 {r['20日高/低']}；信号 {r['综合信号']}。"
        for _, r in metrics_df.iterrows()
    ]
    return "\n".join(tech_lines), metrics_df

def run_global_stock_analysis(stock_items, technical_summary=""):
    compact_news = []
    for it in (stock_items or [])[:30]:
        t = str(it.get("title_zh") or it.get("title") or "").strip()
        s = str(it.get("summary") or "").strip()
        if t:
            compact_news.append(f"- [{str(it.get('published_at') or it.get('seendate') or '')[:16]}] {t}（{it.get('source','')}）{('：' + s[:180]) if s else ''}")
    tech_block = technical_summary or "暂无技术面数据"
    if len(tech_block) > 6000:
        tech_block = tech_block[:6000] + "\n...（技术指标内容过长已截断，完整指标见上方表格）"
    prompt = f"""你是机构级全球宏观与跨市场股票投资策略师。请基于【专业技术面指标】与【最新全球股市/宏观情报】，输出专业、可执行、可核查的全球股票投研报告（Markdown）。禁止编造未给出的行情数字，不承诺收益，必须包含风险提示与免责声明。
【专业技术面指标】
{tech_block}
【最新全球股市/宏观情报】
{chr(10).join(compact_news[:25]) or '- 暂无最新抓取资讯'}
【输出结构】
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
    return f"### 📈 全球股票专业投研报告（本地结构化兜底）\n\n## 1. 执行摘要与市场温度\n{technical_summary}\n\n## 2. 宏观与估值\n关注美联储路径、美债收益率、美元、通胀与盈利预期。\n\n## 3. 行业配置矩阵\n- AI算力/半导体：超配（分批建仓）\n- 国防安全：标配偏超配\n- 能源资源：标配\n- 高股息防御：标配\n- 关税敏感出口链：低配\n\n## 4. 组合与风险预算\n稳健型股票35%-50%；均衡型55%-70%；进取型75%-85%。单一高波动板块不超25%。\n\n## 5. 风险提示与免责声明\n本文基于公开资讯与技术指标推演，仅供研究参考，不构成个别证券买卖建议或收益承诺；市场有风险，投资需谨慎。"

# ================= 数据加载 + 缓存 =================
@st.cache_data(ttl=300, show_spinner=False)
def load_dashboard_data():
    news = core.fetch_all_news(200)
    history = core.fetch_history()
    internals_local = [i for i in history if not str(i.get("topic","")).startswith("[快讯]")]
    try: due_local, pending_local = core.get_due_ledger_summary(False)
    except Exception: due_local, pending_local = [], 0
    try: gh_local = core.get_gh_status()
    except Exception: gh_local = None
    return news, history, internals_local, due_local, pending_local, gh_local

try:
    all_data, history_data, internals, due_rows, pending_cnt, gh_status = load_dashboard_data()
except Exception as e:
    st
