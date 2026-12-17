import os
import re
import sys
import time
import json
import hashlib
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import requests
import trafilatura
from openai import OpenAI
from fastembed import TextEmbedding

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
WECOM_WEBHOOK = os.environ.get("WECOM_WEBHOOK", "").strip()
SITE_URL = os.environ.get("SITE_URL", "https://feng-aieditor.streamlit.app").strip() or "https://feng-aieditor.streamlit.app"

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("❌ 缺少 SUPABASE_URL 或 SUPABASE_KEY，请检查 GitHub Secrets")

domain = SUPABASE_URL.replace("https://", "").replace("http://", "").split("/")[0]
BASE_URL = f"https://{domain}/rest/v1"
HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}
SESSION = requests.Session()
MODEL = None

# ================= 基础工具 =================
def log(msg):
    print(str(msg), flush=True)

def stable_key(text):
    return hashlib.md5(str(text).encode("utf-8")).hexdigest()[:16]

def parse_entities(val):
    if not val:
        return []
    try:
        ents = val if isinstance(val, list) else json.loads(val)
        if isinstance(ents, list):
            return [e for e in ents if isinstance(e, dict) and e.get("text")]
    except Exception:
        pass
    return []

def parse_time(val):
    if not val:
        return None
    s = str(val).strip()
    try:
        s = s.replace("Z", "+00:00")
        return datetime.fromisoformat(s[:25])
    except Exception:
        try:
            return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
        except Exception:
            return None

NOISE_WORDS = [
    "football", "nfl", "nba", "mlb", "nhl", "army navy game", "army-navy",
    "army navy", "army beats navy", "navy beats army", "ncaa", "espn",
    "cbs sports", "olympic", "soccer", "basketball", "baseball", "hockey",
    "tennis", "golf", "橄榄球", "足球", "篮球", "网球", "高尔夫", "棒球",
    "冰球", "排球", "乒乓", "羽毛", "奥运", "金牌", "夺冠", "季后赛",
    "总决赛", "娱乐", "明星", "综艺"
]

def is_noise(title):
    lower = str(title).lower()
    return any(w in lower for w in NOISE_WORDS)

OFFICIAL_KEYS = [
    "gov", "mil", "mod", "whitehouse", "un.org", "nato", "defense.gov", "mfa",
    "新华社", "新华网", "人民网", "央视", "国防部", "外交部", "国务院", "中国政府网"
]
WIRE_KEYS = ["reuters", "apnews", "afp", "bloomberg", "xinhua", "路透", "美联社", "法新社", "彭博"]
MAINSTREAM_KEYS = [
    "nytimes", "wsj", "bbc", "cnn", "theguardian", "economist", "ft.com",
    "usni", "defensenews", "cnbc", "aljazeera", "环球", "观察者", "财新",
    "澎湃", "上观", "第一财经", "纽约时报", "华尔街日报", "经济学人", "金融时报"
]

def get_source_level(title, source=""):
    t = str(title or "")
    media = t.split(" - ")[-1].strip() if " - " in t and 1 < len(t.split(" - ")[-1].strip()) < 50 else str(source or "未知")
    text = f"{source} {media}".lower()
    if any(k in text for k in OFFICIAL_KEYS):
        return {"label": "官方信源", "rank": 4, "media": media}
    if any(k in text for k in WIRE_KEYS):
        return {"label": "通讯社", "rank": 3, "media": media}
    if any(k in text for k in MAINSTREAM_KEYS):
        return {"label": "主流媒体", "rank": 2, "media": media}
    return {"label": "聚合/其他", "rank": 1, "media": media}

def get_ai_client():
    if DEEPSEEK_API_KEY:
        return OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    return None

def get_embedding_model():
    global MODEL
    if MODEL is None:
        log("⏳ 加载多语言向量模型...")
        MODEL = TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    return MODEL

# ================= 微信推送（限流+截断+重试） =================
def truncate_utf8(text, max_bytes=1800):
    """按 UTF-8 字节安全截断，避免企业微信超长拒收。"""
    text = str(text)
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    b = text.encode("utf-8")[:max_bytes]
    return b.decode("utf-8", errors="ignore") + "\n\n...(内容过长已截断)"

def send_wecom(content):
    if not WECOM_WEBHOOK:
        log("⚠️ 未配置 WECOM_WEBHOOK，跳过微信推送")
        return "no_webhook"

    payload_content = truncate_utf8(content, 1800)

    # 企业微信机器人限流：20 条/分钟，强制间隔
    time.sleep(3.2)

    for attempt in range(2):
        try:
            r = SESSION.post(
                WECOM_WEBHOOK,
                json={"msgtype": "markdown", "markdown": {"content": payload_content}},
                timeout=12
            )
            data = {}
            try:
                data = r.json()
            except Exception:
                pass
            errcode = data.get("errcode")
            if r.status_code == 200 and errcode == 0:
                log("✅ 微信推送成功")
                return "success"
            log(f"❌ 微信推送失败(尝试 {attempt+1}/2): status={r.status_code} errcode={errcode} body={r.text[:200]}")
            # 45009: 接口调用超过限制；-1: 系统繁忙
            if errcode in [45009, 45015, -1]:
                wait_sec = 8 if attempt == 0 else 15
                log(f"⏳ 触发企业微信限流/繁忙，等待 {wait_sec}s 后重试...")
                time.sleep(wait_sec)
                continue
            return "fail"
        except Exception as e:
            log(f"❌ 微信推送异常(尝试 {attempt+1}/2): {e}")
            time.sleep(3)
    return "fail"

# ================= RSS 抓取与 AI 分析 =================
def fetch_rss(query, is_cn=False, max_records=6, source_name=""):
    try:
        if is_cn:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
        else:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        r = SESSION.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        if r.status_code != 200:
            return []
        root = ET.fromstring(r.content)
        items = []
        for item in root.findall(".//item")[:max_records]:
            title = (item.findtext("title") or "").replace("\n", " ").strip()
            if not title or is_noise(title):
                continue
            pub_raw = item.findtext("pubDate") or ""
            try:
                pub_dt = datetime.strptime(pub_raw, "%a, %d %b %Y %H:%M:%S %Z")
                pub_fmt = pub_dt.strftime("%Y-%m-%d %H:%M")
            except Exception:
                pub_fmt = pub_raw or datetime.now().strftime("%Y-%m-%d %H:%M")
            items.append({
                "title": title,
                "url": item.findtext("link") or "",
                "published_at": pub_fmt,
                "source": source_name or ("国内综合资讯" if is_cn else "Google News"),
                "lang": "zh-CN" if is_cn else "en",
                "region": "CN" if is_cn else "Global"
            })
        return items
    except Exception as e:
        log(f"⚠️ RSS 抓取失败 {query[:30]}: {e}")
        return []

def infer_tags(title, is_cn=True):
    text = str(title).lower()
    cn_dip = [
        "外交部", "例行记者会", "发言人", "赵乐际", "王毅", "习近平", "李强", "韩正", "丁薛祥",
        "正式友好访问", "驻华大使", "会见", "会谈", "国台办", "国防部", "国务院", "发改委",
        "财政部", "商务部", "央行"
    ]
    if any(k in text for k in cn_dip):
        if any(k in text for k in ["外交部", "例行记者会", "发言人", "访问", "驻华大使", "会见", "会谈"]):
            return "外交与高层", "中国"
        return "国内政经", "中国"
    if any(k in text for k in ["日本", "japan", "tokyo", "首相", "自民党", "防卫省", "自卫队", "日本央行", "日美", "中日", "高市", "石破", "岸田"]):
        return "日本动态", "日本"
    if any(k in text for k in ["美国", "白宫", "特朗普", "trump", "white house", "pentagon", "五角大楼", "拜登", "nato", "北约", "欧盟", "european union", "eu "]):
        return "大国与欧美", "欧美"
    if any(k in text for k in ["中国", "国内", "解放军", "台海", "台湾", "南海", "北京", "上海", "中央", "全国人大", "政协"]):
        return "国内政经", "中国"
    if any(k in text for k in ["伊朗", "以色列", "加沙", "中东", "红海", "叙利亚", "沙特", "也门", "胡塞"]):
        return "中东局势", "中东"
    if any(k in text for k in ["俄罗斯", "乌克兰", "普京", "russia", "ukraine", "putin", "kremlin"]):
        return "俄乌与俄罗斯", "俄罗斯/乌克兰"
    if any(k in text for k in ["ai", "芯片", "半导体", "算力", "nvidia", "人工智能", "robot", "机器人"]):
        return "AI与科技", "全球"
    if any(k in text for k in ["经济", "通胀", "利率", "gdp", "economy", "inflation", "oil", "opec", "金融", "央行", "汇率"]):
        return "全球经济", "全球"
    if is_cn:
        return "国内政经", "中国"
    return "其他", "全球"

def analyze_with_ai(title, is_cn):
    topic_g, region_g = infer_tags(title, is_cn)
    client = get_ai_client()
    if not client:
        return title[:80], [], topic_g, region_g, title
    prompt = f"""你是开源情报分析助手。请分析以下新闻标题：
"{title}"

严格输出纯 JSON（不要 markdown 代码块）：
{{
  "title_zh": "如果原标题为英文，翻译为简体中文；如果已是中文，原样返回",
  "summary": "60字以内中文核心摘要",
  "entities": [{{"text": "实体", "label": "ORG/PERSON/LOC"}}],
  "topic_tag": "日本动态/大国与欧美/国内政经/外交与高层/中东局势/俄乌与俄罗斯/AI与科技/全球经济/其他",
  "region_tag": "日本/欧美/中国/中东/俄罗斯/乌克兰/全球"
}}"""
    try:
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2, timeout=25
        )
        content = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "").strip()
        data = json.loads(content)
        return (
            data.get("summary", title[:80]),
            data.get("entities", []),
            data.get("topic_tag", topic_g),
            data.get("region_tag", region_g),
            data.get("title_zh", title)
        )
    except Exception as e:
        log(f"⚠️ AI 分析失败: {e}")
        return title[:80], [], topic_g, region_g, title

def fetch_fulltext(url):
    headers = {"User-Agent": "Mozilla/5.0"}
    real_url = url
    try:
        if "news.google.com" in url:
            r = SESSION.get(url, headers=headers, timeout=10)
            m = re.search(r'data-n-au="([^"]+)"', r.text)
            if m:
                real_url = m.group(1)
    except Exception:
        pass
    try:
        r = SESSION.get(real_url, headers=headers, timeout=12)
        if r.status_code == 200:
            txt = trafilatura.extract(r.text)
            if txt and len(txt) > 150:
                return txt[:2000], "ok"
    except Exception:
        pass
    return "", "paywall"

def cache_article(url, title):
    if not url:
        return "", "no_url"
    try:
        r = SESSION.get(f"{BASE_URL}/article_cache?url=eq.{urllib.parse.quote(url)}", headers=HEADERS, timeout=8)
        if r.status_code == 200 and r.json():
            row = r.json()[0]
            if row.get("status") == "ok" and row.get("content"):
                return row["content"], "cache"
            if row.get("status") == "paywall":
                return "", "paywall"
    except Exception:
        pass
    content, status = fetch_fulltext(url)
    payload = {
        "url": url, "title": title[:300], "content": content,
        "status": status, "fetched_at": datetime.now().isoformat(), "error": ""
    }
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=merge-duplicates"
        SESSION.post(f"{BASE_URL}/article_cache", headers=h, json=payload, timeout=10)
    except Exception:
        pass
    return content, status

# ================= 数据库查询 =================
def fetch_all_news(limit=200):
    try:
        r = SESSION.get(f"{BASE_URL}/news?select=*&order=published_at.desc&limit={limit}", headers=HEADERS, timeout=12)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def fetch_subscriptions():
    try:
        r = SESSION.get(f"{BASE_URL}/subscriptions?select=*&limit=100", headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def was_pushed(item_key):
    try:
        r = SESSION.get(f"{BASE_URL}/push_logs?item_key=eq.{urllib.parse.quote(item_key)}", headers=HEADERS, timeout=8)
        return r.status_code == 200 and bool(r.json())
    except Exception:
        return False

def log_push(item_key, title, push_type):
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=duplicates"
        SESSION.post(
            f"{BASE_URL}/push_logs",
            headers=h,
            json={"item_key": item_key, "title": title[:300], "push_type": push_type},
            timeout=10
        )
    except Exception:
        pass

def item_matches_subscription(it, sub):
    if not sub.get("enabled", True) or not sub.get("push_enabled", True):
        return False
    lvl = get_source_level(it.get("title", ""), it.get("source", ""))
    if lvl["rank"] < int(sub.get("min_level_rank", 1) or 1):
        return False
    topic = str(it.get("topic_tag", "")).strip()
    region = str(it.get("region_tag", "")).strip()
    sub_topics = [x.strip() for x in str(sub.get("topic_tags", "")).split(",") if x.strip()]
    sub_regions = [x.strip() for x in str(sub.get("region_tags", "")).split(",") if x.strip()]
    if sub_topics and topic not in sub_topics:
        return False
    if sub_regions and region not in sub_regions:
        return False
    kws = [x.strip().lower() for x in str(sub.get("keywords", "")).split(",") if x.strip()]
    if kws:
        hay = f"{it.get('title', '')} {it.get('title_zh', '')} {it.get('summary', '')}".lower()
        if not any(k in hay for k in kws):
            return False
    return True

def classify_push_level(it):
    text = f"{it.get('title', '')} {it.get('title_zh', '')} {it.get('summary', '')}".lower()
    lvl = get_source_level(it.get("title", ""), it.get("source", ""))
    burst_kw = [
        "袭击", "导弹", "战争", "开战", "制裁", "军演", "突发", "政变", "爆炸", "空袭", "核",
        "attack", "strike", "war", "sanction", "missile"
    ]
    if any(k in text for k in burst_kw) and lvl["rank"] >= 2:
        return "burst"
    return "normal"

def generate_alert_summary(it):
    client = get_ai_client()
    if not client:
        return ""
    prompt = (
        "基于以下新闻生成100字以内自动研判摘要，明确影响与趋势判断，"
        "标注置信度（高/中/低），不要客套话。\n"
        f"标题：{it.get('title_zh') or it.get('title')}\n"
        f"摘要：{it.get('summary', '')}"
    )
    try:
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "system", "content": "你是情报参谋。"}, {"role": "user", "content": prompt}],
            temperature=0.3, timeout=20
        )
        return resp.choices[0].message.content.strip()
    except Exception:
        return ""

# ================= 推送（限制单次条数） =================
def push_alerts(items):
    subs = fetch_subscriptions()
    burst_cnt, sub_cnt = 0, 0
    assess_budget = 3
    MAX_TOTAL_PUSH = 10  # 单次运行最多推送 10 条，避免触发 20条/分钟限流

    for it in items:
        if burst_cnt + sub_cnt >= MAX_TOTAL_PUSH:
            log(f"⚠️ 已达到单次推送上限 {MAX_TOTAL_PUSH} 条，剩余情报留待下次推送")
            break

        key = stable_key(f"{it.get('title', '')}|{it.get('url', '')}")
        if was_pushed(key):
            continue

        t_zh = it.get("title_zh") or it.get("title", "")
        raw = it.get("title", "")
        url = it.get("url", "")
        topic = it.get("topic_tag", "")
        region = it.get("region_tag", "")
        summary = str(it.get("summary", ""))[:120]
        level = classify_push_level(it)
        matched = [s for s in subs if item_matches_subscription(it, s)]

        if level == "burst":
            res = send_wecom(
                f"### ⚡ 突发情报警报\n"
                f"> **中文：** {t_zh}\n"
                f"> **原文：** {raw[:120]}\n"
                f"> **摘要：** {summary}\n"
                f"> **主题/区域：** {topic}/{region}\n\n"
                f"[原文]({url})\n[指挥中心]({SITE_URL})"
            )
            if res == "success":
                log_push(key, t_zh, "burst")
                burst_cnt += 1
            continue

        if matched:
            names = "、".join([s.get("name", "") for s in matched[:3]])
            auto_note = ""
            if any(s.get("auto_assess", True) for s in matched) and assess_budget > 0:
                auto = generate_alert_summary(it)
                if auto:
                    auto_note = f"\n> {auto}"
                    assess_budget -= 1
            res = send_wecom(
                f"### 📨 订阅命中：{names}\n"
                f"> **中文：** {t_zh}\n"
                f"> **原文：** {raw[:120]}\n"
                f"> **摘要：** {summary}{auto_note}\n"
                f"> **主题/区域：** {topic}/{region}\n\n"
                f"[原文]({url})\n[指挥中心]({SITE_URL})"
            )
            if res == "success":
                log_push(key, t_zh, f"sub:{names}")
                sub_cnt += 1

    return burst_cnt, sub_cnt

# ================= 内参 / 日本专题 / 验证 =================
def save_history(topic, summary):
    try:
        r = SESSION.post(
            f"{BASE_URL}/history",
            headers=HEADERS,
            json={"topic": topic, "time": datetime.now().strftime("%Y-%m-%d %H:%M"), "summary": summary},
            timeout=15
        )
        return r.status_code in [200, 201]
    except Exception:
        return False

def build_daily_report(pool, scope):
    client = get_ai_client()
    if not client:
        return "未配置 DEEPSEEK_API_KEY，无法生成内参。"
    lines = []
    for idx, it in enumerate(pool[:28], 1):
        lines.append(
            f"{idx}. [{str(it.get('published_at'))[:16]}] 来源:{it.get('source')} | "
            f"{it.get('title_zh') or it.get('title')} | {it.get('summary', '无')}"
        )
    prompt = f"""你是顶级开源情报首席分析师。请严格基于以下情报撰写{scope}深度内参：
1. 核心研判与明确判断（标注置信度 高/中/低）
2. 重点情报梳理
3. 多源对比与舆论倾向
4. 趋势推演与风险预警
5. 下一步关键观察指标

{chr(10).join(lines)}"""
    try:
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3, timeout=45
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"内参生成失败: {e}"

def build_japan_report(items):
    client = get_ai_client()
    if not client:
        return "未配置 DEEPSEEK_API_KEY。"
    lines = [
        f"{idx}. {it.get('title_zh') or it.get('title')} | {it.get('summary', '')}"
        for idx, it in enumerate(items[:25], 1)
    ]
    prompt = (
        "你是日本问题与亚太战略研究员。请基于以下情报撰写《日本全动态深度专题内参》，"
        "按首相与内阁、防卫省与自卫队、日美同盟、中日关系、日本央行与经济、科技与产业六大板块梳理，"
        "并给出明确判断与置信度。\n\n" + chr(10).join(lines)
    )
    try:
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3, timeout=45
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"日本专题内参生成失败: {e}"

def generate_verification_hint(row):
    client = get_ai_client()
    if not client:
        return "未配置 DeepSeek API Key。"
    title = str(row.get("title", ""))
    try:
        r = SESSION.get(
            f"{BASE_URL}/news?select=*&or=(title.ilike.*{urllib.parse.quote(title[:40])}*)&limit=5",
            headers=HEADERS, timeout=10
        )
        news = r.json() if r.status_code == 200 else []
    except Exception:
        news = []
    lines = [f"- {n.get('title_zh') or n.get('title')}: {n.get('summary', '')}" for n in news]
    prompt = (
        "你是情报审核员。判断以下原始研判是否已被最新新闻证实/证伪/部分正确/仍待观察。\n"
        f"原始研判：{title}\n置信度：{row.get('confidence')}\n"
        f"后续新闻：\n{chr(10).join(lines) if lines else '暂无'}\n\n"
        "输出：验证建议：……（建议状态：……；理由：……）"
    )
    try:
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2, timeout=25
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        return f"验证建议失败: {e}"

def check_due_ledger():
    try:
        r = SESSION.get(
            f"{BASE_URL}/assessment_ledger?select=*&status=eq.待验证&limit=100",
            headers=HEADERS, timeout=10
        )
        rows = r.json() if r.status_code == 200 else []
    except Exception:
        rows = []
    now = datetime.now()
    due = []
    for row in rows:
        if row.get("notified_due"):
            continue
        remind_after = parse_time(row.get("remind_after"))
        if remind_after:
            # 兼容 aware/naive 时间
            now_cmp = datetime.now(remind_after.tzinfo) if remind_after.tzinfo else now
            if now_cmp >= remind_after:
                due.append(row)
            continue
        created = parse_time(row.get("created_at"))
        if not created:
            continue
        tw = str(row.get("time_window", ""))
        days = 90 if ("1-3" in tw or "1-3月" in tw) else (365 if "长期" in tw else 7)
        now_cmp = datetime.now(created.tzinfo) if created.tzinfo else now
        if now_cmp >= created + timedelta(days=days):
            due.append(row)

    if not due:
        log("🔔 无到期判断需要提醒")
        return 0

    lines = [f"### 🔔 判断台账到期回测提醒 ({now.strftime('%Y-%m-%d')})", ""]
    for idx, row in enumerate(due[:5], 1):
        lid = row.get("id")
        hint = row.get("verification_hint") or ""
        if not hint:
            hint = generate_verification_hint(row)
            if lid and hint:
                try:
                    SESSION.patch(
                        f"{BASE_URL}/assessment_ledger?id=eq.{lid}",
                        headers=HEADERS,
                        json={"verification_hint": hint, "updated_at": now.strftime("%Y-%m-%d %H:%M")},
                        timeout=10
                    )
                except Exception:
                    pass
        lines.append(f"{idx}. **{str(row.get('title', ''))[:80]}**")
        lines.append(f"   - 置信度：{row.get('confidence', '未知')} | 窗口：{row.get('time_window', '未知')}")
        if hint:
            lines.append(f"   - {hint[:200]}")

    lines.append(f"\n[打开判断台账]({SITE_URL})")
    res = send_wecom("\n".join(lines))
    if res == "success":
        for row in due[:5]:
            if row.get("id"):
                try:
                    SESSION.patch(
                        f"{BASE_URL}/assessment_ledger?id=eq.{row['id']}",
                        headers=HEADERS,
                        json={"notified_due": True},
                        timeout=10
                    )
                except Exception:
                    pass
    return len(due)

# ================= 主流程 =================
def main():
    log("🚀 启动独立单文件情报流水线...")
    log(f"  SUPABASE_URL : {bool(SUPABASE_URL)}")
    log(f"  SUPABASE_KEY : {bool(SUPABASE_KEY)}")
    log(f"  DEEPSEEK_KEY : {bool(DEEPSEEK_API_KEY)}")
    log(f"  WECOM_WEBHOOK: {bool(WECOM_WEBHOOK)}")
    log(f"  SITE_URL     : {SITE_URL}")

    if not WECOM_WEBHOOK:
        log("⚠️ 未检测到 WECOM_WEBHOOK，本次不会推送微信，请检查 GitHub Secrets 与 workflow env")

    model = get_embedding_model()

    queries = [
        ('(geopolitics OR military OR defense OR NATO OR Russia OR Ukraine OR Iran OR Israel OR Taiwan OR "South China Sea") when:1d', False, "Google News Global"),
        ('(global economy OR inflation OR tariffs OR semiconductor OR "AI chips" OR energy OR oil OR OPEC) when:1d', False, "Google News Global"),
        ('日本 (首相 OR 自民党 OR 内阁 OR 防卫省 OR 自卫队 OR 日美 OR 中日 OR 央行 OR 经济 OR 外交) when:2d', True, "日本动态-中文"),
        ('(Japan OR Tokyo OR "Japanese government" OR "Self-Defense Forces" OR "Bank of Japan") (policy OR defense OR military OR economy OR diplomacy OR China OR US) when:2d', False, "日本动态-英文"),
        ('中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会) when:1d', True, "国内综合资讯"),
        ('site:defense.gov OR site:whitehouse.gov OR site:usni.org OR site:defensenews.com when:2d', False, "官方/智库"),
    ]

    merged = {}
    for q, is_cn, src in queries:
        items = fetch_rss(q, is_cn=is_cn, max_records=6, source_name=src)
        for a in items:
            k = str(a.get("url") or a.get("title")).strip()
            if k and k not in merged:
                merged[k] = a
        time.sleep(1)

    articles = list(merged.values())[:40]
    log(f"📦 多源抓取去重后共 {len(articles)} 条")

    inserted = 0
    fulltext_budget = 4

    for art in articles:
        title = art.get("title", "")
        if not title:
            continue

        try:
            r = SESSION.get(f"{BASE_URL}/news?title=eq.{urllib.parse.quote(title)}", headers=HEADERS, timeout=10)
            if r.status_code == 200 and r.json():
                log(f"⏭️ 跳过重复: {title[:30]}")
                continue
        except Exception:
            pass

        try:
            embedding = list(model.embed([title]))[0].tolist()
        except Exception as e:
            log(f"⚠️ 向量失败: {e}")
            continue

        is_cn = art.get("lang", "").startswith("zh")
        summary, entities, topic_tag, region_tag, title_zh = analyze_with_ai(title, is_cn)

        content = title
        if fulltext_budget > 0 and art.get("url"):
            txt, st_code = cache_article(art.get("url"), title)
            if txt:
                content = txt[:2000]
            fulltext_budget -= 1

        payload = {
            "title": title,
            "title_zh": title_zh,
            "content": content,
            "embedding": embedding,
            "summary": summary,
            "entities": entities,
            "source": art.get("source", "Google News"),
            "url": art.get("url", ""),
            "lang": art.get("lang", ""),
            "region": art.get("region", ""),
            "published_at": art.get("published_at", ""),
            "topic_tag": topic_tag,
            "region_tag": region_tag
        }
        try:
            r = SESSION.post(f"{BASE_URL}/news", headers=HEADERS, json=payload, timeout=12)
            if r.status_code in [200, 201]:
                inserted += 1
                log(f"✅ 入库: [{topic_tag}/{region_tag}] {title_zh[:35]}")
            else:
                log(f"❌ 入库失败({r.status_code}): {r.text[:160]}")
        except Exception as e:
            log(f"❌ 入库异常: {e}")
        time.sleep(0.4)

    log(f"🎉 本轮新入库 {inserted} 条")

    pool = fetch_all_news(40)
    log(f"📚 当前池子 {len(pool)} 条")

    # 1. 突发警报 + 订阅命中（已限制条数与频率）
    try:
        burst_cnt, sub_cnt = push_alerts(pool[:30])
        log(f"突发警报推送：{burst_cnt} 条 | 订阅命中推送：{sub_cnt} 条")
    except Exception as e:
        log(f"⚠️ 推送异常: {e}")

    # 2. 三范围每日内参
    scopes = ["🌍 全球+国内综合", "🌍 全球军政与地缘战略", "🇨🇳 国内政经与战略动态"]
    push_parts = [f"### 📅 每日情报深度内参 ({datetime.now().strftime('%Y-%m-%d')})"]
    any_report = False

    for scope in scopes:
        try:
            global_pool = [x for x in pool if not re.search(r"[\u4e00-\u9fff]", str(x.get("title", "")))]
            dom_pool = [x for x in pool if re.search(r"[\u4e00-\u9fff]", str(x.get("title", "")))]
            if scope == "🌍 全球军政与地缘战略":
                report_pool = global_pool[:30] or pool[:30]
            elif scope == "🇨🇳 国内政经与战略动态":
                report_pool = dom_pool[:30] or pool[:30]
            else:
                report_pool = (global_pool[:20] + dom_pool[:14])[:34] or pool[:30]

            report = build_daily_report(report_pool, scope)
            if report and not report.startswith("未配置") and not report.startswith("内参生成失败"):
                any_report = True
                save_history(
                    f"[每日内参][{scope}] 全球军政与国内政经深度内参 {datetime.now().strftime('%Y-%m-%d')}",
                    report
                )
                push_parts.append(f"\n**{scope}**\n{report[:300]}...")
                log(f"✅ 内参生成成功：{scope}")
            else:
                log(f"⚠️ 内参生成失败：{scope} -> {report[:80]}")
        except Exception as e:
            log(f"❌ 内参异常 {scope}: {e}")

    # 3. 日本专题
    try:
        jp_items = [x for x in pool if x.get("region_tag") == "日本" or x.get("topic_tag") == "日本动态"]
        if len(jp_items) < 5:
            jp_items = fetch_rss(
                '日本 (首相 OR 防卫省 OR 自卫队 OR 日美 OR 中日 OR 央行) when:3d',
                is_cn=True, max_records=20, source_name="日本专题"
            )
        if jp_items:
            jp_report = build_japan_report(jp_items)
            if jp_report and not jp_report.startswith("未配置"):
                save_history(
                    f"[每日内参][🇯🇵 日本全动态] 日本专题深度内参 {datetime.now().strftime('%Y-%m-%d')}",
                    jp_report
                )
                push_parts.append(f"\n**🇯🇵 日本专题深度内参**\n{jp_report[:260]}...")
                log("✅ 日本专题内参生成成功")
    except Exception as e:
        log(f"❌ 日本专题异常: {e}")

    if any_report or len(push_parts) > 1:
        push_parts.append(f"\n[打开指挥中心]({SITE_URL})")
        res = send_wecom("\n".join(push_parts))
        log(f"📱 每日内参微信推送结果：{res}")

    # 4. 判断台账到期
    try:
        due_cnt = check_due_ledger()
        log(f"🔔 判断台账到期处理完成：{due_cnt} 条")
    except Exception as e:
        log(f"⚠️ 判断台账异常: {e}")

    log("✅ 流水线全部执行完毕")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"❌ 流水线顶层异常: {e}")
        try:
            send_wecom(
                f"### ⚠️ 情报流水线运行失败\n"
                f"> 时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
                f"> 错误：{str(e)[:500]}\n\n"
                f"[查看 Actions](https://github.com/feng08-tech/ai-news-agent/actions)"
            )
        except Exception:
            pass
        sys.exit(1)
