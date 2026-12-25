import os, re, math, time, html
from datetime import datetime
import pandas as pd
import streamlit as st

st.set_page_config(page_title="全球政军情报指挥中心", page_icon="🌍", layout="wide", initial_sidebar_state="expanded")

try:
    for k in ["SUPABASE_URL", "SUPABASE_KEY", "WECOM_WEBHOOK", "DEEPSEEK_API_KEY", "SITE_URL"]:
        if k in st.secrets:
            os.environ[k] = str(st.secrets[k]).strip()
except Exception:
    pass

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

import requests
import plotly.express as px
import plotly.graph_objects as go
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
    "llm_calls": 0, "entity_query": "航母",
    "live_query": "航母 OR 导弹 OR 战机 OR 军事部署", "sem_query": "",
    "readonly_mode": str(st.query_params.get("readonly", "")).lower() in ["1", "true", "yes"],
}.items():
    if k not in st.session_state:
        st.session_state[k] = v

READONLY = bool(st.session_state.get("readonly_mode", False))

st.markdown("""<style>
.hero-title{font-size:1.85rem;font-weight:800;color:#1E3A8A;margin-bottom:2px}
.hero-sub{color:#64748b;margin:0 0 10px;font-size:.9rem}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:.74rem;font-weight:600;margin-right:5px;margin-top:4px;border:1px solid transparent}
.badge-high{background:#fee2e2;color:#991b1b;border-color:#fca5a5}
.badge-mid{background:#fef3c7;color:#92400e;border-color:#fcd34d}
.badge-low{background:#e2e8f0;color:#475569;border-color:#cbd5e1}
.badge-due{background:#fee2e2;color:#991b1b;border-color:#ef4444;font-weight:800}
.hint-box{background:#f0fdf4;border:1px solid #bbf7d0;color:#166534;padding:8px 10px;border-radius:8px;font-size:.9em;margin-top:6px}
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
    return safe_key(f"{str(it.get('title','')).strip()}|{str(it.get('url','')).strip()}")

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

# ================= 装备识别与坐标 =================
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
    res = (it.get("topic_tag") == "军事装备与调动" and (has_valid or has_kw)) or (has_valid and has_kw) or bool(MIL_KW_RE.search(title))
    _MEM_CACHE[ck] = res
    return res

MODEL_ITEMS = [
    (r"福特号|CVN[-\s]?78", "福特号 (CVN-78)"), (r"尼米兹号|CVN[-\s]?68", "尼米兹号 (CVN-68)"),
    (r"里根号|CVN[-\s]?76", "里根号 (CVN-76)"), (r"罗斯福号|CVN[-\s]?71", "罗斯福号 (CVN-71)"),
    (r"林肯号|CVN[-\s]?72", "林肯号 (CVN-72)"), (r"华盛顿号|CVN[-\s]?73", "华盛顿号 (CVN-73)"),
    (r"卡尔[·.]?文森号|CVN[-\s]?70", "卡尔·文森号 (CVN-70)"), (r"山东舰|山东号", "山东舰"),
    (r"辽宁舰|辽宁号", "辽宁舰"), (r"福建舰|福建号", "福建舰"), (r"出云号|出云", "出云号"),
    (r"加贺号|加贺", "加贺号"), (r"伊丽莎白女王", "伊丽莎白女王号"), (r"威尔士亲王", "威尔士亲王号"),
    (r"戴高乐", "戴高乐号"), (r"阿利[·.]?伯克|伯克级|DDG[-\s]?\d+", "阿利·伯克级"),
    (r"朱姆沃尔特|DDG[-\s]?1000", "朱姆沃尔特级"), (r"055型|南昌舰|拉萨舰|鞍山舰|无锡舰|大连舰", "055型驱逐舰"),
    (r"052D|052C", "052D/C型驱逐舰"), (r"054A|054B", "054型护卫舰"), (r"摩耶级|摩耶号", "摩耶级"),
    (r"爱宕级|爱宕号", "爱宕级"), (r"金刚级|金刚号", "金刚级"), (r"最上型|最上号", "最上型"),
    (r"世宗大王", "世宗大王级"), (r"弗吉尼亚级|Virginia", "弗吉尼亚级核潜艇"), (r"俄亥俄级|Ohio", "俄亥俄级核潜艇"),
    (r"海狼级|Seawolf", "海狼级核潜艇"), (r"洛杉矶级", "洛杉矶级核潜艇"), (r"北风之神", "北风之神级核潜艇"),
    (r"亚森级", "亚森级核潜艇"), (r"基洛级", "基洛级潜艇"), (r"苍龙级", "苍龙级潜艇"), (r"大鲸级", "大鲸级潜艇"),
    (r"094型?|晋级", "094型核潜艇"), (r"093型?|商级", "093型核潜艇"), (r"F-35B?C?|F35", "F-35战机"),
    (r"F-22|F22", "F-22战机"), (r"F-15|F15", "F-15战机"), (r"F-16|F16", "F-16战机"), (r"B-52|B52", "B-52轰炸机"),
    (r"B-1B|B1B", "B-1B轰炸机"), (r"B-2|B2(?!\d)", "B-2轰炸机"), (r"F/A-18|超级大黄蜂", "F/A-18舰载机"),
    (r"EA-18G|咆哮者", "EA-18G电子战机"), (r"P-8A|海神", "P-8A巡逻机"), (r"RC-135", "RC-135侦察机"),
    (r"E-3|预警机", "E-3预警机"), (r"歼-?20|J-?20", "歼-20战机"), (r"歼-?16|J-?16", "歼-16战机"),
    (r"歼-?35|J-?35", "歼-35战机"), (r"轰-?6K|轰-?6N|H-?6", "轰-6K/N轰炸机"), (r"运-?20|Y-?20", "运-20运输机"),
    (r"苏-?57|Su-?57", "苏-57战机"), (r"苏-?35|Su-?35", "苏-35战机"), (r"苏-?34|Su-?34", "苏-34战机"),
    (r"图-?95|Tu-?95", "图-95轰炸机"), (r"图-?160|Tu-160", "图-160轰炸机"), (r"战斧|Tomahawk", "战斧导弹"),
    (r"标准-?6|SM-?6", "标准-6导弹"), (r"爱国者|PAC-?3", "爱国者PAC-3"), (r"萨德|THAAD", "萨德反导"),
    (r"堤丰|Typhon", "堤丰导弹"), (r"海马斯|HIMARS", "海马斯火箭炮"), (r"ATACMS", "ATACMS导弹"),
    (r"东风-?21D?|DF-?21", "东风-21D"), (r"东风-?26|DF-?26", "东风-26"),
    (r"东风-?17|DF-?17", "东风-17"), (r"东风-?41|DF-?41", "东风-41"),
    (r"鹰击-?21|YJ-?21", "鹰击-21"), (r"伊斯坎德尔", "伊斯坎德尔"),
    (r"匕首|Kinzhal", "匕首导弹"), (r"锆石|Zircon", "锆石导弹"), (r"民兵-?3", "民兵-3"),
]
MODEL_PATTERNS = [(re.compile(p, re.I), l) for p, l in MODEL_ITEMS]

# 仅保留海域/港口/基地/城市，不把纯国家名当作陆地中心定位
LOCATION_COORDS = {
    "南海":(14.5,114.0),"东海":(28.5,125.0),"台海":(24.5,119.5),"台湾海峡":(24.5,119.5),"西太平洋":(18.0,135.0),
    "菲律宾海":(20.0,130.0),"日本海":(40.0,135.0),"宫古海峡":(24.8,125.5),"对马海峡":(34.5,129.5),"黄海":(35.5,123.5),
    "波斯湾":(26.5,52.0),"霍尔木兹海峡":(26.6,56.5),"红海":(20.0,38.5),"亚丁湾":(12.0,47.0),"地中海":(35.0,18.0),
    "黑海":(43.0,34.0),"波罗的海":(57.0,19.0),"关岛":(13.45,144.79),"横须贺":(35.29,139.67),
    "佐世保":(33.16,129.72),"冲绳":(26.33,127.80),"嘉手纳":(26.35,127.77),"岩国":(34.14,132.24),"珍珠港":(21.35,-157.95),
    "夏威夷":(21.3,-157.8),"圣迭戈":(32.68,-117.18),"诺福克":(36.95,-76.30),"釜山":(35.10,129.04),
    "新加坡":(1.26,103.84),"迪戈加西亚":(-7.32,72.42),"海参崴":(43.1,131.9),"摩尔曼斯克":(68.97,33.08),
    "塞瓦斯托波尔":(44.6,33.5),"台湾":(23.7,121.0),
}
SORTED_LOC = sorted(LOCATION_COORDS.keys(), key=len, reverse=True)

CHOKEPOINTS = [
    ("台湾海峡", 24.5, 119.5), ("巴士海峡", 21.5, 121.0), ("宫古海峡", 24.8, 125.5),
    ("对马海峡", 34.5, 129.5), ("大隅海峡", 30.9, 130.8), ("津轻海峡", 41.5, 140.5),
    ("宗谷海峡", 45.7, 142.0), ("马六甲海峡", 2.5, 101.0), ("巽他海峡", -6.0, 105.5),
    ("龙目海峡", -8.5, 116.0), ("望加锡海峡", -0.5, 119.0), ("霍尔木兹海峡", 26.6, 56.5),
    ("曼德海峡", 12.6, 43.4), ("苏伊士运河", 30.5, 32.3), ("直布罗陀海峡", 35.9, -5.6),
    ("英吉利海峡", 50.5, 0.5), ("博斯普鲁斯海峡", 41.1, 29.0), ("刻赤海峡", 45.3, 36.5),
    ("厄勒海峡", 55.5, 12.7), ("巴拿马运河", 9.0, -79.5), ("白令海峡", 65.8, -169.0),
    ("莫桑比克海峡", -18.0, 41.0),
]

REGION_VIEWS = {
    "自动聚焦": None,
    "西太平洋/台海/南海": {"lat": [5, 40], "lon": [105, 150]},
    "中东/红海/波斯湾": {"lat": [10, 40], "lon": [30, 75]},
    "欧洲/俄乌/黑海": {"lat": [35, 65], "lon": [-10, 50]},
    "全球": {"lat": [-55, 78], "lon": [-175, 180]},
}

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
    return (raw or "位置待研判", None, None)

def extract_model(it, equip_type):
    txt = f"{it.get('title','')} {it.get('title_zh','')} {it.get('summary','')}"
    for pat, label in MODEL_PATTERNS:
        if pat.search(txt):
            return label
    m = re.search(r"([\u4e00-\u9fa5A-Za-z0-9·\-]{2,12}(?:号|级|型))", str(it.get("title_zh") or it.get("title") or ""))
    if m:
        return m.group(1).strip()
    # 不再返回整段新闻标题，避免地图文字重叠
    return f"{equip_type}（型号待研判）"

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
        "next_move": str(it.get("mil_next_move") or "").strip() or "待智能研判",
        "target": str(it.get("mil_target") or "").strip() or "待研判",
        "analysis": str(it.get("summary") or "").strip() or title_zh,
        "title": title_zh or model,
        "time": str(it.get("published_at") or it.get("seendate") or "")[:16],
        "source": str(it.get("source") or ""),
        "raw": it,
    }
    _MEM_CACHE[ck] = d
    return d

def predict_next_coord(lat, lon, next_move_text):
    if lat is None or lon is None or not next_move_text:
        return None, None
    for key in SORTED_LOC:
        if key in next_move_text:
            nlat, nlon = LOCATION_COORDS[key]
            if abs(nlat - lat) < 0.1 and abs(nlon - lon) < 0.1:
                continue
            return nlat, nlon
    return None, None

def aggregate_vessels(details):
    groups = {}
    for d in details:
        model = str(d.get("model") or "未知装备")
        key = f"{d.get('equip_type','')}|{model}"
        groups.setdefault(key, []).append(d)
    vessels = []
    for key, items in groups.items():
        def ts_of(x):
            s = str(x.get("time") or "")
            try:
                return datetime.strptime(s[:16], "%Y-%m-%d %H:%M").timestamp()
            except Exception:
                return 0
        items.sort(key=ts_of, reverse=True)
        latest = items[0]
        history = [x for x in items if x.get("lat") is not None and x.get("lon") is not None]
        history.sort(key=ts_of)
        vessels.append({
            "key": key, "model": latest.get("model"), "equip_type": latest.get("equip_type"),
            "location": latest.get("location"), "lat": latest.get("lat"), "lon": latest.get("lon"),
            "next_move": latest.get("next_move"), "target": latest.get("target"),
            "time": latest.get("time"), "source": latest.get("source"),
            "analysis": latest.get("analysis"), "history": history, "count": len(items), "latest": latest,
        })
    return vessels

def render_mil_map_panel(details, key_prefix="mil"):
    vessels = aggregate_vessels(details)
    vessels = [v for v in vessels if v.get("lat") is not None and v.get("lon") is not None]

    st.markdown("#### 🗺️ 重点船只/装备当前位置、历史轨迹与下一步预测")
    if not vessels:
        st.info("暂无可定位的重点船只/装备坐标（无具体海域/港口/基地位置的条目不再画在陆地中心）。")
        return []

    c1, c2, c3, c4 = st.columns([2, 1.2, 1.2, 1])
    with c1:
        type_options = ["航母", "驱逐舰", "舰艇", "潜艇", "战机", "导弹", "部队调动", "装备调动"]
        selected_types = st.multiselect("图层筛选（装备类型）", type_options, default=["航母", "驱逐舰", "舰艇", "潜艇", "战机", "导弹"], key=f"{key_prefix}_types")
    with c2:
        region_choice = st.selectbox("区域聚焦", list(REGION_VIEWS.keys()), index=0, key=f"{key_prefix}_region")
    with c3:
        label_mode = st.selectbox("标注模式", ["只标注重点舰船", "全部标注", "不标注文字"], index=0, key=f"{key_prefix}_label")
    with c4:
        show_choke = st.checkbox("标注海峡/水道", value=True, key=f"{key_prefix}_choke")

    filtered_vessels = [v for v in vessels if not selected_types or v.get("equip_type") in selected_types]
    if not filtered_vessels:
        st.info("当前类型筛选下暂无可定位装备。")
        return vessels

    # 避免同坐标文字重叠：轻量错开
    seen_coord = {}
    disp = []
    for v in filtered_vessels:
        lat = float(v["lat"])
        lon = float(v["lon"])
        base = (round(lat, 1), round(lon, 1))
        cnt = seen_coord.get(base, 0)
        seen_coord[base] = cnt + 1
        dlat, dlon = 0.0, 0.0
        if cnt > 0:
            ang = cnt * 1.1
            dlat = math.sin(ang) * 0.55
            dlon = math.cos(ang) * 0.55
        vv = dict(v)
        vv["disp_lat"] = lat + dlat
        vv["disp_lon"] = lon + dlon
        disp.append(vv)

    type_colors = {
        "航母": "#ef4444", "驱逐舰": "#38bdf8", "舰艇": "#60a5fa", "潜艇": "#a855f7",
        "战机": "#f59e0b", "导弹": "#ec4899", "部队调动": "#10b981", "装备调动": "#94a3b8",
    }
    type_sizes = {"航母": 20, "驱逐舰": 15, "舰艇": 12, "潜艇": 16, "战机": 12, "导弹": 12, "部队调动": 11, "装备调动": 10}
    key_types = {"航母", "驱逐舰", "潜艇"}

    fig = go.Figure()

    # 历史轨迹
    for v in disp:
        hist = v.get("history") or []
        if len(hist) >= 2:
            fig.add_trace(go.Scattergeo(
                lon=[h.get("lon") for h in hist], lat=[h.get("lat") for h in hist],
                mode="lines", line=dict(width=1.3, color=type_colors.get(v.get("equip_type"), "#94a3b8")),
                opacity=0.4, showlegend=False, hoverinfo="skip",
            ))
        nlat, nlon = predict_next_coord(v["lat"], v["lon"], str(v.get("next_move") or ""))
        if nlat is not None and nlon is not None:
            fig.add_trace(go.Scattergeo(
                lon=[v["lon"], nlon], lat=[v["lat"], nlat],
                mode="lines", line=dict(width=1.6, dash="dot", color="#fbbf24"),
                opacity=0.65, showlegend=False, hoverinfo="skip",
            ))

    # 当前点按类型绘制
    for t in type_options:
        sub = [v for v in disp if v.get("equip_type") == t]
        if not sub:
            continue
        texts = []
        for v in sub:
            model = str(v.get("model") or "")
            short = model[:12] + "…" if len(model) > 12 else model
            if v.get("count", 1) > 1:
                short = f"{short}×{v['count']}"
            if label_mode == "全部标注" or (label_mode == "只标注重点舰船" and t in key_types):
                texts.append(short)
            else:
                texts.append("")
        hover_texts = [
            f"<b>{v.get('model')}</b><br>类型：{v.get('equip_type')}<br>位置：{v.get('location')}<br>下一步：{v.get('next_move')}<br>目标：{v.get('target')}<br>时间：{v.get('time')}<br>来源：{v.get('source')}"
            for v in sub
        ]
        fig.add_trace(go.Scattergeo(
            lon=[v["disp_lon"] for v in sub],
            lat=[v["disp_lat"] for v in sub],
            mode="markers+text" if any(texts) else "markers",
            text=texts,
            textposition="top center",
            textfont=dict(size=10, color="#f8fafc", family="Arial, PingFang SC, Microsoft YaHei"),
            hovertext=hover_texts,
            hoverinfo="text",
            marker=dict(
                size=[type_sizes.get(t, 11) for _ in sub],
                color=type_colors.get(t, "#94a3b8"),
                line=dict(width=1.6, color="#ffffff"),
                symbol="circle",
            ),
            name=t,
        ))

    # 海峡/水道标注
    if show_choke:
        fig.add_trace(go.Scattergeo(
            lon=[c[2] for c in CHOKEPOINTS],
            lat=[c[1] for c in CHOKEPOINTS],
            mode="markers+text",
            text=[c[0] for c in CHOKEPOINTS],
            textposition="bottom center",
            textfont=dict(size=9.5, color="#fbbf24", family="Arial, PingFang SC, Microsoft YaHei"),
            marker=dict(size=6, color="#fbbf24", symbol="diamond", line=dict(width=1, color="#78350f")),
            hovertext=[f"关键水道：{c[0]}" for c in CHOKEPOINTS],
            hoverinfo="text",
            name="关键海峡/水道",
        ))

    geo_cfg = dict(
        bgcolor="rgba(0,0,0,0)",
        showland=True, landcolor="#1e293b",
        showocean=True, oceancolor="#0b1324",
        showcountries=True, countrycolor="#475569",
        showcoastlines=True, coastlinecolor="#60a5fa",
        showlakes=True, lakecolor="#0b1324",
        showrivers=True, rivercolor="#1e3a8a",
        showframe=False,
        projection_type="natural earth",
    )
    view = REGION_VIEWS.get(region_choice)
    if view:
        geo_cfg.update(dict(lataxis_range=view["lat"], lonaxis_range=view["lon"]))

    fig.update_layout(
        height=600,
        margin=dict(l=0, r=0, t=40, b=0),
        title=dict(text="全球重点船只/装备态势图（深海蓝专业配色 · 金色菱形为关键海峡/水道）", font=dict(size=15, color="#e2e8f0")),
        geo=geo_cfg,
        paper_bgcolor="#0b1324",
        plot_bgcolor="#0b1324",
        font=dict(color="#e2e8f0"),
        legend=dict(title=dict(text="图例", font=dict(color="#e2e8f0")), orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, font=dict(color="#e2e8f0"), bgcolor="rgba(15,23,42,0.6)"),
        hovermode="closest",
    )
    st.plotly_chart(fig, width="stretch", key=f"{key_prefix}_map_{safe_key(str([v.get('key') for v in disp[:6]]))}")

    table_rows = []
    for v in filtered_vessels:
        table_rows.append({
            "装备": v.get("model"), "类型": v.get("equip_type"),
            "当前位置": v.get("location"), "下一步预测": v.get("next_move"),
            "针对目标": v.get("target"), "时间": v.get("time"),
            "来源": v.get("source"), "轨迹点数": len(v.get("history") or []),
        })
    st.markdown("#### 📋 重点船只/装备当前状态表")
    st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)

    vessel_map = {f"{v.get('model')} | {v.get('location')}": v for v in filtered_vessels}
    sel_label = st.selectbox("🔎 选择一艘船/装备查看轨迹与详情", list(vessel_map.keys()), key=f"{key_prefix}_vessel_sel")
    sel_v = vessel_map.get(sel_label)
    if sel_v:
        with st.container(border=True):
            st.markdown(f"### 🛳️ {sel_v.get('model')}（{sel_v.get('equip_type')}）")
            st.markdown(f"**📍 当前位置：** {sel_v.get('location')}（{sel_v.get('lat')}, {sel_v.get('lon')}）")
            st.markdown(f"**🧭 下一步预测：** {sel_v.get('next_move')}")
            st.markdown(f"**🎯 针对目标：** {sel_v.get('target')}")
            st.caption(f"最新时间：{sel_v.get('time') or '未知'} ｜ 来源：{sel_v.get('source') or '未知'} ｜ 合并情报 {sel_v.get('count')} 条")
            if sel_v.get("analysis"):
                st.info(f"📝 {sel_v.get('analysis')}")
    return vessels

# ================= 其余模块辅助 =================
FOREIGN_RE = re.compile(r"外交|外长|外交部|声明|峰会|会晤|制裁|反制|关税|出口管制|北约|欧盟|联合国|白宫|克里姆林宫|总统|总理|首相|防长|国防部|台海|南海|俄乌|乌克兰|中东|巴以|以色列|伊朗|朝鲜|印太|亚太|美国|俄罗斯|英国|法国|德国|日本|印度|核|警告|谴责|谈判|停火|军援|大选|议会|法案|election|sanctions|tariff|NATO|EU|UN|White House|Kremlin|Pentagon|Taiwan|Ukraine|Middle East|Iran|North Korea", re.I)
NOISE_RE = re.compile(r"体育|娱乐|明星|彩票|天气|A股|基金净值|财报|营收|净利润|楼市|房价|综艺|电影票房", re.I)

def is_foreign_signal(it):
    if not isinstance(it, dict) or is_mil(it):
        return False
    title = f"{it.get('title','')} {it.get('title_zh','')}"
    all_txt = f"{title} {it.get('summary','')}"
    if NOISE_RE.search(all_txt) and not FOREIGN_RE.search(all_txt):
        return False
    return bool(FOREIGN_RE.search(all_txt))

def call_deepseek(prompt, max_tokens=1600):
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
    if force_mil or is_mil(it):
        d = extract_mil(it)
        ctx = f"装备类型:{d['equip_type']} | 型号:{d['model']} | 位置:{d['location']} | 下一步:{d['next_move']} | 目标:{d['target']}"
    else:
        ctx = "政治/综合情报"
    prompt = f"""你是资深全球政军、地缘战略与产业情报研判专家。输出全面、可核查的研判报告（Markdown），严格区分事实与推断，禁止编造。
【情报】标题：{zh}｜原标题：{raw}｜来源：{src}｜时间：{pub}｜链接：{url}｜特征：{ctx}｜摘要：{summary or '无'}｜补充：{(extra or '无')[:1800]}
【必须包含7节】
## 1. 核心事实与信号提炼
## 2. 领域定性与战略意图
## 3. 相关方与博弈矩阵
## 4. 多维度影响评估
## 5. 情景推演（A/B/C，给概率%与触发条件）
## 6. 后续关键观察指标（4-6个可验证信号）
## 7. 综合研判结论与元数据（结论/置信度/紧迫度/时间窗口/待核实项）
"""
    out = call_deepseek(prompt, 1600)
    if out and len(out) > 100:
        return out
    try:
        co = core.generate_smart_assessment(raw, f"{raw} {zh} {summary} {extra}", src, url)
        if co:
            return co
    except Exception:
        pass
    return f"### 🧠 智能研判（本地兜底）\n\n1. **核心事实**：{zh}\n2. **特征**：{ctx}\n3. **摘要与影响**：{summary or '需结合后续官方通报核实。'}\n4. **情景推演**：A基准延续；B升级/监管加码；C缓和/澄清替代。\n5. **结论与元数据**：置信度：中；紧迫度：中；时间窗口：1-4周。"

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

def render_paged(items, prefix, page_key=None, export_title="专业简报", force_mil=False):
    pk = page_key or f"page_{prefix}"
    src_items = items or []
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
    start = (page - 1) * page_size
    for i, it in enumerate(filtered[start:start + page_size]):
        raw = str(it.get("title", "无标题")).replace("\n", " ").strip()
        url = str(it.get("url", ""))
        zh = it.get("title_zh") or raw
        src = it.get("source", "未知")
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        uid = item_uid(it)
        k = safe_key(f"{prefix}_{start+i}|{uid}")
        ak = f"assess_{uid}"
        mil_flag = force_mil or is_mil(it)
        with st.container(border=True):
            st.subheader(f"📰 {zh}")
            if zh and zh != raw:
                st.caption(f"原文：{raw}")
            st.caption(f"来源：{src} ｜ 🕒 {pub or '未知'}")
            if mil_flag:
                d = extract_mil(it)
                st.warning(f"📍 **当前位置：** {d['location']} | 🧭 **下一步去向：** {d['next_move']} | 🎯 **针对目标：** {d['target']}")
            if it.get("summary"):
                st.info(f"🤖 **摘要：** {it['summary']}")
            c1, c2, c3 = st.columns(3)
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
                if not READONLY and st.button("📱 微信", key=f"btn_p_{k}", width="stretch"):
                    res = direct_wecom_send(f"【情报】{zh}\n> {str(it.get('summary',''))[:150]}\n[原文]({url})")
                    st.success("已推送") if res == "success" else st.error(f"推送失败：{res}")
            if ak in st.session_state:
                with st.container(border=True):
                    st.markdown("### 🧠 智能研判")
                    st.markdown(st.session_state[ak])
                    if not READONLY and st.button("📌 存入判断台账", key=f"btn_l_{k}", width="stretch"):
                        try:
                            ok = core.save_assessment_to_ledger(it, st.session_state[ak])
                        except Exception:
                            ok = False
                        st.success("✅ 已存入台账" if ok else "❌ 保存失败")

# ================= 顶部平铺导航 =================
st.markdown(
    '<div class="hero-title">🌍 全球政军情报指挥中心</div>'
    '<div class="hero-sub">全模块顶部平铺导航 · 装备态势地图（船只轨迹/海峡水道/预测方向） · 日本动态 · 重点追踪（北约/伊朗/俄乌） · 检索与AI · 股票投研 · 管理审计</div>',
    unsafe_allow_html=True,
)
MODULES = [
    "🔥 全球热点新闻", "📊 情报大屏", "📈 全球情报分析", "🛳️ 装备与调动", "🇯🇵 日本全动态",
    "🎯 重点追踪", "🌐 实时检索", "🛰️ AI 语义检索", "🏷️ 实体档案", "💬 AI 参谋",
    "💹 全球股票投研", "📒 判断台账", "📮 订阅管理", "📈 推送审计",
]
module = st.radio("模块导航", MODULES, horizontal=True, key="main_module", label_visibility="collapsed")

if module == "🔥 全球热点新闻":
    st.subheader("🔥 全球热点新闻")
    q = st.selectbox("热点方向", ["全球综合热点", "台海南海", "中东红海", "俄乌北约", "全球经济", "AI科技"])
    query_map = {
        "全球综合热点": 'world news OR global conflict OR summit OR sanctions',
        "台海南海": 'Taiwan OR "South China Sea" OR Japan OR Philippines',
        "中东红海": 'Iran OR Israel OR Gaza OR "Red Sea" OR Houthi',
        "俄乌北约": 'Ukraine OR Russia OR NATO OR Europe',
        "全球经济": '"Federal Reserve" OR inflation OR oil OR tariff',
        "AI科技": 'AI OR semiconductor OR Nvidia OR chip',
    }
    if st.button("🔄 抓取最新热点", type="primary", key="btn_hot_fetch"):
        try:
            st.session_state["hot_res"] = core.fetch_google_rss(query_map.get(q, "world news"), False, 12) or core.fetch_google_rss(query_map.get(q, "全球热点"), True, 12)
        except Exception as e:
            st.error(f"抓取失败：{e}")
    if st.session_state.get("hot_res"):
        render_paged(st.session_state["hot_res"], "hot", export_title=f"全球热点-{q}")

elif module == "📊 情报大屏":
    with st.container(border=True):
        st.subheader("📈 全球情报分析大屏")
        try:
            filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)
        except Exception:
            filtered = all_data
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("筛选情报数", len(filtered))
        c2.metric("总库情报数", len(all_data))
        c3.metric("对外政治信号", sum(1 for x in filtered if is_foreign_signal(x)))
        c4.metric("装备调动情报", sum(1 for x in filtered if is_mil(x)))
    with st.container(border=True):
        st.subheader("🗺️ 全球重点船只/装备态势速览")
        mil_items = [it for it in all_data if is_mil(it)][:40]
        details = [extract_mil(it) for it in mil_items]
        render_mil_map_panel(details, key_prefix="dash")

elif module == "📈 全球情报分析":
    st.subheader("📈 全球情报分析")
    try:
        filtered = core.apply_filters(all_data, filter_days, selected_sources, min_rank, sort_by)
    except Exception:
        filtered = all_data
    signal_items = [it for it in filtered if is_foreign_signal(it)]
    st.metric("对外政治信号", len(signal_items))
    render_paged(signal_items, "global_signals", export_title="全球对外政治信号清单")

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
        details = [extract_mil(it) for it in active[:60]]
        render_mil_map_panel(details, key_prefix="mil")
        st.markdown("#### 📋 装备情报明细卡片")
        for d in details[:15]:
            raw_it, url = d["raw"], str(d["raw"].get("url") or "")
            k = safe_key(f"mil|{item_uid(raw_it)}")
            ak = f"assess_mil_{k}"
            with st.container(border=True):
                st.markdown(f"**🛳️ {html.escape(str(d['model']))}** ｜ {html.escape(str(d['equip_type']))} ｜ 📍 {html.escape(str(d['location']))}")
                st.markdown(f"🧭 下一步：**{html.escape(str(d['next_move']))}** ｜ 🎯 目标：{html.escape(str(d['target']))}")
                c1, c2 = st.columns(2)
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
                if ak in st.session_state:
                    with st.container(border=True):
                        st.markdown(st.session_state[ak])
    else:
        st.info("暂无装备调动情报。")

elif module == "🇯🇵 日本全动态":
    st.subheader("🇯🇵 日本全动态")
    jp_db = [it for it in all_data if it.get("region_tag") == "日本" or it.get("topic_tag") == "日本动态"]
    if st.button("🔄 一键抓取日本六大板块", type="primary", width="stretch", key="btn_fetch_jp_all"):
        try:
            st.session_state["jp_all"] = core.fetch_japan_comprehensive()
        except Exception as e:
            st.error(f"抓取失败：{e}")
    if st.session_state.get("jp_all"):
        render_paged(st.session_state["jp_all"], "jp_all_summary", export_title="日本全动态汇总")
    elif jp_db:
        render_paged(jp_db, "jp_db_all", export_title="日本库内动态")

elif module == "🎯 重点追踪":
    st.subheader("🎯 重点人物与议题追踪")
    targets = [
        ("🇺🇸 美国总统/白宫", '"US President" OR "Donald Trump" OR "White House"', False),
        ("🇷🇺 普京/俄罗斯", '"Vladimir Putin" OR Kremlin', False),
        ("🛡️ 北约动态", '"NATO" OR "North Atlantic Treaty" OR "NATO summit" OR Stoltenberg OR Rutte', False),
        ("🇮🇷 伊朗动态", 'Iran OR Tehran OR Khamenei OR IRGC OR "Iran nuclear" OR "Iran sanctions" OR 伊朗', False),
        ("🇺🇦 俄乌动态", 'Ukraine OR Russia OR Zelensky OR Putin OR "Russia-Ukraine" OR Donbas OR Crimea OR 俄乌', False),
        ("🇪🇺 欧盟动态", '(EU OR "European Union") AND (policy OR summit OR regulation)', False),
        ("💻 AI算力/半导体", '"AI computing" OR "AI chips" OR semiconductor OR "artificial intelligence"', False),
        ("🇨🇳 国内政策与宏观", "中国 政策 OR 国务院 OR 经济 OR 宏观", True),
        ("🇨🇳 国防与军事", "中国 国防部 OR 解放军 OR 军事演练 OR 台海", True),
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
        render_paged(st.session_state["sem_res"], "sem", export_title="语义检索简报")

elif module == "🏷️ 实体档案":
    st.subheader("🏷️ 实体档案")
    q = st.text_input("实体名称", key="entity_query")
    if q.strip():
        ql = q.lower()
        matched = [it for it in all_data if ql in str(it.get("title","")).lower() or ql in str(it.get("title_zh","")).lower()]
        if matched:
            render_paged(matched, "entity", export_title=f"{q} 实体档案")
        else:
            st.warning("未找到相关情报。")

elif module == "💬 AI 参谋":
    st.subheader("💬 AI 情报参谋")
    if "messages" not in st.session_state:
        st.session_state.messages = []
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
    prompt = st.chat_input("输入问题...")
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

elif module == "💹 全球股票投研":
    st.subheader("💹 全球股票投研")
    stock_items = [
        it for it in all_data
        if re.search(r"股票|股市|美股|A股|港股|美联储|降息|加息|财报|关税|stocks|S&P|Nasdaq|Fed", str(it.get("title", "")) + " " + str(it.get("title_zh", "")), re.I)
    ][:20]
    if st.button("🔄 抓取全球股票资讯", type="primary", width="stretch", key="btn_fetch_stock_news"):
        try:
            st.session_state["stock_news_fetched"] = core.fetch_google_rss('global stocks OR "S&P 500" OR Nasdaq OR "Federal Reserve"', False, 12)
        except Exception as e:
            st.error(f"抓取失败：{e}")
    active_stock_items = st.session_state.get("stock_news_fetched") or stock_items
    render_paged(active_stock_items, "stock_news", export_title="全球股票与宏观市场资讯")

elif module == "📒 判断台账":
    st.subheader("📒 判断台账与回测")
    try:
        ledger_rows = list(core.fetch_ledger(200) or [])
    except Exception:
        ledger_rows = []
    due_ids = {str(r.get("id")) for r in (due_rows or []) if r.get("id")}
    if not ledger_rows:
        st.info("暂无判断台账。")
    else:
        def is_row_due(r):
            return str(r.get("id")) in due_ids
        due_cnt = sum(1 for r in ledger_rows if is_row_due(r))
        if due_cnt > 0:
            st.error(f"🔔 当前有 **{due_cnt}** 条判断台账已到期。")
        filtered_rows = sorted(ledger_rows, key=lambda r: (1 if is_row_due(r) else 0, str(r.get("updated_at") or r.get("created_at") or "")), reverse=True)
        compact_list, row_map = [], {}
        for idx, r in enumerate(filtered_rows[:80], 1):
            lid = str(r.get("id") or f"idx{idx}")
            row_map[lid] = r
            compact_list.append({
                "序号": idx,
                "到期标记": "🔴 已到期" if is_row_due(r) else "正常",
                "标题": str(r.get("title") or "无标题")[:45],
                "状态": str(r.get("status") or "待验证"),
                "置信度": str(r.get("confidence") or ""),
                "窗口": str(r.get("time_window") or ""),
            })
        st.dataframe(pd.DataFrame(compact_list), use_container_width=True, hide_index=True)
        options_ids = list(row_map.keys())
        if st.session_state.get("ledger_selected_id") not in options_ids:
            st.session_state["ledger_selected_id"] = options_ids[0]
        selected_id = st.selectbox(
            "👇 点选某一条，查看具体研判分析结果",
            options=options_ids,
            index=options_ids.index(st.session_state["ledger_selected_id"]) if st.session_state.get("ledger_selected_id") in options_ids else 0,
            format_func=lambda lid: f"{'🔴[到期] ' if is_row_due(row_map.get(lid, {})) else ''}{str(row_map.get(lid, {}).get('title') or '')[:60]} | {row_map.get(lid, {}).get('status') or '待验证'}",
            key="ledger_selected_box",
        )
        st.session_state["ledger_selected_id"] = selected_id
        r = row_map.get(selected_id, {})
        with st.container(border=True):
            st.markdown(f"### {r.get('title', '无标题')}")
            st.caption(f"状态：{r.get('status') or '待验证'} ｜ 置信度：{r.get('confidence') or '未知'} ｜ 窗口：{r.get('time_window') or '未知'}")
            if r.get("verification_hint"):
                st.markdown(f'<div class="hint-box">🧪 <b>验证建议：</b>{html.escape(str(r["verification_hint"]))}</div>', unsafe_allow_html=True)
            st.markdown("#### 📄 具体研判分析结果")
            st.markdown(str(r.get("assessment") or "暂无研判全文"))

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
