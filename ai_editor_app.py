import os, re, math, time, html
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide", initial_sidebar_state="expanded")

try:
    for k in ["SUPABASE_URL", "SUPABASE_KEY", "WECOM_WEBHOOK", "DEEPSEEK_API_KEY", "SITE_URL"]:
        if k in st.secrets:
            os.environ[k] = str(st.secrets[k]).strip()
except Exception:
    pass

# ================= 登录 =================
if "logged_in" not in st.session_state: st.session_state.logged_in = False
if "login_fails" not in st.session_state: st.session_state.login_fails = 0
if "lock_until" not in st.session_state: st.session_state.lock_until = 0
if "login_time" not in st.session_state: st.session_state.login_time = 0

if st.session_state.logged_in and st.session_state.login_time:
    if time.time() - st.session_state.login_time > 8 * 3600:
        st.session_state.logged_in = False
        st.session_state.login_time = 0

if not st.session_state.logged_in:
    st.title("🔐 全球政军情报指挥中心 - 访问受限")
    try:
        real_pwd = str(st.secrets.get("APP_PASSWORD", "123456")).strip()
    except Exception:
        real_pwd = "123456"
    if time.time() < st.session_state.lock_until:
        st.error("❌ 登录失败次数过多，请稍后再试。")
    else:
        pwd = st.text_input("请输入访问密码：", type="password")
        if st.button("登录系统", type="primary"):
            if pwd == real_pwd:
                st.session_state.logged_in = True
                st.session_state.login_time = time.time()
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

# ================= 重型模块 =================
import requests
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit.components.v1 as components
from jobs import intel_core as core

try:
    from jobs import event_dedup
except Exception:
    event_dedup = None

try:
    core.init_runtime()
except Exception:
    pass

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
.hero-title{font-size:1.9rem;font-weight:800;color:#1E3A8A;margin-bottom:2px}
.hero-sub{color:#64748b;margin:0 0 10px;font-size:.92rem}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:.74rem;font-weight:600;margin-right:5px;margin-top:4px;border:1px solid transparent}
.badge-high{background:#fee2e2;color:#991b1b;border-color:#fca5a5}
.badge-mid{background:#fef3c7;color:#92400e;border-color:#fcd34d}
.badge-low{background:#e2e8f0;color:#475569;border-color:#cbd5e1}
.badge-due{background:#fee2e2;color:#991b1b;border-color:#ef4444;font-weight:800}
.badge-hot{background:#fff7ed;color:#c2410c;border-color:#fdba74;font-weight:800}
.tag-entity{background:#e2e8f0;color:#475569;padding:2px 8px;border-radius:12px;font-size:.78em;margin-right:5px;display:inline-block;margin-top:5px}
.hint-box{background:#f0fdf4;border:1px solid #bbf7d0;color:#166534;padding:8px 10px;border-radius:8px;font-size:.9em;margin-top:6px}
.mil-card-title{font-size:1.05rem;font-weight:700;color:#0f172a;margin-bottom:4px}
.mil-card-line{font-size:.9rem;color:#334155;margin:3px 0}
.mil-card-sub{font-size:.86rem;color:#475569;margin-top:4px}
.sig-ai-box{background:#eff6ff;border-left:4px solid #2563eb;padding:8px 10px;border-radius:6px;font-size:.9rem;color:#1e3a8a;margin-top:6px}
.stock-box{background:#f0fdf4;border-left:4px solid #16a34a;padding:10px 12px;border-radius:6px;font-size:.9rem;color:#14532d;margin-top:6px}
.hot-box{background:#fff7ed;border-left:4px solid #ea580c;padding:8px 10px;border-radius:6px;margin-top:6px}
</style>""", unsafe_allow_html=True)

MAX_DAILY_LLM = 150
_MEM_CACHE = {}

def consume_llm():
    if st.session_state.llm_calls >= MAX_DAILY_LLM:
        st.error("⚠️ 今日 AI 调用达到上限。")
        return False
    st.session_state.llm_calls += 1
    return True

def safe_key(s):
    try:
        return core.stable_key(s)
    except Exception:
        return str(abs(hash(str(s))))[:16]

def safe_time(it):
    try:
        return core.item_time(it)
    except Exception:
        return None

def item_uid(it):
    raw = str(it.get("title", "")).strip()
    url = str(it.get("url", "")).strip()
    return safe_key(f"{raw}|{url}")

def direct_wecom_send(content):
    url = os.environ.get("WECOM_WEBHOOK", "").strip()
    if not url:
        return "未配置 WECOM_WEBHOOK"
    try:
        data = content.encode("utf-8")
        if len(data) > 3800:
            content = data[:3700].decode("utf-8", errors="ignore") + "\n\n> …消息过长已截断"
        r = requests.post(url, json={"msgtype": "markdown", "markdown": {"content": content}}, timeout=15)
        j = r.json() if r.status_code == 200 else {}
        if j.get("errcode") == 0:
            return "success"
        return f"HTTP {r.status_code} errcode={j.get('errcode')} errmsg={j.get('errmsg')}"
    except Exception as e:
        return f"请求异常: {e}"

# ================= 装备识别 =================
MIL_KW_RE = re.compile(
    r"航母|舰艇|军舰|驱逐舰|护卫舰|巡洋舰|潜艇|核潜艇|战机|战斗机|轰炸机|军机|导弹|弹道导弹|巡航导弹|高超音速|"
    r"防空系统|反导|军演|军事部署|军事调动|兵力调动|航母战斗群|打击群|军港|军用机场|战备警巡|联合演训|实弹射击|"
    r"航母编队|舰载机|两栖攻击舰|侦察机|预警机|carrier|warship|destroyer|frigate|submarine|missile|"
    r"fighter jet|bomber|troop deployment|military drill|naval fleet|amphibious",
    re.I,
)
NON_MIL_RE = re.compile(r"统计局|党组书记|局长|任免|任命|人事调整|职务交接|地方经济|市长|省长|县委书记|市委书记|发改委|财政局|教育厅|卫健委|法院|检察院|政协|人大|选举|就职|辞职|免职|厅局级|地方厅局", re.I)
BIZ_NOISE_RE = re.compile(r"特斯拉|Tesla|合并传闻|财报|营收|净利润|股价|A股|基金净值|楼市|房价|娱乐|体育|明星|综艺|电影票房", re.I)
BAD_EQUIP = {"", "其他", "无", "未知", "综合", "其他装备", "N/A", "null", "None"}
VALID_EQUIP = {"航母","舰艇","驱逐舰","护卫舰","巡洋舰","潜艇","核潜艇","战机","战斗机","轰炸机","军机","导弹","弹道导弹","巡航导弹","高超音速导弹","防空系统","雷达","部队/调动","兵力调动","舰队","航母战斗群","两栖攻击舰","舰载机"}

def detect_equip(it):
    eq = str(it.get("mil_equip_type") or "").strip()
    if eq and eq not in BAD_EQUIP:
        return eq
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    for k in ["航母","核潜艇","潜艇","驱逐舰","护卫舰","舰艇","战机","轰炸机","导弹","军演","调动"]:
        if k in txt:
            return k
    return "装备调动"

def is_mil(it):
    if not isinstance(it, dict):
        return False
    ck = "mil|" + item_uid(it)
    if ck in _MEM_CACHE:
        return _MEM_CACHE[ck]
    title = f"{it.get('title','')} {it.get('title_zh','')}"
    all_txt = f"{title} {it.get('summary','')}"
    if NON_MIL_RE.search(title) and not MIL_KW_RE.search(title):
        _MEM_CACHE[ck] = False
        return False
    if BIZ_NOISE_RE.search(title) and not re.search(r"国防部|五角大楼|军费|导弹|航母|军演|军售|军工", title, re.I):
        _MEM_CACHE[ck] = False
        return False
    eq = str(it.get("mil_equip_type") or "").strip()
    has_valid = eq not in BAD_EQUIP and (eq in VALID_EQUIP or any(k in eq for k in ["航母","舰","潜艇","战机","导弹","军机","防空","雷达","部队"]))
    has_kw = bool(MIL_KW_RE.search(all_txt))
    if it.get("topic_tag") == "军事装备与调动" and (has_valid or has_kw):
        res = True
    elif has_valid and has_kw:
        res = True
    else:
        res = bool(MIL_KW_RE.search(title))
    _MEM_CACHE[ck] = res
    return res

MODEL_ITEMS = [
    (r"福特号|CVN[-\s]?78", "福特号航母 (CVN-78)"), (r"尼米兹号|CVN[-\s]?68", "尼米兹号航母 (CVN-68)"),
    (r"里根号|CVN[-\s]?76", "里根号航母 (CVN-76)"), (r"罗斯福号|CVN[-\s]?71", "罗斯福号航母 (CVN-71)"),
    (r"林肯号|CVN[-\s]?72", "林肯号航母 (CVN-72)"), (r"华盛顿号|CVN[-\s]?73", "华盛顿号航母 (CVN-73)"),
    (r"卡尔[·.]?文森号|CVN[-\s]?70", "卡尔·文森号航母 (CVN-70)"), (r"山东舰|山东号", "山东舰航母"),
    (r"辽宁舰|辽宁号", "辽宁舰航母"), (r"福建舰|福建号", "福建舰航母"), (r"出云号|出云", "出云号准航母/护卫舰"),
    (r"加贺号|加贺", "加贺号准航母/护卫舰"), (r"伊丽莎白女王", "伊丽莎白女王号航母"), (r"威尔士亲王", "威尔士亲王号航母"),
    (r"戴高乐", "戴高乐号航母"), (r"阿利[·.]?伯克|伯克级|DDG[-\s]?\d+", "阿利·伯克级驱逐舰"),
    (r"朱姆沃尔特|DDG[-\s]?1000", "朱姆沃尔特级驱逐舰"), (r"055型|南昌舰|拉萨舰|鞍山舰|无锡舰|大连舰", "055型万吨驱逐舰"),
    (r"052D|052C", "052D/C型驱逐舰"), (r"054A|054B", "054型导弹护卫舰"), (r"摩耶级|摩耶号", "摩耶级宙斯盾驱逐舰"),
    (r"爱宕级|爱宕号", "爱宕级宙斯盾驱逐舰"), (r"金刚级|金刚号", "金刚级宙斯盾驱逐舰"), (r"最上型|最上号", "最上型护卫舰"),
    (r"世宗大王", "世宗大王级驱逐舰"), (r"弗吉尼亚级|Virginia", "弗吉尼亚级核潜艇"), (r"俄亥俄级|Ohio", "俄亥俄级核潜艇"),
    (r"海狼级|Seawolf", "海狼级核潜艇"), (r"洛杉矶级", "洛杉矶级核潜艇"), (r"北风之神", "北风之神级战略核潜艇"),
    (r"亚森级", "亚森级攻击核潜艇"), (r"基洛级", "基洛级常规潜艇"), (r"苍龙级", "苍龙级潜艇"), (r"大鲸级", "大鲸级潜艇"),
    (r"094型?|晋级", "094型战略核潜艇"), (r"093型?|商级", "093型攻击核潜艇"), (r"F-35B?C?|F35", "F-35隐身战机"),
    (r"F-22|F22", "F-22隐身战机"), (r"F-15|F15", "F-15战机"), (r"F-16|F16", "F-16战机"), (r"B-52|B52", "B-52战略轰炸机"),
    (r"B-1B|B1B", "B-1B战略轰炸机"), (r"B-2|B2(?!\d)", "B-2隐身轰炸机"), (r"F/A-18|超级大黄蜂", "F/A-18舰载战机"),
    (r"EA-18G|咆哮者", "EA-18G电子战机"), (r"P-8A|海神", "P-8A反潜巡逻机"), (r"RC-135", "RC-135侦察机"),
    (r"E-3|预警机", "E-3预警机"), (r"歼-?20|J-?20", "歼-20隐身战机"), (r"歼-?16|J-?16", "歼-16战机"),
    (r"歼-?35|J-?35", "歼-35舰载隐身战机"), (r"轰-?6K|轰-?6N|H-?6", "轰-6K/N轰炸机"), (r"运-?20|Y-?20", "运-20运输机"),
    (r"苏-?57|Su-?57", "苏-57战机"), (r"苏-?35|Su-?35", "苏-35战机"), (r"苏-?34|Su-?34", "苏-34战斗轰炸机"),
    (r"图-?95|Tu-?95", "图-95战略轰炸机"), (r"图-?160|Tu-160", "图-160战略轰炸机"), (r"战斧|Tomahawk", "战斧巡航导弹"),
    (r"标准-?6|SM-?6", "标准-6防空/反舰导弹"), (r"爱国者|PAC-?3", "爱国者PAC-3防空系统"), (r"萨德|THAAD", "萨德反导系统"),
    (r"堤丰|Typhon", "堤丰中程导弹系统"), (r"海马斯|HIMARS", "海马斯火箭炮/导弹系统"), (r"ATACMS", "ATACMS陆军战术导弹"),
    (r"东风-?21D?|DF-?21", "东风-21D反舰弹道导弹"), (r"东风-?26|DF-?26", "东风-26中远程弹道导弹"),
    (r"东风-?17|DF-?17", "东风-17高超音速导弹"), (r"东风-?41|DF-?41", "东风-41洲际导弹"),
    (r"鹰击-?21|YJ-?21", "鹰击-21高超音速反舰导弹"), (r"伊斯坎德尔", "伊斯坎德尔导弹"),
    (r"匕首|Kinzhal", "匕首高超音速导弹"), (r"锆石|Zircon", "锆石高超音速导弹"), (r"民兵-?3", "民兵-3洲际导弹"),
]
MODEL_PATTERNS = [(re.compile(p, re.I), l) for p, l in MODEL_ITEMS]

LOCATION_COORDS = {
    "南海":(14.5,114.0),"东海":(28.5,125.0),"台海":(24.5,119.5),"台湾海峡":(24.5,119.5),"西太平洋":(18.0,135.0),
    "菲律宾海":(20.0,130.0),"日本海":(40.0,135.0),"宫古海峡":(24.8,125.5),"对马海峡":(34.5,129.5),"黄海":(35.5,123.5),
    "波斯湾":(26.5,52.0),"霍尔木兹海峡":(26.6,56.5),"红海":(20.0,38.5),"亚丁湾":(12.0,47.0),"地中海":(35.0,18.0),
    "黑海":(43.0,34.0),"波罗的海":(57.0,19.0),"北极":(80.0,0.0),"关岛":(13.45,144.79),"横须贺":(35.29,139.67),
    "佐世保":(33.16,129.72),"冲绳":(26.33,127.80),"嘉手纳":(26.35,127.77),"岩国":(34.14,132.24),"珍珠港":(21.35,-157.95),
    "夏威夷":(21.3,-157.8),"圣迭戈":(32.68,-117.18),"诺福克":(36.95,-76.30),"釜山":(35.10,129.04),
    "新加坡":(1.26,103.84),"迪戈加西亚":(-7.32,72.42),"海参崴":(43.1,131.9),"摩尔曼斯克":(68.97,33.08),
    "塞瓦斯托波尔":(44.6,33.5),"日本":(36.0,138.0),"俄罗斯":(60.0,90.0),"美国":(38.0,-97.0),"中国":(35.0,105.0),
    "菲律宾":(13.0,122.0),"澳大利亚":(-25.0,134.0),"印度":(22.0,79.0),"韩国":(37.5,127.5),"朝鲜":(39.5,127.0),
    "英国":(54.0,-2.0),"法国":(46.0,2.0),"德国":(51.0,10.0),"伊朗":(32.0,53.0),"以色列":(31.5,35.0),
    "乌克兰":(49.0,32.0),"台湾":(23.7,121.0),
}
SORTED_LOC = sorted(LOCATION_COORDS.keys(), key=len, reverse=True)

def refine_equip(it, txt):
    if re.search(r"航母|carrier|福特号|尼米兹|里根号|山东舰|辽宁舰|福建舰|出云|加贺", txt, re.I): return "航母"
    if re.search(r"潜艇|核潜艇|submarine|弗吉尼亚|俄亥俄|北风之神|基洛|苍龙|094|093", txt, re.I): return "潜艇"
    if re.search(r"驱逐舰|destroyer|伯克|055型|052D|052C|摩耶|爱宕|金刚|世宗大王", txt, re.I): return "驱逐舰"
    if re.search(r"护卫舰|frigate|054A|054B|最上型|巡洋舰", txt, re.I): return "舰艇"
    if re.search(r"战机|战斗机|轰炸机|军机|侦察机|预警机|fighter|bomber|F-35|F-22|歼-20|轰-6|B-52|B-1B|B-2|苏-57|图-95", txt, re.I): return "战机"
    if re.search(r"导弹|防空|反导|missile|萨德|爱国者|战斧|东风|伊斯坎德尔|堤丰|海马斯|ATACMS|锆石|匕首", txt, re.I): return "导弹"
    if re.search(r"军演|部署|调动|兵力|troop|drill|deployment", txt, re.I): return "部队调动"
    return detect_equip(it)

def resolve_loc(raw, txt):
    raw = str(raw or "").strip()
    for key in SORTED_LOC:
        if key in txt or (raw and key in raw):
            lat, lon = LOCATION_COORDS[key]
            return (raw if raw and len(raw) > len(key) and key in raw else key), lat, lon
    if raw in LOCATION_COORDS:
        return raw, *LOCATION_COORDS[raw]
    return (raw, None, None) if raw else ("全球（位置待研判）", None, None)

def extract_model(it, equip_type):
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    for pat, label in MODEL_PATTERNS:
        if pat.search(txt):
            return label
    m = re.search(r"([\u4e00-\u9fa5A-Za-z0-9·\-]{2,14}(?:号|级|型))", str(it.get("title_zh") or it.get("title") or ""))
    if m:
        return m.group(1).strip()
    t = str(it.get("title_zh") or it.get("title") or "").strip()
    return (t[:20] + "…" if len(t) > 20 else t) or f"{equip_type}（型号待研判）"

def extract_mil(it):
    ck = "mild|" + item_uid(it)
    if ck in _MEM_CACHE:
        return _MEM_CACHE[ck]
    title_zh = str(it.get("title_zh") or it.get("title") or "").strip()
    txt = f"{it.get('title','')} {title_zh} {it.get('summary','')} {it.get('mil_location','')} {it.get('mil_equip_type','')}"
    eq = refine_equip(it, txt)
    model = extract_model(it, eq)
    loc, lat, lon = resolve_loc(it.get("mil_location"), txt)
    d = {
        "equip_type": eq, "model": model, "location": loc, "lat": lat, "lon": lon,
        "next_move": str(it.get("mil_next_move") or "").strip() or "待智能研判（点击『🧠 补充研判』生成具体去向）",
        "target": str(it.get("mil_target") or "").strip() or "待研判",
        "analysis": str(it.get("summary") or "").strip() or title_zh,
        "title": title_zh or model,
        "time": str(it.get("published_at") or it.get("seendate") or "")[:16],
        "source": str(it.get("source") or ""),
        "raw": it,
    }
    _MEM_CACHE[ck] = d
    return d

# ================= 政治信号 =================
FOREIGN_RE = re.compile(r"外交|外长|外交部|声明|峰会|会晤|制裁|反制|关税|出口管制|北约|欧盟|联合国|白宫|克里姆林宫|总统|总理|首相|防长|国防部|台海|南海|俄乌|乌克兰|中东|巴以|以色列|伊朗|朝鲜|印太|亚太|美国|俄罗斯|英国|法国|德国|日本|印度|核|警告|谴责|谈判|停火|军援|大选|议会|法案|election|sanctions|tariff|NATO|EU|UN|White House|Kremlin|Pentagon|Taiwan|Ukraine|Middle East|Iran|North Korea", re.I)
NOISE_RE = re.compile(r"体育|娱乐|明星|彩票|天气|A股|基金净值|财报|营收|净利润|楼市|房价|综艺|电影票房", re.I)

ACTOR_ITEMS = [
    (r"美国|美方|白宫|五角大楼|特朗普|拜登|US |United States|White House|Trump|Biden|Pentagon", "美国"),
    (r"俄罗斯|俄方|莫斯科|普京|克里姆林宫|Russia|Kremlin|Putin", "俄罗斯"),
    (r"中国|中方|北京|中国外交部|中国商务部|中国国防部|China|Beijing", "中国"),
    (r"欧盟|欧洲理事会|欧委会|布鲁塞尔|EU|European Union", "欧盟"), (r"北约|NATO", "北约"),
    (r"日本|日方|东京|日本首相|外务省|防卫省|Japan|Tokyo", "日本"), (r"英国|英方|伦敦|UK|Britain", "英国"),
    (r"法国|法方|巴黎|France", "法国"), (r"德国|德方|柏林|Germany", "德国"), (r"印度|印方|新德里|India", "印度"),
    (r"伊朗|德黑兰|Iran", "伊朗"), (r"以色列|以方|Israel", "以色列"), (r"乌克兰|乌方|基辅|Ukraine", "乌克兰"),
    (r"朝鲜|朝方|平壤|North Korea|DPRK", "朝鲜"), (r"韩国|韩方|首尔|South Korea", "韩国"),
    (r"台湾|台当局|台北|Taiwan", "台湾地区"), (r"联合国|安理会|United Nations|\bUN\b", "联合国"), (r"东盟|ASEAN", "东盟"),
]
ACTOR_PATTERNS = [(re.compile(p, re.I), l) for p, l in ACTOR_ITEMS]

SIG_TYPE_ITEMS = [
    (r"制裁|出口管制|实体清单|禁运|反制|关税|加征|贸易战|投资限制|芯片管制|断供|脱钩", "制裁/经贸施压"),
    (r"峰会|会晤|会谈|访问|联合声明|公报|协议|条约|对话|磋商|合作|签署|停火", "外交接触/协议"),
    (r"谴责|警告|抗议|威胁|强硬|红线|回应|批驳|不满|反对|施压|驱逐|断交", "外交表态/警告"),
    (r"北约|欧盟|东盟|联合国|G7|G20|金砖|上合|联盟|军援|援助|联合演训|AUKUS|QUAD", "联盟/多边动向"),
    (r"大选|选举|议会|法案|政府更迭|内阁|辞职|弹劾", "内政与政局信号"),
    (r"台海|台湾|南海|东海|涉台|涉港|印太", "地缘安全信号"),
    (r"俄乌|乌克兰|中东|巴以|加沙|以色列|伊朗|朝鲜|冲突|战争|空袭|停火", "热点冲突信号"),
    (r"核|导弹|军演|国防部|防长|军事|威慑|军援|武器", "军事外交/威慑信号"),
    (r"贸易|关税|供应链|芯片|半导体|稀土|能源|石油|天然气|航道|航运", "经贸/能源与供应链信号"),
    (r"气候|环境|移民|难民|人权|网络|太空|科技|人工智能", "议题与全球治理信号"),
]
SIG_PATTERNS = [(re.compile(p, re.I), l) for p, l in SIG_TYPE_ITEMS]
TONE_HARD = re.compile(r"制裁|关税|出口管制|反制|警告|谴责|威胁|禁令|红线|军事|军演|导弹|核|断供|脱钩|冲突|战争|抗议|反对|施压", re.I)
TONE_SOFT = re.compile(r"会晤|会谈|访问|合作|协议|签署|对话|磋商|联合声明|停火|缓和|开放|交流|援助|斡旋", re.I)
MAJOR = {"美国","中国","俄罗斯","欧盟","北约","英国","法国","德国","日本","印度"}
CORE = {"美国","中国","俄罗斯","欧盟","北约"}
OTHER = {"英国","法国","德国","日本","印度"}

def ordered_actors(it):
    title = f"{it.get('title','')} {it.get('title_zh','')}"
    summary = str(it.get("summary") or "")
    ht, ha = [], []
    for idx, (pat, lab) in enumerate(ACTOR_PATTERNS):
        mt = pat.search(title)
        if mt: ht.append((mt.start(), idx, lab))
        ma = pat.search(summary)
        if ma: ha.append((ma.start(), idx, lab))
    ht.sort(key=lambda x: (x[0], x[1]))
    ha.sort(key=lambda x: (x[0], x[1]))
    actors = []
    for _, _, lab in ht + ha:
        if lab not in actors: actors.append(lab)
    return actors

def is_foreign_signal(it):
    if not isinstance(it, dict) or is_mil(it):
        return False
    ck = "sig|" + item_uid(it)
    if ck in _MEM_CACHE:
        return _MEM_CACHE[ck]
    title = f"{it.get('title','')} {it.get('title_zh','')}"
    all_txt = f"{title} {it.get('summary','')}"
    if NOISE_RE.search(all_txt) and not FOREIGN_RE.search(all_txt):
        _MEM_CACHE[ck] = False
        return False
    if NON_MIL_RE.search(title) and not FOREIGN_RE.search(title):
        _MEM_CACHE[ck] = False
        return False
    res = bool(FOREIGN_RE.search(all_txt))
    if not res:
        region = str(it.get("region_tag") or it.get("region") or "")
        res = bool(region and region not in ["中国","国内","全国"] and any(k in region for k in ["国际","全球","美国","欧洲","俄罗斯","日本","中东","亚太","印太","非洲","拉美"]))
    _MEM_CACHE[ck] = res
    return res

def signal_profile(it):
    ck = "prof|" + item_uid(it)
    if ck in _MEM_CACHE:
        return _MEM_CACHE[ck]
    title = str(it.get("title") or "")
    title_zh = str(it.get("title_zh") or "")
    summary = str(it.get("summary") or "")
    txt = f"{title} {title_zh} {summary}"
    actors = ordered_actors(it)
    if not actors:
        region = str(it.get("region_tag") or it.get("region") or "").strip()
        actors = [region] if region else ["多国/国际"]
    if actors == ["多国/国际"] and re.search(r"外交部|商务部|国防部|发言人", txt):
        actors = ["中国"]
    sig_types = []
    for pat, lab in SIG_PATTERNS:
        if pat.search(txt) and lab not in sig_types:
            sig_types.append(lab)
    if not sig_types:
        sig_types = ["国际政治信号"]
    targets = actors[1:3] or ["国际社会/相关方"]
    hard, soft = bool(TONE_HARD.search(txt)), bool(TONE_SOFT.search(txt))
    tone = "强硬/对抗" if (hard and not soft) else ("缓和/接触" if (soft and not hard) else ("强硬与接触并存" if (hard and soft) else "中性/观察"))
    try:
        src_level = core.get_source_level(title, str(it.get("source") or "")).get("level", 1)
    except Exception:
        src_level = 1
    importance = "高" if (src_level >= 3 or re.search(r"制裁|战争|冲突|核|台海|南海|大选|总统|峰会|北约|欧盟|联合国|外交部|谴责|警告|关税|出口管制|军援|停火", txt, re.I)) else "中"
    base = summary.strip() or title_zh or title
    if len(base) > 220:
        base = base[:220] + "…"
    ai_judgment = f"【AI信号分析判断】{'、'.join(actors)}通过该动作释放“{'、'.join(sig_types)}”信号，主要对象为{'、'.join(targets)}，基调偏{tone}。核心信息：{base} 判断：需观察是否伴随具体外交、经贸或安全动作，以及盟友/对手的跟进反应。"
    p = {"actors": actors, "targets": targets, "sig_types": sig_types, "tone": tone, "importance": importance, "base": base, "ai_judgment": ai_judgment}
    _MEM_CACHE[ck] = p
    return p

def enrich_signal(it, extra=""):
    p = signal_profile(it)
    c = dict(it)
    c["summary"] = f"[信号主体:{'、'.join(p['actors'])}][类型:{'、'.join(p['sig_types'])}][对象:{'、'.join(p['targets'])}][倾向:{p['tone']}][重要性:{p['importance']}]{extra} " + str(it.get("summary") or it.get("title_zh") or it.get("title") or "")
    c["topic_tag"] = it.get("topic_tag") or p["sig_types"][0]
    c["region_tag"] = it.get("region_tag") or p["actors"][0]
    return c

def filter_signals(items, scope, region_focus="全部区域热点", power_focus="全部主要大国"):
    if not items:
        return []
    def score(it):
        p = signal_profile(it)
        t = safe_time(it)
        ts = t.timestamp() if t else 0
        s = (5 if p["importance"] == "高" else 0) + (3 if any(k in "、".join(p["sig_types"]) for k in ["制裁","外交接触","警告","热点冲突","地缘安全"]) else 0) + (2 if p["actors"] and p["actors"][0] in MAJOR else 0)
        return (s, ts)
    if "总览" in scope:
        return sorted(items, key=score, reverse=True)
    if "大国" in scope:
        allowed = CORE if power_focus == "美中俄欧核心大国" else (OTHER if power_focus == "日英法德印及其他大国" else MAJOR)
        return sorted([it for it in items if (signal_profile(it)["actors"] or [""])[0] in allowed], key=score, reverse=True)
    res = []
    for it in items:
        if region_focus != "全部区域热点":
            txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')} {it.get('region_tag','')}"
            if region_focus not in txt:
                continue
        res.append(it)
    return sorted(res, key=score, reverse=True)

# ================= AI 研判 =================
def call_deepseek(prompt, max_tokens=1800):
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        return None
    try:
        r = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}], "temperature": 0.3, "max_tokens": max_tokens},
            timeout=60,
        )
        if r.status_code == 200:
            c = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content")
            if isinstance(c, str) and c.strip():
                return c.strip()
    except Exception:
        return None
    return None

def run_smart_assessment(it, extra="", force_mil=False):
    raw = str(it.get("title") or "").strip()
    zh = str(it.get("title_zh") or raw).strip()
    src = str(it.get("source") or "未知")
    url = str(it.get("url") or "")
    summary = str(it.get("summary") or "").strip()
    pub = str(it.get("published_at") or it.get("seendate") or "未知")
    domain = "军事装备与调动" if (force_mil or is_mil(it)) else ("全球政治与外交战略" if is_foreign_signal(it) else "综合政经与地缘战略")
    if domain == "军事装备与调动":
        d = extract_mil(it)
        ctx = f"装备类型:{d['equip_type']} | 型号:{d['model']} | 位置:{d['location']} | 下一步:{d['next_move']} | 目标:{d['target']}"
    else:
        p = signal_profile(it)
        ctx = f"第一主体:{'、'.join(p['actors'])} | 信号类型:{'、'.join(p['sig_types'])} | 对象:{'、'.join(p['targets'])} | 基调:{p['tone']}"
    prompt = f"""你是资深全球政军、地缘战略、科技商业与产业情报研判专家。输出全面、准确、可核查的研判报告（Markdown），严格区分事实与推断，禁止编造。
【情报】标题：{zh}｜原标题：{raw}｜来源：{src}｜时间：{pub}｜链接：{url}｜自动定性：{domain}｜特征：{ctx}｜摘要：{summary or '无'}｜补充：{(extra or '无')[:2000]}
【必须包含7节】
## 1. 核心事实与信号提炼
## 2. 领域定性与战略意图
## 3. 相关方与博弈矩阵
## 4. 多维度影响评估
## 5. 情景推演（A/B/C，给概率%与触发条件）
## 6. 后续关键观察指标（4-6个可验证信号）
## 7. 综合研判结论与元数据（结论/置信度/紧迫度/时间窗口/待核实项）
"""
    out = call_deepseek(prompt, 1800)
    if out and len(out) > 100:
        return out
    try:
        co = core.generate_smart_assessment(raw, f"{raw} {zh} {summary} {extra}", src, url)
        if co:
            return co
    except Exception:
        pass
    return f"### 🧠 智能研判（{domain} · 本地兜底）\n\n1. **核心事实**：{zh}\n2. **特征**：{ctx}\n3. **摘要与影响**：{summary or '需结合后续官方通报核实。'}\n4. **情景推演**：A基准延续；B升级/监管加码；C缓和/澄清替代。\n5. **结论与元数据**：置信度：中；紧迫度：中；时间窗口：1-4周。"

# ================= 股票 =================
STOCK_SYMBOLS = {
    "标普500 (^GSPC)": {"sym": "^GSPC", "base": 5200},
    "纳斯达克 (^IXIC)": {"sym": "^IXIC", "base": 16500},
    "道琼斯 (^DJI)": {"sym": "^DJI", "base": 39000},
    "上证指数 (000001.SS)": {"sym": "000001.SS", "base": 3050},
    "恒生指数 (^HSI)": {"sym": "^HSI", "base": 18500},
    "日经225 (^N225)": {"sym": "^N225", "base": 38500},
    "英伟达 (NVDA)": {"sym": "NVDA", "base": 130},
    "特斯拉 (TSLA)": {"sym": "TSLA", "base": 240},
    "苹果 (AAPL)": {"sym": "AAPL", "base": 210},
    "微软 (MSFT)": {"sym": "MSFT", "base": 420},
    "台积电 (TSM)": {"sym": "TSM", "base": 180},
    "黄金期货 (GC=F)": {"sym": "GC=F", "base": 2600},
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
    n = {"1mo": 22, "3mo": 66, "6mo": 130, "1y": 250, "2y": 500}.get(period, 130)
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
    return pd.DataFrame(rows), "模拟兜底行情（外部接口不可达）", False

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
    ma5, ma20, ma60 = [float(last[m]) if pd.notna(last[m]) else latest for m in ("MA5", "MA20", "MA60")]
    rsi = float(last["RSI14"]) if pd.notna(last["RSI14"]) else 50.0
    dif, dea, hist = [float(last[m]) if pd.notna(last[m]) else 0.0 for m in ("DIF", "DEA", "MACD_HIST")]
    ma_trend = "多头排列/上行" if (latest > ma20 and ma5 > ma20) else ("空头排列/下行" if (latest < ma20 and ma5 < ma20 and latest < ma60) else "均线交织/震荡")
    macd_state = "金叉/红柱" if (dif > dea and hist > 0) else ("死叉/绿柱" if (dif < dea and hist < 0) else "收敛/粘合")
    rsi_state = "超买(>70)" if rsi >= 70 else ("超卖(<30)" if rsi <= 30 else ("偏强(55-70)" if rsi >= 55 else ("偏弱(30-45)" if rsi <= 45 else "中性")))
    rets = d["close"].pct_change().dropna()
    vol_annual = float(rets.std() * math.sqrt(252) * 100) if len(rets) >= 5 else 0.0
    max_dd = float((d["close"] / d["close"].cummax() - 1).min() * 100)
    high20, low20 = float(d["close"].tail(20).max()), float(d["close"].tail(20).min())
    score = int(latest > ma20) + int(ma5 > ma20) + int(dif > dea) + int(45 <= rsi <= 70) + int(max_dd > -15)
    signal = "偏多观察" if score >= 4 else ("中性/等待" if score >= 2 else "偏弱/防守")
    return {"df": d, "latest": latest, "day_pct": day_pct, "period_pct": period_pct, "ma5": ma5, "ma20": ma20, "ma60": ma60, "ma_trend": ma_trend, "rsi": rsi, "rsi_state": rsi_state, "dif": dif, "dea": dea, "hist": hist, "macd_state": macd_state, "vol_annual": vol_annual, "max_dd": max_dd, "high20": high20, "low20": low20, "signal": signal}

def run_global_stock_analysis(stock_items, technical_summary=""):
    news = []
    for it in (stock_items or [])[:25]:
        t = str(it.get("title_zh") or it.get("title") or "").strip()
        s = str(it.get("summary") or "").strip()
        if t:
            news.append(f"- [{str(it.get('published_at') or it.get('seendate') or '')[:16]}] {t}（{it.get('source','')}）{('：' + s[:160]) if s else ''}")
    tech = technical_summary or "暂无技术面数据"
    if len(tech) > 5000:
        tech = tech[:5000] + "\n...（已截断）"
    prompt = f"""你是机构级全球宏观与跨市场股票投资策略师。基于【专业技术面指标】与【最新全球股市/宏观情报】输出专业、可核查的全球股票投研报告（Markdown）。禁止编造行情数字，不承诺收益，必须包含风险提示与免责声明。
【专业技术面指标】
{tech}
【最新全球股市/宏观情报】
{chr(10).join(news[:20]) or '- 暂无最新抓取资讯'}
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
    out = call_deepseek(prompt, 2000)
    if out and len(out) > 100:
        return out
    return f"### 📈 全球股票专业投研报告（本地结构化兜底）\n\n## 1. 执行摘要与市场温度\n{technical_summary}\n\n## 2. 宏观与估值\n关注美联储路径、美债收益率、美元、通胀与盈利预期。\n\n## 3. 行业配置矩阵\n- AI算力/半导体：超配\n- 国防安全：标配偏超配\n- 能源资源：标配\n- 高股息防御：标配\n- 关税敏感出口链：低配\n\n## 4. 组合与风险预算\n稳健型35%-50%；均衡型55%-70%；进取型75%-85%。单一高波动板块不超25%。\n\n## 5. 风险提示与免责声明\n本文仅供研究参考，不构成买卖建议或收益承诺；市场有风险，投资需谨慎。"

# ================= 全球热点新闻抓取与热度 =================
HOT_QUERIES = [
    ("冲突与安全", 'global conflict OR war OR military strike OR ceasefire OR NATO OR "United Nations"'),
    ("大国与外交", '"United States" OR China OR Russia OR EU OR summit OR sanctions OR tariff'),
    ("亚太与台海南海", 'Taiwan OR "South China Sea" OR Japan OR Korea OR Philippines OR Indo-Pacific'),
    ("中东与红海", 'Iran OR Israel OR Gaza OR "Red Sea" OR Houthi OR Syria OR Saudi'),
    ("俄乌与欧洲", 'Ukraine OR Russia OR NATO OR Europe OR Poland OR Baltic'),
    ("全球经济与市场", '"Federal Reserve" OR inflation OR "interest rate" OR oil OR OPEC OR trade OR tariff'),
    ("AI与科技", 'AI OR semiconductor OR chip OR Nvidia OR "artificial intelligence" OR technology'),
]

HOT_BOOST_RE = re.compile(r"战争|冲突|空袭|导弹|袭击|停火|制裁|关税|大选|总统|峰会|北约|欧盟|联合国|台海|南海|红海|伊朗|以色列|乌克兰|俄罗斯|白宫|外交部|央行|美联储|降息|加息|芯片|半导体|AI|航母|军演|war|conflict|strike|missile|ceasefire|sanctions|tariff|election|summit|NATO|UN|Taiwan|South China Sea|Fed|interest rate|chip|semiconductor", re.I)

def hot_score(it):
    cluster_size = int(it.get("_cluster_size") or 1)
    try:
        lv = int(core.get_source_level(str(it.get("title") or ""), str(it.get("source") or "")).get("level", 1))
    except Exception:
        lv = 1
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    kw_hits = len(set(m.group(0).lower() for m in HOT_BOOST_RE.finditer(txt)))
    t = safe_time(it)
    recency = 0
    if t:
        hours = max(0, (datetime.now() - t.replace(tzinfo=None)).total_seconds() / 3600)
        recency = max(0, 30 - hours) if hours <= 72 else 0
    return cluster_size * 18 + lv * 8 + min(kw_hits, 6) * 6 + recency

def fetch_hot_news(force=False):
    cache_key = "hot_news_cache"
    now = time.time()
    if not force and st.session_state.get(cache_key):
        ts, data = st.session_state[cache_key]
        if now - ts < 600:
            return data
    raw_items = []
    for label, q in HOT_QUERIES:
        for is_cn in (False, True):
            try:
                res = core.fetch_google_rss(q, is_cn, 6) or []
                for it in res:
                    it = dict(it)
                    it["_hot_category"] = label
                    raw_items.append(it)
            except Exception:
                continue
    if not raw_items:
        return []
    # 去重
    seen, uniq = set(), []
    for it in raw_items:
        u = item_uid(it)
        if u in seen:
            continue
        seen.add(u)
        uniq.append(it)
    # 事件聚类
    try:
        if event_dedup and len(uniq) > 1:
            uniq = event_dedup.dedup_for_push(uniq, 0.58, 72)
    except Exception:
        pass
    for it in uniq:
        it["_hot_score"] = hot_score(it)
    uniq.sort(key=lambda x: (x.get("_hot_score", 0), safe_time(x).timestamp() if safe_time(x) else 0), reverse=True)
    st.session_state[cache_key] = (now, uniq)
    return uniq

def generate_hot_summary_report(items):
    top = items[:15]
    lines = [f"### 🌍 今日全球热点速览（{datetime.now().strftime('%Y-%m-%d %H:%M')}）", ""]
    for i, it in enumerate(top, 1):
        title = str(it.get("title_zh") or it.get("title") or "").strip()
        src = str(it.get("source") or "")
        t = str(it.get("published_at") or it.get("seendate") or "")[:16]
        cat = str(it.get("_hot_category") or "")
        score = int(it.get("_hot_score") or 0)
        size = int(it.get("_cluster_size") or 1)
        tag = f"（{size}源）" if size > 1 else ""
        lines.append(f"{i}. **[{cat}] {title}**{tag}（热度 {score}｜{src}｜{t}）")
    lines.append("")
    lines.append("#### 🤖 AI 综合速览判断")
    compact = "\n".join([f"- [{it.get('_hot_category','')}] {it.get('title_zh') or it.get('title','')}（{it.get('source','')}）" for it in top[:12]])
    prompt = f"""你是全球情报总编辑。基于以下今日全球热点新闻，输出简洁的全球热点速览（Markdown，600字以内），包括：
1. 今日最核心的3个热点与一句话判断
2. 区域风险温度（高/中/低）
3. 后续最值得关注的3个观察点
禁止编造未给出的新闻。

【今日热点】
{compact}"""
    ai = call_deepseek(prompt, 1200)
    if ai:
        lines.append(ai)
    else:
        lines.append("（AI 暂不可用，以下为本地汇总）\n")
        lines.append(f"- 今日热点共 {len(items)} 条，多源合并热点 {sum(1 for x in items if int(x.get('_cluster_size') or 1) > 1)} 条。")
        cat_count = {}
        for it in top:
            c = str(it.get("_hot_category") or "综合")
            cat_count[c] = cat_count.get(c, 0) + 1
        lines.append("- 分类分布：" + "；".join([f"{k}({v})" for k, v in sorted(cat_count.items(), key=lambda x: -x[1])]))
    return "\n".join(lines)

# ================= 数据加载 =================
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
    all_data, history_data, internals, due_rows, pending_cnt, gh_status = [], [], [], [], 0, None

sources_list = sorted({str(x.get("source", "")) for x in all_data if x.get("source")})[:30] if all_data else []

# ================= 侧边栏 =================
with st.sidebar:
    st.header("📊 系统监控")
    st.caption(f"库内：{len(all_data)} 条 | AI调用：{st.session_state.llm_calls}/{MAX_DAILY_LLM}")
    if gh_status:
        st.caption(f"Actions：{gh_status.get('conclusion')} | {gh_status.get('updated_at')}")
        if gh_status.get("url"):
            st.link_button("查看 Actions", gh_status["url"], width="stretch")
    if due_rows:
        st.error(f"🔔 判断台账 {len(due_rows)} 条已到期")
        if st.button("👉 立即查看到期台账", width="stretch", key="btn_jump_due_ledger", type="primary"):
            st.session_state["main_module"] = "📒 判断台账"
            st.session_state["ledger_view"] = "due"
            st.rerun()
    else:
        st.success("✅ 当前无到期台账")
    st.divider()
    st.header("🎛️ 筛选")
    filter_days = st.select_slider("时间范围", options=[0,1,3,7,14,30,90], value=0, format_func=lambda x: "全部" if x == 0 else f"近{x}天")
    selected_sources = st.multiselect("信源", sources_list, default=[])
    min_rank_label = st.selectbox("最低信源等级", ["全部","主流媒体及以上","通讯社/官方","仅官方"])
    min_rank = {"全部":0,"主流媒体及以上":2,"通讯社/官方":3,"仅官方":4}[min_rank_label]
    sort_by = st.selectbox("排序", ["最新优先","热度优先","相关性优先"])
    page_size = st.selectbox("每页条数", [5,10,20], index=1)
    st.checkbox("🔗 只读分享模式", key="readonly_mode")
    READONLY = bool(st.session_state.get("readonly_mode", False))
    if not READONLY and st.button("🔔 测试企业微信", width="stretch", key="btn_test_wecom"):
        res = direct_wecom_send("### 🔔 微信通道测试\n> 微信通道正常\n> 时间：" + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        st.success("已发送") if res == "success" else st.error(f"发送失败：{res}")
    if st.button("🚪 退出登录", width="stretch", key="btn_logout"):
        st.session_state.logged_in = False
        st.session_state.login_time = 0
        st.rerun()

# ================= 通用渲染 =================
def render_conf(text):
    try:
        meta = core.parse_assessment_meta(str(text or ""))
    except Exception:
        meta = {}
    b = []
    if meta.get("confidence"):
        b.append(f'<span class="badge badge-high">置信度：{html.escape(str(meta["confidence"]))}</span>')
    if meta.get("urgency"):
        b.append(f'<span class="badge badge-mid">紧迫度：{html.escape(str(meta["urgency"]))}</span>')
    if meta.get("time_window"):
        b.append(f'<span class="badge badge-low">窗口：{html.escape(str(meta["time_window"]))}</span>')
    if b:
        st.markdown("".join(b), unsafe_allow_html=True)

def render_formal(items, title, report="", key_prefix=None):
    if not items:
        return
    try:
        hc = core.make_formal_html_report(title, items[:30], report or "")
    except Exception:
        return
    tk = key_prefix or safe_key(f"{title}|{(report or '')[:20]}")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button("🌐 下载正式 HTML", data=hc.encode("utf-8"), file_name=f"report_{safe_key(title)}.html", mime="text/html", width="stretch", key=f"dl_html_{tk}")
    with c2:
        if st.button("👁️ 预览正式 HTML", key=f"prev_html_btn_{tk}", width="stretch"):
            st.session_state[f"html_{tk}"] = hc
    if f"html_{tk}" in st.session_state:
        components.html(st.session_state[f"html_{tk}"], height=650, scrolling=True)

def render_card(it, prefix="item", show_sim=False, force_mil=False):
    raw = str(it.get("title", "无标题")).replace("\n", " ").strip()
    url = str(it.get("url", ""))
    zh = it.get("title_zh") or raw
    if not it.get("title_zh") and re.search(r"[a-zA-Z]{4,}", raw):
        try:
            zh = core.translate_titles((raw,))[0]
        except Exception:
            zh = raw
    src = it.get("source", "未知")
    pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
    try:
        ents = core.parse_entities(it.get("entities"))
        src_info = core.get_source_level(raw, src)
    except Exception:
        ents, src_info = [], {"css": "badge-low", "label": "未知", "media": "未知"}
    uid = item_uid(it)
    k = safe_key(f"{prefix}|{uid}")
    ak = f"assess_{uid}"
    mil_flag = force_mil or is_mil(it)
    with st.container(border=True):
        size = int(it.get("_cluster_size") or 1)
        tag = f"（合并 {size} 源）" if size > 1 else ""
        st.subheader(f"📰 {zh}{tag}")
        if zh and zh != raw:
            st.caption(f"原文：{raw}")
        badges = f'<span class="badge {src_info.get("css","badge-low")}">{html.escape(str(src_info.get("label","")))} · {html.escape(str(src_info.get("media","")))}</span><span class="badge badge-low">来源：{html.escape(str(src))}</span>'
        detail = None
        if mil_flag:
            detail = extract_mil(it)
            badges += f'<span class="badge badge-mid">型号：{html.escape(str(detail["model"]))}</span><span class="badge badge-low">位置：{html.escape(str(detail["location"]))}</span>'
        else:
            p = signal_profile(it)
            badges += f'<span class="badge badge-mid">主体：{html.escape(str(p["actors"][0] if p["actors"] else "多国"))}</span>'
        if show_sim and it.get("similarity") is not None:
            badges += f'<span class="badge badge-high">匹配 {float(it["similarity"])*100:.1f}%</span>'
        st.markdown(badges, unsafe_allow_html=True)
        st.caption(f"🕒 {pub or '未知'}")
        if mil_flag and detail:
            st.warning(f"📍 **当前位置：** {detail['location']} | 🧭 **下一步去向：** {detail['next_move']} | 🎯 **针对目标：** {detail['target']}")
        if it.get("summary"):
            st.info(f"🤖 **摘要：** {it['summary']}")
        if ents:
            st.markdown("".join([f'<span class="tag-entity">{html.escape(str(e.get("text","")))}（{html.escape(str(e.get("label","")))}）</span>' for e in ents[:10]]), unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            if url:
                st.link_button("🔗 原文", url, width="stretch")
        with c2:
            if st.button("🧠 智能研判", key=f"btn_a_{k}", width="stretch", type="primary") and consume_llm():
                with st.spinner("正在生成研判..."):
                    try:
                        txt, _ = core.fetch_article_content_with_cache(url, raw)
                    except Exception:
                        txt = ""
                    st.session_state[ak] = run_smart_assessment(it, txt or it.get("summary", ""), force_mil=force_mil)
        with c3:
            if st.button("🕵️‍♂️ 多源验证", key=f"btn_c_{k}", width="stretch") and consume_llm():
                with st.spinner("正在多源验证..."):
                    try:
                        rel = core.fetch_google_rss(zh[:50], True, 5) or core.fetch_google_rss(zh[:50], False, 5)
                        st.session_state[f"cross_{k}"] = core.analyze_multi_source(zh, tuple([raw] + [x.get("title", "") for x in rel[:5]]))
                    except Exception as e:
                        st.warning(f"多源验证失败：{e}")
        with c4:
            if not READONLY and st.button("📱 微信", key=f"btn_p_{k}", width="stretch"):
                res = direct_wecom_send(f"【情报】{zh}\n> {str(it.get('summary',''))[:150]}\n[原文]({url})")
                st.success("已推送") if res == "success" else st.error(f"推送失败：{res}")
        if ak in st.session_state:
            with st.container(border=True):
                st.markdown("### 🧠 智能研判")
                st.markdown(st.session_state[ak])
                render_conf(st.session_state[ak])
                if not READONLY and st.button("📌 存入判断台账", key=f"btn_l_{k}", width="stretch"):
                    try:
                        ok = core.save_assessment_to_ledger(it, st.session_state[ak])
                    except Exception:
                        ok = False
                    st.success("✅ 已存入台账" if ok else "❌ 保存失败")
        if f"cross_{k}" in st.session_state:
            with st.container(border=True):
                st.markdown("### 📊 多源交叉验证")
                st.markdown(st.session_state[f"cross_{k}"])

def render_paged(items, prefix, show_sim=False, page_key=None, export_title="专业简报", include_formal=True, force_mil=False, dedup=False):
    pk = page_key or f"page_{prefix}"
    src_items = items or []
    if dedup and event_dedup and len(src_items) > 1:
        try:
            src_items = event_dedup.dedup_for_push(src_items, 0.58, 48)
        except Exception:
            pass
    try:
        filtered = core.apply_filters(src_items, filter_days, selected_sources, min_rank, sort_by)
    except Exception:
        filtered = src_items
    deduped, seen = [], set()
    for x in filtered:
        u = item_uid(x)
        if u in seen:
            continue
        seen.add(u)
        deduped.append(x)
    filtered = deduped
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
        try:
            st.download_button("📥 Markdown", core.make_brief_markdown(export_title, filtered[:30]), f"{prefix}.md", width="stretch", key=f"dl_md_{prefix}")
            st.download_button("📄 Word", core.make_docx_bytes(export_title, filtered[:30]), f"{prefix}.docx", width="stretch", key=f"dl_docx_{prefix}")
            st.download_button("📊 Excel", core.make_excel_bytes(export_title, filtered[:100]), f"{prefix}.xlsx", width="stretch", key=f"dl_xlsx_{prefix}")
        except Exception:
            pass
    if include_formal:
        render_formal(filtered[:30], export_title, key_prefix=f"fmt_{prefix}")
    start = (page - 1) * page_size
    for i, it in enumerate(filtered[start:start + page_size]):
        render_card(it, f"{prefix}_{start + i}", show_sim=show_sim, force_mil=force_mil)

# ================= 顶部平铺导航 =================
st.markdown(
    '<div class="hero-title">🌍 全球政军情报指挥中心</div>'
    '<div class="hero-sub">全模块顶部平铺导航 · 全球热点新闻 · 全球情报分析 · 装备当前位置与调度 · 日本动态 · 重点追踪 · 检索与AI · 全球股票投研 · 管理审计</div>',
    unsafe_allow_html=True,
)

MODULES = [
    "🔥 全球热点新闻",
    "📊 情报大屏",
    "📈 全球情报分析",
    "🛳️ 装备与调动",
    "🇯🇵 日本全动态",
    "🎯 重点追踪",
    "🌐 实时检索",
    "🛰️ AI 语义检索",
    "🏷️ 实体档案",
    "💬 AI 参谋",
    "💹 全球股票投研",
    "📒 判断台账",
    "📮 订阅管理",
    "📈 推送审计",
]
module = st.radio("模块导航", MODULES, horizontal=True, key="main_module", label_visibility="collapsed")

# ================= 模块：全球热点新闻 =================
if module == "🔥 全球热点新闻":
    st.subheader("🔥 全球热点新闻（每日最新 + 热度排序 + AI速览）")
    st.caption("自动聚合 7 类全球热点（冲突安全/大国博弈/台海南海/中东/俄乌/全球经济/AI科技），中英文来源合并、事件聚类去重并按热度排序。")

    c1, c2 = st.columns([1, 1])
    with c1:
        if st.button("🔄 立即刷新全球热点", type="primary", width="stretch", key="btn_refresh_hot"):
            with st.spinner("正在抓取全球热点并合并去重..."):
                hot_items = fetch_hot_news(force=True)
    with c2:
        st.caption("缓存 10 分钟；点击刷新可强制重新抓取。")

    hot_items = fetch_hot_news(force=False)
    if not hot_items:
        st.info("暂未抓取到全球热点新闻，请点击上方刷新。")
    else:
        # 时间与分类筛选
        f1, f2, f3 = st.columns([1, 1, 1])
        with f1:
            hot_time = st.selectbox("时间范围", ["今日", "近3天", "近7天", "全部"], index=1, key="hot_time_filter")
        with f2:
            cats = ["全部"] + [x[0] for x in HOT_QUERIES]
            hot_cat = st.selectbox("热点分类", cats, index=0, key="hot_cat_filter")
        with f3:
            only_multi = st.checkbox("只看多源合并热点", key="hot_multi_filter")

        now = datetime.now()
        filtered_hot = []
        for it in hot_items:
            if hot_cat != "全部" and str(it.get("_hot_category") or "") != hot_cat:
                continue
            if only_multi and int(it.get("_cluster_size") or 1) <= 1:
                continue
            if hot_time != "全部":
                days = {"今日": 1, "近3天": 3, "近7天": 7}[hot_time]
                t = safe_time(it)
                if t and (now - t.replace(tzinfo=None)).total_seconds() > days * 86400:
                    continue
            filtered_hot.append(it)

        filtered_hot.sort(key=lambda x: (x.get("_hot_score", 0), safe_time(x).timestamp() if safe_time(x) else 0), reverse=True)

        h1, h2, h3, h4 = st.columns(4)
        h1.metric("当前热点数", len(filtered_hot))
        h2.metric("多源合并热点", sum(1 for x in filtered_hot if int(x.get("_cluster_size") or 1) > 1))
        h3.metric("高热度(≥80)", sum(1 for x in filtered_hot if int(x.get("_hot_score") or 0) >= 80))
        h4.metric("覆盖分类", len({str(x.get("_hot_category") or "") for x in filtered_hot if x.get("_hot_category")}))

        if not filtered_hot:
            st.warning("当前筛选条件下暂无热点新闻。")
        else:
            # 紧凑列表
            st.markdown("#### 📋 热点小条目总览（按热度排序，点下方选择器看详情）")
            compact = []
            hot_map = {}
            for idx, it in enumerate(filtered_hot[:80], 1):
                uid = item_uid(it)
                hot_map[uid] = it
                title = str(it.get("title_zh") or it.get("title") or "无标题")
                compact.append({
                    "序号": idx,
                    "热度": int(it.get("_hot_score") or 0),
                    "分类": str(it.get("_hot_category") or ""),
                    "标题": title[:55],
                    "来源": str(it.get("source") or ""),
                    "时间": str(it.get("published_at") or it.get("seendate") or "")[:16],
                    "合并源": int(it.get("_cluster_size") or 1),
                })
            st.dataframe(pd.DataFrame(compact), use_container_width=True, hide_index=True)

            # 点选一条看详情
            st.markdown("#### 👇 点选一条热点，查看详情 / AI快速研判")
            opt_ids = list(hot_map.keys())
            def fmt_hot(uid):
                it = hot_map.get(uid, {})
                return f"[{int(it.get('_hot_score') or 0)}分] [{it.get('_hot_category','')}] {str(it.get('title_zh') or it.get('title') or '')[:60]} | {it.get('source','')}"

            if st.session_state.get("hot_selected_id") not in opt_ids:
                st.session_state["hot_selected_id"] = opt_ids[0]
            sel_id = st.selectbox(
                "选择热点条目",
                options=opt_ids,
                index=opt_ids.index(st.session_state["hot_selected_id"]) if st.session_state.get("hot_selected_id") in opt_ids else 0,
                format_func=fmt_hot,
                key="hot_selected_box",
            )
            st.session_state["hot_selected_id"] = sel_id
            it = hot_map.get(sel_id, {})
            uid = sel_id
            ak = f"assess_{uid}"

            with st.container(border=True):
                title = str(it.get("title_zh") or it.get("title") or "无标题")
                size = int(it.get("_cluster_size") or 1)
                tag = f"（合并 {size} 源）" if size > 1 else ""
                st.markdown(f"### 🔥 {title}{tag}")
                raw_title = str(it.get("title") or "").strip()
                if raw_title and raw_title != title:
                    st.caption(f"原文：{raw_title}")
                src = str(it.get("source") or "")
                pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
                cat = str(it.get("_hot_category") or "")
                score = int(it.get("_hot_score") or 0)
                badges = (
                    f'<span class="badge badge-hot">热度 {score}</span>'
                    f'<span class="badge badge-mid">{html.escape(cat)}</span>'
                    f'<span class="badge badge-low">来源：{html.escape(src)}</span>'
                    f'<span class="badge badge-low">🕒 {html.escape(pub or "未知")}</span>'
                )
                st.markdown(badges, unsafe_allow_html=True)
                if it.get("summary"):
                    st.info(f"🤖 **摘要：** {it['summary']}")
                srcs = it.get("_cluster_sources") or []
                if size > 1 and srcs:
                    st.markdown(f"<div class='hot-box'>🧩 <b>多源合并：</b>{html.escape('、'.join(srcs[:6]))}</div>", unsafe_allow_html=True)

                c1, c2, c3 = st.columns([1.2, 1.2, 1])
                url = str(it.get("url") or "")
                with c1:
                    if url:
                        st.link_button("🔗 查看原文", url, width="stretch")
                with c2:
                    if st.button("🧠 AI快速研判", key=f"hot_ai_{uid}", width="stretch", type="primary") and consume_llm():
                        with st.spinner("正在生成快速研判..."):
                            try:
                                txt, _ = core.fetch_article_content_with_cache(url, raw_title or title)
                            except Exception:
                                txt = ""
                            st.session_state[ak] = run_smart_assessment(it, txt or it.get("summary", ""), force_mil=is_mil(it))
                with c3:
                    if not READONLY and st.button("📱 推送到微信", key=f"hot_push_{uid}", width="stretch"):
                        res = direct_wecom_send(f"### 🔥 全球热点\n> **{title}**\n> {str(it.get('summary',''))[:160]}\n> 热度：{score}｜分类：{cat}｜来源：{src}\n[原文]({url})")
                        st.success("已推送") if res == "success" else st.error(f"推送失败：{res}")

                if ak in st.session_state:
                    with st.container(border=True):
                        st.markdown("### 🧠 AI快速研判")
                        st.markdown(st.session_state[ak])
                        render_conf(st.session_state[ak])
                        if not READONLY and st.button("📌 存入判断台账", key=f"hot_ledger_{uid}", width="stretch"):
                            try:
                                ok = core.save_assessment_to_ledger(it, st.session_state[ak])
                            except Exception:
                                ok = False
                            st.success("✅ 已存入台账" if ok else "❌ 保存失败")

            # 今日全球热点速览
            with st.container(border=True):
                st.markdown("### 🌍 今日全球热点速览报告")
                r1, r2 = st.columns([2, 1])
                with r1:
                    if st.button("🧠 生成今日全球热点速览", type="primary", width="stretch", key="btn_gen_hot_report") and consume_llm():
                        with st.spinner("正在生成今日全球热点速览..."):
                            st.session_state["hot_summary_report"] = generate_hot_summary_report(filtered_hot)
                with r2:
                    st.caption("基于当前筛选后的热点生成")
                rep = st.session_state.get("hot_summary_report")
                if rep:
                    st.download_button(
                        "📥 下载热点速览 Markdown",
                        rep,
                        f"global_hot_{datetime.now().strftime('%Y%m%d')}.md",
                        width="stretch",
                        key="dl_hot_report",
                    )
                    st.markdown(rep)

# ================= 模块：情报大屏 =================
elif module == "📊 情报大屏":
    with st.container(border=True):
        st.subheader("📈 全球情报分析大屏")
        try:
            filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)
        except Exception:
            filtered = all_data
        if filtered:
            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("筛选情报数", len(filtered))
            c2.metric("总库情报数", len(all_data))
            c3.metric("涉及信源", len({str(x.get("source", "")) for x in filtered if x.get("source")}))
            c4.metric("对外政治信号", sum(1 for x in filtered if is_foreign_signal(x)))
            c5.metric("装备调动情报", sum(1 for x in filtered if is_mil(x)))
            dates = [safe_time(it).date() for it in filtered if safe_time(it)]
            if dates:
                tdf = pd.DataFrame({"date": dates}).groupby("date").size().reset_index(name="数量").sort_values("date")
                st.plotly_chart(px.area(tdf, x="date", y="数量", title="情报趋势变化"), width="stretch")
        else:
            st.info("暂无符合筛选条件的数据。")
    with st.container(border=True):
        st.subheader("🗺️ 全球航母/舰艇/导弹/战机位置与下一步预测地图")
        mil_items = [it for it in all_data if is_mil(it)][:30]
        if not mil_items:
            st.info("暂无装备调动情报。")
        else:
            details = [extract_mil(it) for it in mil_items]
            e1, e2, e3, e4 = st.columns(4)
            e1.metric("装备调动情报", len(mil_items))
            e2.metric("航母/舰艇", sum(1 for d in details if d["equip_type"] in ["航母", "驱逐舰", "舰艇"]))
            e3.metric("导弹/战机", sum(1 for d in details if d["equip_type"] in ["导弹", "战机"]))
            e4.metric("下一步预测", sum(1 for d in details if d["next_move"] and "待智能研判" not in d["next_move"]))
            map_rows = [d for d in details if d.get("lat") is not None and d.get("lon") is not None]
            if map_rows:
                df_map = pd.DataFrame(map_rows)
                fig = px.scatter_geo(df_map, lat="lat", lon="lon", text="model", hover_name="title", hover_data={"equip_type": True, "location": True, "next_move": True, "target": True, "lat": False, "lon": False}, color="equip_type", projection="natural earth")
                fig.update_traces(marker=dict(size=13, line=dict(width=1.2, color="#ffffff")), textposition="top center")
                fig.update_layout(height=500, margin=dict(l=0, r=0, t=30, b=0), title="全球具体装备型号与当前位置分布")
                st.plotly_chart(fig, width="stretch", key=f"dash_mil_map_{safe_key(str([d['model'] for d in map_rows[:5]]))}")
            st.markdown("#### 🎯 下一步动向预测与针对目标研判")
            for d in details[:10]:
                st.markdown(f"- **{d['equip_type']} | {d['model']}**（{d['location']}）：下一步 **{d['next_move']}**；目标：{d['target']}")

# ================= 模块：全球情报分析 =================
elif module == "📈 全球情报分析":
    st.subheader("📈 全球情报分析（全球对外政治信号与AI研判）")
    try:
        filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)
    except Exception:
        filtered = all_data
    signal_items = [it for it in filtered if is_foreign_signal(it)]
    if not signal_items:
        st.info("当前筛选条件下暂无全球对外政治信号。")
    else:
        profiles = [signal_profile(it) for it in signal_items]
        actor_c, type_c, tone_c = {}, {}, {}
        for p in profiles:
            if p["actors"]:
                actor_c[p["actors"][0]] = actor_c.get(p["actors"][0], 0) + 1
            for t in p["sig_types"][:2]:
                type_c[t] = type_c.get(t, 0) + 1
            tone_c[p["tone"]] = tone_c.get(p["tone"], 0) + 1
        hard = sum(v for k, v in tone_c.items() if "强硬" in k)
        soft = sum(v for k, v in tone_c.items() if "缓和" in k)
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("对外政治信号", len(signal_items))
        c2.metric("涉及主体", len(actor_c))
        c3.metric("高优先信号", sum(1 for p in profiles if p["importance"] == "高"))
        c4.metric("强硬/对抗", hard)
        c5.metric("缓和/接触", soft)
        st.info(f"📌 **结构化信号速览：** 第一主体：{'、'.join([f'{k}({v})' for k, v in sorted(actor_c.items(), key=lambda x: -x[1])[:6]])}；主要类型：{'、'.join([f'{k}({v})' for k, v in sorted(type_c.items(), key=lambda x: -x[1])[:5]])}；强硬/对抗 {hard} 条，缓和/接触 {soft} 条。")

        with st.container(border=True):
            st.markdown("### 🧭 全球对外政治信号 AI 综合内参")
            scope = st.radio("分析视角", ["🌍 全球对外政治信号总览", "🏛️ 大国战略与外交信号", "🌏 区域热点与阵营动向"], horizontal=True, key="global_analysis_scope")
            region_focus, power_focus = "全部区域热点", "全部主要大国"
            if "区域" in scope:
                region_focus = st.selectbox("热点区域细分", ["全部区域热点", "俄乌与欧洲", "中东与红海", "印太与台海南海", "美洲与非洲拉美"], key="signal_region_focus")
            elif "大国" in scope:
                power_focus = st.selectbox("大国范围细分", ["全部主要大国", "美中俄欧核心大国", "日英法德印及其他大国"], key="signal_power_focus")
            scope_key = {"🌍 全球对外政治信号总览": "overview", "🏛️ 大国战略与外交信号": "powers", "🌏 区域热点与阵营动向": "regions"}[scope]
            sub_focus = power_focus if scope_key == "powers" else (region_focus if scope_key == "regions" else "全量")
            sub_key = safe_key(sub_focus)
            report_key = f"global_signal_report_{scope_key}_{sub_key}"
            scoped = filter_signals(signal_items, scope, region_focus, power_focus)
            if not scoped:
                st.warning("当前视角/细分下暂无匹配信号。")
            else:
                c1, c2 = st.columns(2)
                with c1:
                    if st.button(f"🧠 生成/更新「{scope} - {sub_focus}」AI分析判断", type="primary", width="stretch", key=f"btn_gen_global_report_{scope_key}_{sub_key}") and consume_llm():
                        with st.spinner("正在生成..."):
                            if scope_key == "overview":
                                ai_src = [enrich_signal(it, "[视角:总览]") for it in scoped[:60]]
                                desc = "全球对外政治信号总览"
                            elif scope_key == "powers":
                                ai_src = [enrich_signal(it, f"[视角:大国:{power_focus}]") for it in scoped[:60]]
                                desc = f"大国战略与外交信号专题（{power_focus}）"
                            else:
                                ai_src = [enrich_signal(it, f"[视角:区域:{region_focus}]") for it in scoped[:60]]
                                desc = f"区域热点与阵营动向专题（{region_focus}）"
                            try:
                                st.session_state[report_key] = core.generate_deep_daily_report(ai_src, desc)
                            except Exception as e:
                                st.error(f"内参生成失败：{e}")
                with c2:
                    if not READONLY and st.session_state.get(report_key) and st.button("📥 保存历史库", width="stretch", key=f"btn_save_global_report_{scope_key}_{sub_key}"):
                        try:
                            core.save_deep_report_to_history(st.session_state[report_key], f"{scope}-{sub_focus}")
                            st.success("已保存")
                            st.rerun()
                        except Exception as e:
                            st.error(f"保存失败：{e}")
                rep = st.session_state.get(report_key)
                if rep:
                    try:
                        st.download_button("📥 Markdown", core.make_brief_markdown(f"全球政治信号分析-{scope}", scoped, rep), f"global_political_signals_{scope_key}.md", width="stretch", key=f"dl_md_global_report_{scope_key}_{sub_key}")
                        st.download_button("📄 Word", core.make_docx_bytes(f"全球政治信号分析-{scope}", scoped, rep), f"global_political_signals_{scope_key}.docx", width="stretch", key=f"dl_docx_global_report_{scope_key}_{sub_key}")
                    except Exception:
                        pass
                    render_formal(scoped[:30], f"全球政治信号分析-{scope}", rep, key_prefix=f"global_report_formal_{scope_key}_{sub_key}")
                    st.markdown(rep)
                    render_conf(rep)
                else:
                    st.caption("当前视角尚未生成专属内参，点击上方按钮生成。")
        with st.container(border=True):
            st.markdown("### 📋 全部全球对外政治信号（总清单）")
            render_paged(signal_items, "global_signals", export_title="全球对外政治信号清单", dedup=True)

# ================= 模块：装备与调动 =================
elif module == "🛳️ 装备与调动":
    st.subheader("🛳️ 全球装备当前位置与调度研判")
    if st.button("🔄 立即抓取全球军事装备与调动最新情报", type="primary", width="stretch", key="btn_fetch_mil"):
        with st.spinner("抓取中..."):
            try:
                st.session_state["mil_live"] = [it for it in core.fetch_military_equipment_news() if is_mil(it)]
            except Exception as e:
                st.error(f"抓取失败：{e}")
    try:
        filtered_all = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)
    except Exception:
        filtered_all = all_data
    live_items = [it for it in (st.session_state.get("mil_live") or []) if is_mil(it)]
    db_mil = [it for it in filtered_all if is_mil(it)]
    active = live_items or db_mil
    if active:
        clean_items = active[:30]
        details = [extract_mil(it) for it in clean_items]
        map_rows = [d for d in details if d.get("lat") is not None and d.get("lon") is not None]
        if map_rows:
            df = pd.DataFrame(map_rows)
            type_colors = {"航母": "#dc2626", "驱逐舰": "#2563eb", "舰艇": "#0ea5e9", "潜艇": "#7c3aed", "战机": "#f59e0b", "导弹": "#db2777", "部队调动": "#059669", "装备调动": "#64748b"}
            fig = px.scatter_geo(df, lat="lat", lon="lon", text="model", hover_name="title", hover_data={"equip_type": True, "model": True, "location": True, "next_move": True, "target": True, "lat": False, "lon": False}, color="equip_type", color_discrete_map=type_colors, projection="natural earth")
            fig.update_traces(marker=dict(size=14, line=dict(width=1.5, color="#ffffff")), textposition="top center")
            fig.update_layout(height=540, margin=dict(l=0, r=0, t=36, b=0), title=dict(text="全球具体装备型号与当前位置分布（悬停查看下一步去向与目标）"))
            st.plotly_chart(fig, width="stretch", key=f"mil_map_{safe_key(str([r['model'] for r in map_rows[:5]]))}")
        else:
            st.info("尚未解析出具体海域/基地坐标。")
        st.markdown("#### 📋 装备具体位置与动向清单")
        for d in details:
            raw_it, url = d["raw"], str(d["raw"].get("url") or "")
            k = safe_key(f"mil|{item_uid(raw_it)}")
            ak = f"assess_mil_{k}"
            with st.container(border=True):
                st.markdown(f'<div class="mil-card-title">🛳️ {html.escape(d["model"])} <span class="badge badge-mid">{html.escape(d["equip_type"])}</span><span class="badge badge-low">📍 {html.escape(d["location"])}</span></div>', unsafe_allow_html=True)
                st.markdown(f'<div class="mil-card-line">🧭 <b>下一步去向：</b>{html.escape(d["next_move"])} &nbsp;|&nbsp; 🎯 <b>针对目标：</b>{html.escape(d["target"])}</div>', unsafe_allow_html=True)
                a_short = d["analysis"].replace("\n", " ").strip()
                st.markdown(f'<div class="mil-card-sub">📝 <b>分析判断：</b>{html.escape(a_short[:160] + ("…" if len(a_short) > 160 else ""))}</div>', unsafe_allow_html=True)
                c1, c2, c3 = st.columns([1.2, 1, 1])
                with c1:
                    if url:
                        st.link_button("🔗 原文", url, width="stretch")
                with c2:
                    if st.button("🧠 补充研判", key=f"btn_mil_a_{k}", width="stretch") and consume_llm():
                        with st.spinner("正在生成装备调度研判..."):
                            rt = str(raw_it.get("title") or d["title"])
                            try:
                                txt, _ = core.fetch_article_content_with_cache(url, rt)
                            except Exception:
                                txt = ""
                            st.session_state[ak] = run_smart_assessment(raw_it, txt or d["analysis"], force_mil=True)
                with c3:
                    with st.expander("查看完整判断", expanded=False):
                        st.markdown(d["analysis"])
                        st.caption(f"时间：{d['time'] or '未知'} | 来源：{d['source'] or '未知'} | 原标题：{d['title']}")
                if ak in st.session_state:
                    with st.container(border=True):
                        st.markdown(st.session_state[ak])
                        render_conf(st.session_state[ak])
        with st.container(border=True):
            st.markdown("### 🧭 全球装备当前位置与调度深度内参")
            mc1, mc2 = st.columns(2)
            with mc1:
                if st.button("🧠 生成/更新装备调度深度内参", type="primary", width="stretch", key="btn_gen_mil_report") and consume_llm():
                    with st.spinner("正在生成..."):
                        try:
                            st.session_state["mil_deep_report"] = core.generate_deep_daily_report(clean_items, "全球装备当前位置、下一步去向、针对目标与准确分析判断")
                        except Exception as e:
                            st.error(f"生成失败：{e}")
            with mc2:
                if not READONLY and st.session_state.get("mil_deep_report") and st.button("📥 保存历史库", width="stretch", key="btn_save_mil_report"):
                    try:
                        core.save_deep_report_to_history(st.session_state["mil_deep_report"], "装备当前位置与调度研判")
                        st.success("已保存")
                        st.rerun()
                    except Exception as e:
                        st.error(f"保存失败：{e}")
            mrep = st.session_state.get("mil_deep_report")
            if mrep:
                render_formal(clean_items[:30], "全球装备当前位置与调度深度内参", mrep, key_prefix="mil_report_formal")
                st.markdown(mrep)
                render_conf(mrep)
    if live_items:
        render_paged(live_items, "mil_live", export_title="全球装备与调动实时简报", force_mil=True, dedup=False)
    elif db_mil:
        render_paged(db_mil, "mil_db", export_title="全球军事装备与调动简报", force_mil=True, dedup=False)
    else:
        st.info("暂无装备调动情报。")

# ================= 模块：日本全动态 =================
elif module == "🇯🇵 日本全动态":
    st.subheader("🇯🇵 日本全动态（六大板块）")
    jp_db = [it for it in all_data if it.get("region_tag") == "日本" or it.get("topic_tag") == "日本动态"]
    if st.button("🔄 一键抓取日本六大板块", type="primary", width="stretch", key="btn_fetch_jp_all"):
        with st.spinner("抓取日本六大板块..."):
            try:
                st.session_state["jp_all"] = core.fetch_japan_comprehensive()
            except Exception as e:
                st.error(f"抓取失败：{e}")
    if st.session_state.get("jp_all"):
        with st.container(border=True):
            st.markdown("**📚 最近抓取日本全动态汇总**")
            render_paged(st.session_state["jp_all"], "jp_all_summary", export_title="日本全动态汇总")
    try:
        sections = core.JAPAN_SECTIONS or {}
    except Exception:
        sections = {}
    if sections:
        sec_names = list(sections.keys())
        sel_sec = st.radio("选择板块", sec_names, horizontal=True, key="jp_section_radio", label_visibility="collapsed")
        sec_key = f"jp_{safe_key(sel_sec)}"
        if st.button(f"🔄 抓取 {sel_sec}", key=f"btn_jp_{safe_key(sel_sec)}", width="stretch"):
            try:
                st.session_state[sec_key] = core.fetch_japan_section(sel_sec)
            except Exception as e:
                st.error(f"抓取失败：{e}")
        if sec_key in st.session_state:
            render_paged(st.session_state[sec_key], sec_key, export_title=f"{sel_sec} 简报")
        elif jp_db:
            render_paged(jp_db, f"jp_db_{safe_key(sel_sec)}", export_title="日本库内动态")
    elif jp_db:
        render_paged(jp_db, "jp_db_all", export_title="日本库内动态")

# ================= 模块：重点追踪 =================
elif module == "🎯 重点追踪":
    st.subheader("🎯 重点人物与议题追踪")
    st.caption("军事装备调动见「🛳️ 装备与调动」；股票投研见「💹 全球股票投研」。")
    targets = [
        ("🇺🇸 美国总统/白宫", '"US President" OR "Donald Trump" OR "White House"', False),
        ("🇷🇺 普京/俄罗斯", '"Vladimir Putin" OR Kremlin', False),
        ("🇺🇸 黄仁勋/Nvidia", '"Jensen Huang" OR "Nvidia CEO"', False),
        ("🚀 马斯克/SpaceX", '"Elon Musk" OR Tesla OR SpaceX', False),
        ("🇪🇺 欧盟动态", '(EU OR "European Union") AND (policy OR summit OR regulation)', False),
        ("💻 AI算力/半导体", '"AI computing" OR "AI chips" OR semiconductor OR "artificial intelligence"', False),
        ("🇨🇳 国内政策与宏观", "中国 政策 OR 国务院 OR 经济 OR 宏观", True),
        ("🇨🇳 国防与军事", "中国 国防部 OR 解放军 OR 军事演练 OR 台海", True),
        ("🇨🇳 科技与产业", "中国 科技 OR 芯片 OR 半导体 OR 人工智能 OR 算力 OR 产业", True),
    ]
    for title, q, is_cn in targets:
        tk = f"tr_{safe_key(title)}"
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            with c1:
                st.subheader(title)
            with c2:
                if st.button("🔄 抓取", key=f"btn_{tk}", width="stretch"):
                    try:
                        st.session_state[tk] = core.fetch_google_rss(q, is_cn, 8)
                    except Exception as e:
                        st.error(f"抓取失败：{e}")
            if tk in st.session_state:
                render_paged(st.session_state[tk], tk, export_title=title)

# ================= 模块：实时检索 =================
elif module == "🌐 实时检索":
    st.subheader("🌐 实时检索")
    q = st.text_input("关键词", key="live_query")
    if st.button("🚀 抓取", type="primary", width="stretch", key="btn_fetch_live"):
        try:
            st.session_state["live_res"] = core.fetch_google_rss(q, True, 12) or core.fetch_google_rss(q, False, 12)
        except Exception as e:
            st.error(f"抓取失败：{e}")
    if st.session_state.get("live_res"):
        render_paged(st.session_state["live_res"], "live", export_title="实时检索简报")

# ================= 模块：AI 语义检索 =================
elif module == "🛰️ AI 语义检索":
    st.subheader("🛰️ AI 混合检索")
    q = st.text_input("输入检索词", key="sem_query", placeholder="例如：航母位置、导弹部署、台海战机")
    if st.button("🚀 搜索", type="primary", key="btn_sem_search") and q.strip():
        try:
            res, fb = core.hybrid_search(q)
            if fb:
                st.warning(fb)
            st.session_state["sem_res"] = res
        except Exception as e:
            st.error(f"检索失败：{e}")
    if st.session_state.get("sem_res"):
        render_paged(st.session_state["sem_res"], "sem", show_sim=True, export_title="语义检索简报")

# ================= 模块：实体档案 =================
elif module == "🏷️ 实体档案":
    st.subheader("🏷️ 实体档案")
    q = st.text_input("实体名称", key="entity_query")
    if q.strip():
        ql = q.lower()
        matched = []
        for it in all_data:
            if ql in str(it.get("title", "")).lower() or ql in str(it.get("title_zh", "")).lower():
                matched.append(it)
                continue
            try:
                ents = core.parse_entities(it.get("entities"))
            except Exception:
                ents = []
            if any(ql in str(e.get("text", "")).lower() for e in ents):
                matched.append(it)
        if matched:
            render_paged(matched, "entity", export_title=f"{q} 实体档案")
        else:
            st.warning("未找到相关情报。")

# ================= 模块：AI 参谋 =================
elif module == "💬 AI 参谋":
    st.subheader("💬 AI 情报参谋")
    if "messages" not in st.session_state:
        st.session_state.messages = []
    quick = ["今日全球核心风险是什么？", "全球热点新闻速览", "全球股票走势与投资建议？", "全球政治/外交信号有哪些？", "全球航母/导弹最新动向？"]
    for i, (qc, text) in enumerate(zip(st.columns(len(quick)), quick)):
        with qc:
            if st.button(text, key=f"quick_q_{i}", width="stretch"):
                st.session_state["assistant_prompt_to_run"] = text
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
    prompt = st.chat_input("输入问题...") or st.session_state.pop("assistant_prompt_to_run", None)
    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            try:
                res = core.rag_answer(prompt, st.session_state.messages[:-1])
                answer = res.get("answer", "")
            except Exception as e:
                answer = f"AI 参谋暂时不可用：{e}"
            st.markdown(answer)
        st.session_state.messages.append({"role": "assistant", "content": answer})

# ================= 模块：全球股票投研 =================
elif module == "💹 全球股票投研":
    st.subheader("💹 全球股票投研")
    stock_items = [
        it for it in all_data
        if re.search(r"股票|股市|美股|A股|港股|欧股|日股|标普|纳斯达克|道指|美联储|降息|加息|财报|关税|market|stocks|S&P|Nasdaq|Fed", str(it.get("title", "")) + " " + str(it.get("title_zh", "")), re.I)
    ][:25]
    if st.button("🔄 抓取全球股票资讯", type="primary", width="stretch", key="btn_fetch_stock_news"):
        try:
            q_stock = 'global stocks OR "S&P 500" OR Nasdaq OR "Federal Reserve" OR "interest rate" OR tariffs OR earnings'
            st.session_state["stock_news_fetched"] = core.fetch_google_rss(q_stock, False, 12) or core.fetch_google_rss(q_stock, True, 12)
        except Exception as e:
            st.error(f"抓取失败：{e}")
    active_stock_items = st.session_state.get("stock_news_fetched") or stock_items
    with st.container(border=True):
        selected_keys = st.multiselect("选择标的", list(STOCK_SYMBOLS.keys()), default=["标普500 (^GSPC)", "纳斯达克 (^IXIC)", "上证指数 (000001.SS)", "英伟达 (NVDA)", "特斯拉 (TSLA)"], key="stock_chart_symbols")
        period = st.selectbox("时间区间", ["1mo", "3mo", "6mo", "1y", "2y"], index=2, key="stock_chart_period")
        technical_summary = ""
        if selected_keys:
            rows_table, chart_frames, real_texts = [], [], []
            for key in selected_keys:
                df, src, is_real = fetch_stock_history(key, period)
                m = compute_stock_metrics(df)
                if not m:
                    continue
                d = m["df"].copy()
                d["标的"] = key
                chart_frames.append(d)
                rows_table.append({"标的": key, "数据源": src, "最新价": round(m["latest"], 2), "日涨跌%": round(m["day_pct"], 2), "区间涨跌%": round(m["period_pct"], 2), "MA5": round(m["ma5"], 2), "MA20": round(m["ma20"], 2), "RSI14": round(m["rsi"], 1), "MACD": m["macd_state"], "信号": m["signal"], "真实数据": is_real})
                if is_real:
                    real_texts.append(f"{key}：最新 {m['latest']:.2f}，日涨跌 {m['day_pct']:.2f}%，区间 {m['period_pct']:.2f}%，MA5 {m['ma5']:.2f}/MA20 {m['ma20']:.2f}/MA60 {m['ma60']:.2f}，{m['ma_trend']}；RSI14 {m['rsi']:.1f}({m['rsi_state']})；MACD {m['macd_state']}；信号 {m['signal']}。")
            if rows_table:
                metrics_df = pd.DataFrame(rows_table)
                st.dataframe(metrics_df, width="stretch", hide_index=True)
                technical_summary = "\n".join(real_texts)
                if not any(r["真实数据"] for r in rows_table):
                    st.error("⚠️ 当前全部为模拟兜底行情，禁止用于正式投研结论。")
                if len(chart_frames) == 1:
                    d = chart_frames[0]
                    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.04, row_heights=[0.58, 0.18, 0.24], subplot_titles=(f"{selected_keys[0]} K线+均线", "成交量", "RSI(14)"))
                    fig.add_trace(go.Candlestick(x=d["date"], open=d["open"], high=d["high"], low=d["low"], close=d["close"], name="K线"), row=1, col=1)
                    for ma_col, color in [("MA5", "#f59e0b"), ("MA20", "#2563eb"), ("MA60", "#7c3aed")]:
                        fig.add_trace(go.Scatter(x=d["date"], y=d[ma_col], mode="lines", name=ma_col, line=dict(width=1.2, color=color)), row=1, col=1)
                    fig.add_trace(go.Bar(x=d["date"], y=d["volume"], name="成交量"), row=2, col=1)
                    fig.add_trace(go.Scatter(x=d["date"], y=d["RSI14"], mode="lines", name="RSI14"), row=3, col=1)
                    fig.update_layout(height=720, margin=dict(l=0, r=0, t=40, b=0), xaxis_rangeslider_visible=False)
                    st.plotly_chart(fig, width="stretch", key=f"stock_kline_{safe_key(selected_keys[0] + period)}")
                else:
                    fig = go.Figure()
                    for d in chart_frames:
                        base = float(d["close"].iloc[0]) or 1.0
                        fig.add_trace(go.Scatter(x=d["date"], y=(d["close"] / base - 1) * 100, mode="lines", name=d["标的"].iloc[0]))
                    fig.update_layout(height=520, margin=dict(l=0, r=0, t=40, b=0), title="多标的归一化收益对比")
                    st.plotly_chart(fig, width="stretch", key=f"stock_compare_{safe_key('|'.join(sorted(selected_keys)) + period)}")
    with st.container(border=True):
        st.markdown("### 🧠 机构级 AI 全球股票投研报告")
        if st.button("🧠 生成/更新专业全球股票投研报告", type="primary", width="stretch", key="btn_gen_global_stock_advice") and consume_llm():
            if not technical_summary.strip():
                st.session_state["global_stock_advice"] = "⚠️ 当前没有真实行情数据，已拒绝生成正式投研报告。"
            else:
                with st.spinner("正在生成..."):
                    st.session_state["global_stock_advice"] = run_global_stock_analysis(active_stock_items, technical_summary)
        advice = st.session_state.get("global_stock_advice")
        if advice:
            st.markdown(advice)
            render_conf(advice)

# ================= 模块：判断台账（紧凑小条 + 点选看具体分析） =================
elif module == "📒 判断台账":
    st.subheader("📒 判断台账与回测")
    try:
        ledger_rows = list(core.fetch_ledger(200) or [])
    except Exception:
        ledger_rows = []
    due_ids = {str(r.get("id")) for r in (due_rows or []) if r.get("id")}
    known_ids = {str(r.get("id")) for r in ledger_rows if r.get("id")}
    for dr in (due_rows or []):
        if str(dr.get("id")) not in known_ids:
            ledger_rows.insert(0, dr)
            known_ids.add(str(dr.get("id")))

    if not ledger_rows:
        st.info("暂无判断台账。")
    else:
        def is_row_due(r):
            return str(r.get("id")) in due_ids

        def is_row_done(r):
            return str(r.get("status", "待验证")) in ("已验证", "证伪", "部分正确", "已处理")

        due_cnt = sum(1 for r in ledger_rows if is_row_due(r))
        pending_rows_cnt = sum(1 for r in ledger_rows if not is_row_done(r))
        done_cnt = len(ledger_rows) - pending_rows_cnt

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("台账总数", len(ledger_rows))
        c2.metric("🔴 已到期", due_cnt)
        c3.metric("⏳ 待验证", pending_rows_cnt)
        c4.metric("✅ 已验证/已处理", done_cnt)

        if due_cnt > 0:
            st.error(f"🔔 当前有 **{due_cnt}** 条判断台账已到期，默认筛选到期项并置顶显示。")

        ctrl1, ctrl2 = st.columns([2, 2])
        with ctrl1:
            if "ledger_view" not in st.session_state:
                st.session_state["ledger_view"] = "due" if due_cnt > 0 else "all"
            ledger_view = st.radio(
                "台账视图",
                options=["due", "pending", "done", "all"],
                key="ledger_view",
                horizontal=True,
                format_func=lambda x: {
                    "due": f"🔔 仅看已到期 ({due_cnt})",
                    "pending": f"⏳ 全部待验证 ({pending_rows_cnt})",
                    "done": f"✅ 已验证/已处理 ({done_cnt})",
                    "all": f"🗂️ 全部台账 ({len(ledger_rows)})",
                }[x],
            )
        with ctrl2:
            ledger_kw = st.text_input("🔍 搜索标题/研判内容", key="ledger_search", placeholder="输入关键词快速找到某一条")

        filtered_rows = []
        for r in ledger_rows:
            if ledger_view == "due" and not is_row_due(r):
                continue
            if ledger_view == "pending" and is_row_done(r):
                continue
            if ledger_view == "done" and not is_row_done(r):
                continue
            if ledger_kw.strip():
                kw = ledger_kw.strip().lower()
                hay = f"{r.get('title','')} {r.get('assessment','')} {r.get('verification_hint','')}".lower()
                if kw not in hay:
                    continue
            filtered_rows.append(r)

        def row_sort(r):
            due_flag = 1 if is_row_due(r) else 0
            t_str = str(r.get("updated_at") or r.get("created_at") or r.get("due_at") or r.get("next_check_at") or "")
            return (due_flag, t_str)

        filtered_rows.sort(key=row_sort, reverse=True)

        if not filtered_rows:
            if ledger_view == "due" and due_cnt == 0:
                st.success("✅ 当前没有到期台账。")
            else:
                st.info("当前筛选/搜索条件下没有台账记录。")
        else:
            st.markdown("#### 📋 台账小条目总览（点击下方选择器查看具体分析）")
            compact_list = []
            row_map = {}
            for idx, r in enumerate(filtered_rows[:80], 1):
                lid = str(r.get("id") or f"idx{idx}")
                due_flag = is_row_due(r)
                row_map[lid] = r
                compact_list.append({
                    "序号": idx,
                    "到期标记": "🔴 已到期" if due_flag else "正常",
                    "标题": str(r.get("title") or "无标题")[:45],
                    "状态": str(r.get("status") or "待验证"),
                    "置信度": str(r.get("confidence") or ""),
                    "时间窗口": str(r.get("time_window") or ""),
                    "到期/更新": str(r.get("due_at") or r.get("updated_at") or r.get("created_at") or "")[:16],
                })
            st.dataframe(pd.DataFrame(compact_list), use_container_width=True, hide_index=True)

            st.markdown("#### 👇 点选某一条，查看具体研判分析结果")
            options_ids = list(row_map.keys())

            def fmt_option(lid):
                r = row_map.get(lid, {})
                due_tag = "🔴[到期] " if is_row_due(r) else ""
                return f"{due_tag}{str(r.get('title') or '无标题')[:60]} | {r.get('status') or '待验证'} | {r.get('confidence') or ''}"

            if st.session_state.get("ledger_selected_id") not in options_ids:
                st.session_state["ledger_selected_id"] = options_ids[0]

            selected_id = st.selectbox(
                "选择台账条目",
                options=options_ids,
                index=options_ids.index(st.session_state["ledger_selected_id"]) if st.session_state.get("ledger_selected_id") in options_ids else 0,
                format_func=fmt_option,
                key="ledger_selected_box",
            )
            st.session_state["ledger_selected_id"] = selected_id

            r = row_map.get(selected_id, {})
            due_flag = is_row_due(r)
            status_val = str(r.get("status") or "待验证")
            assessment_text = str(r.get("assessment") or "").strip()
            hint_text = str(r.get("verification_hint") or "").strip()

            with st.container(border=True):
                badge_html = ""
                if due_flag:
                    badge_html += '<span class="badge badge-due">🔴 已到期</span>'
                else:
                    badge_html += f'<span class="badge badge-low">{html.escape(status_val)}</span>'
                if r.get("confidence"):
                    badge_html += f'<span class="badge badge-high">置信度：{html.escape(str(r.get("confidence")))}</span>'
                if r.get("urgency"):
                    badge_html += f'<span class="badge badge-mid">紧迫度：{html.escape(str(r.get("urgency")))}</span>'
                if r.get("time_window"):
                    badge_html += f'<span class="badge badge-low">窗口：{html.escape(str(r.get("time_window")))}</span>'

                st.markdown(f"### {r.get('title', '无标题')}")
                st.markdown(badge_html, unsafe_allow_html=True)

                meta_parts = [f"状态：{status_val}"]
                for k_label, k_field in [("到期/核验时间", "due_at"), ("下次核验", "next_check_at"), ("更新时间", "updated_at"), ("创建时间", "created_at")]:
                    if r.get(k_field):
                        meta_parts.append(f"{k_label}：{str(r.get(k_field))[:16]}")
                st.caption(" ｜ ".join(meta_parts))

                if hint_text:
                    st.markdown(f'<div class="hint-box">🧪 <b>验证建议：</b>{html.escape(hint_text)}</div>', unsafe_allow_html=True)

                st.markdown("#### 📄 具体研判分析结果")
                if assessment_text:
                    st.markdown(assessment_text)
                    render_conf(assessment_text)
                else:
                    st.warning("这条台账没有保存研判分析全文。")

                if not READONLY:
                    c1, c2, c3 = st.columns([2, 1, 1])
                    opts = ["待验证", "已验证", "证伪", "部分正确"]
                    default_idx = opts.index(status_val) if status_val in opts else 0
                    with c1:
                        new_status = st.selectbox("更新验证状态", opts, index=default_idx, key=f"ledger_st_{selected_id}")
                    with c2:
                        if st.button("💾 保存状态", key=f"ledger_save_{selected_id}", width="stretch", type="primary"):
                            try:
                                core.update_ledger_status(r.get("id"), new_status)
                                st.success("已更新状态")
                                try:
                                    load_dashboard_data.clear()
                                except Exception:
                                    pass
                                st.rerun()
                            except Exception as e:
                                st.error(f"更新失败：{e}")
                    with c3:
                        if st.button("⏰ 延后7天", key=f"ledger_snooze_{selected_id}", width="stretch"):
                            try:
                                core.snooze_ledger(r.get("id"), 7)
                                st.success("已延后 7 天")
                                try:
                                    load_dashboard_data.clear()
                                except Exception:
                                    pass
                                st.rerun()
                            except Exception as e:
                                st.error(f"延后失败：{e}")

# ================= 模块：订阅管理 =================
elif module == "📮 订阅管理":
    st.subheader("📮 订阅管理")
    if not READONLY:
        nm = st.text_input("订阅名称", key="sub_name")
        kw = st.text_input("关键词", key="sub_keywords")
        tp = st.text_input("主题标签", key="sub_topics")
        rg = st.text_input("区域标签", key="sub_regions")
        if st.button("➕ 保存订阅", type="primary", key="btn_save_sub") and nm.strip():
            try:
                core.save_subscription(nm, kw, tp, rg, 2, True, True)
                st.success("✅ 已保存")
                st.rerun()
            except Exception as e:
                st.error(f"保存失败：{e}")
    try:
        subs = core.fetch_subscriptions()
    except Exception:
        subs = []
    for s in subs:
        with st.container(border=True):
            st.markdown(f"**{s.get('name')}** | 启用：{s.get('enabled')} | 关键词：{s.get('keywords')}")

# ================= 模块：推送审计 =================
elif module == "📈 推送审计":
    st.subheader("📈 推送与系统审计")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("库内情报", len(all_data))
    c2.metric("待验证台账", pending_cnt)
    c3.metric("到期台账", len(due_rows))
    c4.metric("WECOM配置", "已配置" if os.environ.get("WECOM_WEBHOOK") else "未配置")
    if st.button("发送测试消息到企业微信", key="btn_audit_test"):
        res = direct_wecom_send("### 📈 推送审计测试\n> 指挥中心推送通道测试")
        st.success(res) if res == "success" else st.error(res)
