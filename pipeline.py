import os
import time
import requests
import xml.etree.ElementTree as ET
import urllib.parse
import re
from datetime import datetime
from fastembed import TextEmbedding
from openai import OpenAI
import json

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
WECOM_WEBHOOK = os.environ.get("WECOM_WEBHOOK", "").strip()

if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError("❌ 缺少 SUPABASE_URL 或 SUPABASE_KEY 环境变量")

clean_url = SUPABASE_URL.rstrip('/')
if clean_url.startswith("http"):
    domain = clean_url.replace("https://", "").replace("http://", "").split("/")[0]
    base_url = f"https://{domain}/rest/v1"
else:
    base_url = f"https://{clean_url}/rest/v1"

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}

print("⏳ 加载多语言向量模型...")
model = TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")

# 过滤无关体育/娱乐噪声
NOISE_WORDS = [
    "football", "nfl", "nba", "army navy game", "army-navy", "olympic",
    "soccer", "basketball", "baseball", "hockey", "tennis", "golf",
    "橄榄球", "足球", "篮球", "网球", "高尔夫", "奥运", "娱乐", "明星", "综艺"
]

def is_noise(title: str) -> bool:
    lower = title.lower()
    return any(w in lower for w in NOISE_WORDS)

def fetch_domestic_news():
    # 聚焦国内政策、经济、科技、军事、外交、社会等各类信息
    keyword = "中国 (政策 OR 经济 OR 科技 OR 军事 OR 外交 OR 解放军 OR 国务院 OR 产业 OR 社会)"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(keyword)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    print(f"🔍 正在抓取国内综合资讯: {keyword}...")
    try:
        res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        if res.status_code != 200:
            print(f"⚠️ 请求失败，状态码: {res.status_code}")
            return []
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item")[:20]:
            title = item.findtext("title") or ""
            if not title or is_noise(title):
                continue
            pub_date = item.findtext("pubDate")
            try:
                formatted_time = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d %H:%M")
            except Exception:
                formatted_time = pub_date or datetime.now().strftime("%Y-%m-%d %H:%M")
            articles.append({
                "title": title,
                "url": item.findtext("link") or "",
                "seendate": formatted_time,
                "domain": "国内综合资讯",
                "language": "zh-CN",
                "sourcecountry": "CN"
            })
        return articles
    except Exception as e:
        print(f"❌ 抓取失败: {e}")
        return []

def analyze_with_ai(title):
    if not DEEPSEEK_API_KEY:
        return title[:100], []
    ai_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    prompt = f"""请分析以下国内资讯标题：
"{title}"

请严格按以下 JSON 格式输出（不要包含 markdown 代码块符号，只要纯 JSON）：
{{
    "summary": "60字以内的中文核心摘要与简要判断",
    "entities": [{{"text": "实体名称", "label": "ORG/PERSON/LOC"}}]
}}"""
    try:
        resp = ai_client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            timeout=25
        )
        content = resp.choices[0].message.content.strip()
        content = content.replace("```json", "").replace("```", "").strip()
        data = json.loads(content)
        return data.get("summary", ""), data.get("entities", [])
    except Exception as e:
        print(f"⚠️ AI 分析失败: {e}")
        return title[:100], []

def generate_and_push_daily_report(articles):
    print("-" * 30)
    print("进入国内情报深度内参生成与推送流程...")

    if not articles:
        print("⚠️ 今天没有新入库的文章，跳过推送。")
        return

    if not DEEPSEEK_API_KEY:
        print("⚠️ 未配置 DEEPSEEK_API_KEY，无法生成深度内参。")
        return

    ai_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    today_str = datetime.now().strftime("%Y年%m月%d日")

    news_text = "\n".join([f"- [{art.get('seendate','')}] {art['title']}" for art in articles[:15]])
    prompt = f"""你是一名高级国内政经与战略情报分析主管。请严格基于以下今日抓取的国内综合资讯，撰写一份《国内政经与战略动态深度内参》（{today_str}）。

今日国内资讯：
{news_text}

要求：
1. 必须给出明确判断（标注置信度：高/中/低）及具体依据。
2. 分板块详细梳理：政策与治理、经济与产业、科技与安全、军事与外交/社会动态。
3. 给出短期/中期趋势推演与下一步关键观察指标。
"""
    try:
        resp = ai_client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            timeout=60
        )
        report_text = resp.choices[0].message.content
    except Exception as e:
        print(f"❌ 大模型生成早报失败: {e}")
        return

    # 保存到 history 表
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    history_payload = {
        "topic": f"[每日内参] 国内政经与战略动态深度内参 {datetime.now().strftime('%Y-%m-%d')}",
        "time": current_time,
        "summary": report_text
    }
    try:
        h_res = requests.post(f"{base_url}/history", headers=HEADERS, json=history_payload, timeout=15)
        if h_res.status_code in [200, 201]:
            print("✅ 深度内参已保存到 history 表")
        else:
            print(f"⚠️ 保存历史内参失败: {h_res.text}")
    except Exception as e:
        print(f"⚠️ 保存历史内参异常: {e}")

    # 推送到企业微信
    if not WECOM_WEBHOOK:
        print("❌ 未配置 WECOM_WEBHOOK，跳过微信推送")
        return
    short_text = report_text[:1200] + "\n\n...(完整版请登录指挥中心网页查看)" if len(report_text) > 1200 else report_text
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "content": f"### 📅 国内政经与战略动态内参 ({datetime.now().strftime('%Y-%m-%d')})\n\n{short_text}"
        }
    }
    try:
        res = requests.post(WECOM_WEBHOOK, json=payload, timeout=10)
        if res.json().get("errcode") == 0:
            print("✅ 每日早报已成功推送到企业微信！")
        else:
            print(f"❌ 企业微信接口报错: {res.text}")
    except Exception as e:
        print(f"❌ 推送网络异常: {e}")

def run():
    articles = fetch_domestic_news()
    print(f"📦 获取到 {len(articles)} 条国内原始资讯。")
    inserted = 0
    new_articles = []

    for art in articles:
        title = art.get("title", "")
        if not title:
            continue

        # 查重
        try:
            check_url = f"{base_url}/news?title=eq.{urllib.parse.quote(title)}"
            check_res = requests.get(check_url, headers=HEADERS, timeout=10)
            if check_res.status_code == 200 and check_res.json():
                print(f"⏭️ 跳过重复: {title[:25]}...")
                continue
        except Exception:
            pass

        print(f"📝 处理: {title[:25]}...")
        try:
            embedding = list(model.embed([title]))[0].tolist()
        except Exception as e:
            print(f"  ❌ 向量计算失败: {e}")
            continue

        summary, entities = analyze_with_ai(title)

        payload = {
            "title": title,
            "content": title,
            "embedding": embedding,
            "summary": summary,
            "entities": entities,
            "source": art.get("domain") or "国内综合资讯",
            "url": art.get("url", ""),
            "lang": art.get("language", "zh-CN"),
            "region": art.get("sourcecountry", "CN"),
            "published_at": art.get("seendate", ""),
        }

        try:
            res = requests.post(f"{base_url}/news", headers=HEADERS, json=payload, timeout=10)
            if res.status_code in [200, 201]:
                inserted += 1
                print("  ✅ 入库成功")
                new_articles.append(art)
            else:
                print(f"  ❌ 入库失败 ({res.status_code}): {res.text}")
        except Exception as e:
            print(f"  ❌ 入库请求异常: {e}")

    print(f"🎉 任务完成，共入库 {inserted} 条国内资讯。")

    if new_articles:
        generate_and_push_daily_report(new_articles)

if __name__ == "__main__":
    run()
