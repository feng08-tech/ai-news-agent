import os
import time
import requests
import xml.etree.ElementTree as ET
import urllib.parse
from datetime import datetime
from fastembed import TextEmbedding
from openai import OpenAI
import json

# 1. 获取环境变量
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

def fetch_google_news():
    keyword = "military exercise OR defense OR navy OR drone OR Iran"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(keyword)}&hl=en-US&gl=US&ceid=US:en"
    print(f"🔍 正在抓取: {keyword}...")
    try:
        res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        if res.status_code != 200: return []
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item")[:15]: 
            pub_date = item.findtext("pubDate")
            try: formatted_time = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d %H:%M")
            except: formatted_time = pub_date
            articles.append({
                "title": item.findtext("title"),
                "url": item.findtext("link"),
                "seendate": formatted_time,
                "domain": "Google News",
                "language": "en",
                "sourcecountry": "Global"
            })
        return articles
    except Exception as e:
        print(f"❌ 抓取失败: {e}")
        return []

def analyze_with_ai(title):
    if not DEEPSEEK_API_KEY: return "未配置 Key", []
    ai_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    prompt = f"分析以下新闻：\n{title}\n输出JSON格式：{{\"summary\": \"50字中文摘要\", \"entities\": [{{\"text\": \"实体\", \"label\": \"ORG/PERSON/LOC\"}}]}}"
    try:
        resp = ai_client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3, timeout=20 
        )
        content = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "").strip()
        data = json.loads(content)
        return data.get("summary", ""), data.get("entities", [])
    except Exception as e:
        print(f"⚠️ AI 分析失败: {e}")
        return "", []

# 生成每日早报并推送
def generate_and_push_daily_report(articles):
    print("-" * 30)
    print("进入早报生成与推送流程...")
    
    if not WECOM_WEBHOOK:
        print("❌ 警告：未获取到 WECOM_WEBHOOK，请检查 GitHub Secrets 配置！")
        return
    if not articles:
        print("⚠️ 警告：今天没有新入库的文章，跳过推送。")
        return

    print(f"📝 正在调用 AI 撰写早报 (基于 {len(articles)} 条新新闻)...")
    ai_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    
    news_text = "\n".join([f"- {art['title']}" for art in articles[:10]])
    prompt = f"你是一名高级情报分析主管。今天抓取到了以下重要军政新闻，请写一份300字以内的《今日全球军政内参》。要求：分段清晰，分为【核心动向】与【潜在风险研判】。\n\n今日新闻：\n{news_text}"
    
    try:
        resp = ai_client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.4, timeout=30
        )
        report_text = resp.choices[0].message.content
    except Exception as e:
        print(f"❌ 大模型生成早报失败: {e}")
        return
        
    # 【防拒收修复】限制长度，防止超过企业微信的 2048 字节限制
    if len(report_text) > 1000:
        report_text = report_text[:1000] + "\n\n...(内容过长已截断)"
    
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "content": f"### 📅 全球军政内参 ({datetime.now().strftime('%Y-%m-%d')})\n\n{report_text}"
        }
    }
    
    try:
        print("📤 正在向企业微信发送请求...")
        res = requests.post(WECOM_WEBHOOK, json=payload, timeout=10)
        res_json = res.json()
        if res_json.get("errcode") == 0:
            print("✅ 每日早报已成功推送到企业微信！")
        else:
            print(f"❌ 企业微信接口报错: {res.text}")
    except Exception as e:
        print(f"❌ 推送网络异常: {e}")

def run():
    articles = fetch_google_news()
    print(f"📦 获取到 {len(articles)} 条原始数据。")
    inserted = 0
    new_articles = []
    
    for art in articles:
        title = art.get("title", "")
        if not title: continue
        
        try:
            check_res = requests.get(f"{base_url}/news?title=eq.{urllib.parse.quote(title)}", headers=HEADERS, timeout=10)
            if check_res.status_code == 200 and check_res.json():
                continue
        except: pass
        
        print(f"📝 处理: {title[:20]}...")
        try:
            embedding = list(model.embed([title]))[0].tolist()
        except: continue
            
        summary, entities = analyze_with_ai(title)
        
        payload = {
            "title": title, "content": title, "embedding": embedding,
            "summary": summary, "entities": entities, 
            "source": art.get("domain") or "Google News", "url": art.get("url", ""),
            "lang": art.get("language", ""), "region": art.get("sourcecountry", ""),
            "published_at": art.get("seendate", ""),
        }
        
        try:
            res = requests.post(f"{base_url}/news", headers=HEADERS, json=payload, timeout=10)
            if res.status_code in [200, 201]:
                inserted += 1
                new_articles.append(art)
        except: pass
            
    print(f"🎉 任务完成，共入库 {inserted} 条。")
    
    # 触发早报生成
    generate_and_push_daily_report(new_articles)

if __name__ == "__main__":
    run()
