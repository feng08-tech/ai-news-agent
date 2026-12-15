import os
import re
import json
import time
import requests
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import trafilatura
from openai import OpenAI
from fastembed import TextEmbedding

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
WECOM_WEBHOOK = os.environ.get("WECOM_WEBHOOK", "").strip()
SITE_URL = os.environ.get("SITE_URL", "https://feng-aieditor.streamlit.app").strip()

if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError("❌ 缺少 SUPABASE_URL 或 SUPABASE_KEY 环境变量")

clean_url = SUPABASE_URL.rstrip("/")
domain = clean_url.replace("https://", "").replace("http://", "").split("/")[0] if clean_url else ""
base_url = f"https://{domain}/rest/v1" if domain else ""

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}

session = requests.Session()

NOISE_WORDS = [
    "football", "nfl", "nba", "mlb", "nhl", "army navy game", "army-navy",
    "army navy", "army beats navy", "navy beats army", "ncaa", "espn",
    "cbs sports", "olympic", "soccer", "basketball", "baseball", "hockey",
    "tennis", "golf", "橄榄球", "足球", "篮球", "网球", "高尔夫", "棒球",
    "冰球", "排球", "乒乓", "羽毛", "奥运", "金牌", "夺冠", "季后赛",
    "总决赛", "娱乐", "明星", "综艺"
]

def is_noise(title: str) -> bool:
    lower = str(title).lower()
    return any(w in lower for w in NOISE_WORDS)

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

def get_ai_client():
    if not DEEPSEEK_API_KEY:
        return None
    return OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")

def send_wecom(markdown_content: str):
    if not WECOM_WEBHOOK:
        print("⚠️ 未配置 WECOM_WEBHOOK，跳过微信推送")
        return False
    try:
        content = str(markdown_content)[:1500]
        payload = {"msgtype": "markdown", "markdown": {"content": content}}
        r = session.post(WECOM_WEBHOOK, json=payload, timeout=10)
        if r.status_code == 200 and r.json().get("errcode") == 0:
            print("✅ 微信推送成功")
            return True
        print(f"❌ 微信推送失败: {r.text}")
        return False
    except Exception as e:
        print(f"❌ 微信推送异常: {e}")
        return False

def fetch_rss(query: str, is_cn: bool = False, max_records: int = 8, source_name: str = ""):
    try:
        if is_cn:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
        else:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        r = session.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code != 200:
            print(f"⚠️ RSS 请求失败 {r.status_code}: {query[:40]}")
            return []
        root = ET.fromstring(r.content)
        articles = []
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
            articles.append({
                "title": title,
                "url": item.findtext("link") or "",
                "published_at": pub_fmt,
                "source": source_name or ("国内综合资讯" if is_cn else "Google News"),
                "lang": "zh-CN" if is_cn else "en",
                "region": "CN" if is_cn else "Global",
                "content": title,
                "summary": "",
                "entities": []
            })
        return articles
    except Exception as e:
        print(f"❌ RSS 解析失败: {e}")
        return []

def collect_articles():
    queries = [
        ('(geopolitics OR military OR defense OR NATO OR Russia OR Ukraine OR Iran OR Israel OR Taiwan OR "South China Sea") when:1d', False, "Google News Global"),
        ('(global economy OR inflation OR tariffs OR semiconductor OR "AI chips" OR energy OR oil OR OPEC) when:1d', False, "Google News Global"),
        ('日本 (首相 OR 自民党 OR 内阁 OR 防卫省 OR 自卫队 OR 日美 OR 中日 OR 央行 OR 经济 OR 外交) when:2d', True, "日本动态-中文"),
        ('(Japan OR Tokyo OR "Japanese government" OR "Self-Defense Forces" OR "Bank of Japan") (policy OR defense OR military OR economy OR diplomacy OR China OR US) when:2d', False, "日本动态-英文"),
        ('中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会) when:1d', True, "国内综合资讯"),
        ('site:defense.gov OR site:whitehouse.gov OR site:usni.org OR site:defensenews.com when:2d', False, "官方/智库"),
    ]

    merged = {}
    for q, is_cn, src_name in queries:
        arts = fetch_rss(q, is_cn=is_cn, max_records=6, source_name=src_name)
        for a in arts:
            key = str(a.get("url") or a.get("title")).strip()
            if key and key not in merged:
                merged[key] = a
        time.sleep(1)

    all_articles = list(merged.values())
    all_articles.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    return all_articles[:40]

def infer_tags(title: str, is_cn: bool = True):
    text = str(title).lower()
    topic = "其他"
    region = "全球"

    if any(k in text for k in ["日本", "japan", "tokyo", "首相", "自民党", "防卫省", "自卫队", "央行", "日美", "中日"]):
        topic, region = "日本动态", "日本"
    elif any(k in text for k in ["美国", "白宫", "特朗普", "us ", "u.s.", "trump", "white house", "pentagon", "nato", "欧盟", "eu "]):
        topic, region = "大国与欧美", "欧美"
    elif any(k in text for k in ["中国", "国内", "国务院", "解放军", "台海", "台湾", "南海", "北京", "上海"]):
        topic, region = "国内政经", "中国"
    elif any(k in text for k in ["伊朗", "以色列", "加沙", "中东", "红海", "叙利亚", "沙特"]):
        topic, region = "中东局势", "中东"
    elif any(k in text for k in ["俄罗斯", "乌克兰", "普京", "russia", "ukraine", "putin"]):
        topic, region = "俄乌与俄罗斯", "俄罗斯/乌克兰"
    elif any(k in text for k in ["ai", "芯片", "半导体", "算力", "nvidia", "人工智能"]):
        topic, region = "AI与科技", "全球"
    elif any(k in text for k in ["经济", "通胀", "利率", "gdp", "economy", "inflation", "oil", "opec", "金融"]):
        topic, region = "全球经济", "全球"

    if is_cn and region == "全球":
        region = "中国"
    return topic, region

def analyze_with_ai(title: str, is_cn: bool):
    topic_guess, region_guess = infer_tags(title, is_cn)
    if not DEEPSEEK_API_KEY:
        return title[:80], [], topic_guess, region_guess

    client = get_ai_client()
    prompt = f"""你是开源情报分析助手。请分析以下新闻标题：
"{title}"

严格输出纯 JSON（不要 markdown 代码块）：
{{
  "summary": "60字以内中文核心摘要",
  "entities": [{{"text": "实体", "label": "ORG/PERSON/LOC"}}],
  "topic_tag": "日本动态/大国与欧美/国内政经/中东局势/俄乌与俄罗斯/AI与科技/全球经济/其他",
  "region_tag": "日本/欧美/中国/中东/俄罗斯/乌克兰/全球"
}}"""
    try:
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            timeout=25
        )
        content = resp.choices[0].message.content.strip()
        content = content.replace("```json", "").replace("```", "").strip()
        data = json.loads(content)
        return (
            data.get("summary", title[:80]),
            data.get("entities", []),
            data.get("topic_tag", topic_guess),
            data.get("region_tag", region_guess)
        )
    except Exception as e:
        print(f"⚠️ AI 摘要失败: {e}")
        return title[:80], [], topic_guess, region_guess

def fetch_fulltext_raw(url: str):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"
    }
    real_url = url
    try:
        if "news.google.com" in url:
            r = session.get(url, headers=headers, timeout=10)
            m = re.search(r'data-n-au="([^"]+)"', r.text)
            if m:
                real_url = m.group(1)
    except Exception:
        pass

    try:
        r = session.get(real_url, headers=headers, timeout=12)
        if r.status_code == 200:
            text = trafilatura.extract(r.text)
            if text and len(text) > 150:
                return text[:6000], "ok"
    except Exception:
        pass

    try:
        jina = f"https://r.jina.ai/{real_url}"
        r2 = session.get(jina, timeout=18)
        if r2.status_code == 200 and len(r2.text) > 150:
            return r2.text[:6000], "ok"
    except Exception:
        pass

    return "", "paywall"

def cache_article_content(url: str, title: str):
    if not url or not base_url:
        return "", "skip"

    try:
        r = session.get(
            f"{base_url}/article_cache?url=eq.{urllib.parse.quote(url)}",
            headers=HEADERS, timeout=8
        )
        if r.status_code == 200 and r.json():
            row = r.json()[0]
            if row.get("status") == "ok" and row.get("content"):
                return row["content"], "cache"
            if row.get("status") == "paywall":
                return "", "paywall"
    except Exception:
        pass

    content, status = fetch_fulltext_raw(url)
    payload = {
        "url": url,
        "title": str(title)[:300],
        "content": content,
        "status": status,
        "fetched_at": datetime.now().isoformat(),
        "error": ""
    }
    try:
        h = HEADERS.copy()
        h["Prefer"] = "resolution=merge-duplicates"
        session.post(f"{base_url}/article_cache", headers=h, json=payload, timeout=10)
    except Exception as e:
        print(f"⚠️ 写入 article_cache 失败: {e}")
    return content, status

def fetch_recent_news(limit=30):
    try:
        r = session.get(f"{base_url}/news?select=*&order=published_at.desc&limit={limit}", headers=HEADERS, timeout=12)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def fetch_due_ledger():
    if not base_url:
        return []
    try:
        r = session.get(
            f"{base_url}/assessment_ledger?select=*&status=eq.待验证&order=created_at.asc&limit=100",
            headers=HEADERS, timeout=10
        )
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

def parse_dt(val):
    if not val:
        return None
    try:
        s = str(val).replace("Z", "+00:00")
        return datetime.fromisoformat(s[:19])
    except Exception:
        return None

def check_due_assessments():
    rows = fetch_due_ledger()
    if not rows:
        return []
    now = datetime.now()
    due = []
    for row in rows:
        created = parse_dt(row.get("created_at"))
        if not created:
            continue
        tw = str(row.get("time_window", ""))
        days = 7
        if "1-3" in tw or "1-3月" in tw:
            days = 90
        elif "长期" in tw:
            days = 365
        if now >= created + timedelta(days=days):
            due.append(row)
    if due:
        lines = [f"### 🔔 判断台账到期回测提醒 ({now.strftime('%Y-%m-%d')})", ""]
        for idx, row in enumerate(due[:5], 1):
            title = str(row.get("title", ""))[:80]
            conf = row.get("confidence", "")
            win = row.get("time_window", "")
            lines.append(f"{idx}. **{title}**（置信度：{conf or '未知'} | 窗口：{win or '未知'}）")
        lines.append("")
        lines.append(f"共 {len(due)} 条待验证判断已到期，请登录情报中心更新验证状态。")
        lines.append(f"[打开判断台账]({SITE_URL})")
        send_wecom("\n".join(lines))
    return due

def generate_daily_brief(news_list):
    if not news_list:
        return ""
    if not DEEPSEEK_API_KEY:
        return "未配置 DEEPSEEK_API_KEY，跳过深度内参生成。"

    lines = []
    for idx, it in enumerate(news_list[:30], 1):
        title = it.get("title", "无标题")
        summary = it.get("summary", "无摘要")
        source = it.get("source", "未知")
        pub = str(it.get("published_at", ""))[:16]
        topic = it.get("topic_tag", "")
        region = it.get("region_tag", "")
        lines.append(f"{idx}. [{pub}] [{region}/{topic}] 来源:{source} | 标题:{title} | 摘要:{summary}")
    context = "\n".join(lines)
    today_str = datetime.now().strftime("%Y年%m月%d日")

    prompt = f"""你是一名顶级开源情报首席分析师。请严格基于以下 {len(lines)} 条情报，撰写《全球政军与国内政经深度内参》（{today_str}）。

【情报数据】
{context}

【输出要求】
1. 必须引用具体新闻事实与来源，禁止空泛套话。
2. 每条核心判断必须标注置信度（高/中/低）。
3. 按五部分输出：
一、核心研判与明确判断
二、重点情报详细梳理（全球/日本/国内/军事/科技/经济）
三、多源对比与舆论倾向
四、趋势推演与风险预警（短期1-7天、中期1-3月、A/B/C情景）
五、下一步关键观察指标
"""
    try:
        client = get_ai_client()
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": "你是资深情报研判主管。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            timeout=60
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        print(f"⚠️ 深度内参生成失败: {e}")
        return f"内参生成失败: {e}"

def save_history(topic: str, report: str):
    if not base_url or not SUPABASE_KEY:
        return False
    payload = {
        "topic": topic,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary": report
    }
    try:
        r = session.post(f"{base_url}/history", headers=HEADERS, json=payload, timeout=15)
        if r.status_code in [200, 201]:
            print("✅ 内参已保存到 history")
            return True
        print(f"⚠️ 保存 history 失败: {r.text}")
        return False
    except Exception as e:
        print(f"⚠️ 保存 history 异常: {e}")
        return False

def main():
    print("🚀 开始执行多源情报流水线...")
    model = TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")

    articles = collect_articles()
    print(f"📦 多源抓取去重后共 {len(articles)} 条")

    inserted = 0
    new_articles = []
    fulltext_budget = 6

    for art in articles:
        title = art.get("title", "")
        if not title:
            continue

        try:
            check_url = f"{base_url}/news?title=eq.{urllib.parse.quote(title)}"
            r = session.get(check_url, headers=HEADERS, timeout=10)
            if r.status_code == 200 and r.json():
                continue
        except Exception:
            pass

        try:
            embedding = list(model.embed([title]))[0].tolist()
        except Exception as e:
            print(f"⚠️ 向量失败: {e}")
            continue

        is_cn = art.get("lang", "").startswith("zh")
        summary, entities, topic_tag, region_tag = analyze_with_ai(title, is_cn)

        content_for_news = title
        if fulltext_budget > 0 and art.get("url"):
            try:
                txt, st_code = cache_article_content(art.get("url"), title)
                if txt:
                    content_for_news = txt[:2000]
                fulltext_budget -= 1
            except Exception as e:
                print(f"⚠️ 正文缓存失败: {e}")

        payload = {
            "title": title,
            "content": content_for_news,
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
            r = session.post(f"{base_url}/news", headers=HEADERS, json=payload, timeout=12)
            if r.status_code in [200, 201]:
                inserted += 1
                new_articles.append(art)
                print(f"✅ 入库: [{topic_tag}/{region_tag}] {title[:30]}")
            else:
                print(f"❌ 入库失败({r.status_code}): {r.text[:160]}")
        except Exception as e:
            print(f"❌ 入库异常: {e}")
        time.sleep(0.5)

    print(f"🎉 新入库 {inserted} 条")

    recent = fetch_recent_news(30)
    pool = recent if recent else new_articles
    report = generate_daily_brief(pool)

    if report and not report.startswith("未配置"):
        topic = f"[每日内参][全球+国内综合] 全球政军与国内政经深度内参 {datetime.now().strftime('%Y-%m-%d')}"
        save_history(topic, report)
        short = report[:1000] + "\n\n...(完整版请登录指挥中心查看)" if len(report) > 1000 else report
        send_wecom(
            f"### 📅 每日深度内参 ({datetime.now().strftime('%Y-%m-%d')})\n\n{short}\n\n[打开情报中心]({SITE_URL})"
        )
    else:
        print("⚠️ 本次未生成有效内参，跳过保存与推送")

    print("🔔 检查判断台账到期回测提醒...")
    due = check_due_assessments()
    print(f"到期待验证判断数：{len(due)}")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        err = f"### ⚠️ 情报流水线运行失败\n> 时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n> 错误：{str(e)[:500]}\n\n[查看 Actions](https://github.com/feng08-tech/ai-news-agent/actions)"
        send_wecom(err)
        raise
