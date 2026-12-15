import os
import re
import json
import time
import requests
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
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

# 噪声过滤：避免体育/娱乐混入情报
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
            title = item.findtext("title") or ""
            title = title.replace("\n", " ").strip()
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
    # 多源配置：全球 / 日本 / 国内 / 官方智库
    queries = [
        # 全球军政与地缘
        ('(geopolitics OR military OR defense OR NATO OR Russia OR Ukraine OR Iran OR Israel OR Taiwan OR "South China Sea") when:1d', False, "Google News Global"),
        ('(global economy OR inflation OR tariffs OR semiconductor OR "AI chips" OR energy OR oil OR OPEC) when:1d', False, "Google News Global"),
        # 日本全动态
        ('日本 (首相 OR 自民党 OR 内阁 OR 防卫省 OR 自卫队 OR 日美 OR 中日 OR 央行 OR 经济 OR 外交) when:2d', True, "日本动态-中文"),
        ('(Japan OR Tokyo OR "Japanese government" OR "Self-Defense Forces" OR "Bank of Japan") (policy OR defense OR military OR economy OR diplomacy OR China OR US) when:2d', False, "日本动态-英文"),
        # 国内
        ('中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会) when:1d', True, "国内综合资讯"),
        # 官方/智库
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

def send_wecom(markdown_content: str):
    if not WECOM_WEBHOOK:
        print("⚠️ 未配置 WECOM_WEBHOOK，跳过微信推送")
        return False
    try:
        content = str(markdown_content)[:1200]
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

def fetch_recent_news(limit=30):
    try:
        r = session.get(f"{base_url}/news?select=*&order=published_at.desc&limit={limit}", headers=HEADERS, timeout=12)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []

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
            messages=[{"role": "system", "content": "你是资深情报研判主管。"}, {"role": "user", "content": prompt}],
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

    for art in articles:
        title = art.get("title", "")
        if not title:
            continue

        # 查重
        try:
            check_url = f"{base_url}/news?title=eq.{urllib.parse.quote(title)}"
            r = session.get(check_url, headers=HEADERS, timeout=10)
            if r.status_code == 200 and r.json():
                continue
        except Exception:
            pass

        # 向量
        try:
            embedding = list(model.embed([title]))[0].tolist()
        except Exception as e:
            print(f"⚠️ 向量失败: {e}")
            continue

        # AI 摘要 + 标签
        is_cn = art.get("lang", "").startswith("zh")
        summary, entities, topic_tag, region_tag = analyze_with_ai(title, is_cn)

        payload = {
            "title": title,
            "content": title,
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

    # 生成内参：本次新抓 + 最近库内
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

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        err = f"### ⚠️ 情报流水线运行失败\n> 时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n> 错误：{str(e)[:500]}\n\n[查看 Actions](https://github.com/feng08-tech/ai-news-agent/actions)"
        send_wecom(err)
        raise
