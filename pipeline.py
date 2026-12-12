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

# 通用 RSS 抓取函数
def fetch_rss_source(url, source_name):
    headers = {"User-Agent": "Mozilla/5.0"}
    print(f"🔍 正在抓取: {source_name}...")
    try:
        res = requests.get(url, headers=headers, timeout=20)
        if res.status_code != 200:
            print(f"  ⚠️ {source_name} 返回状态码: {res.status_code}")
            return []
            
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item")[:10]: # 每个源最多取10条
            pub_date = item.findtext("pubDate")
            try: 
                formatted_time = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d %H:%M")
            except: 
                formatted_time = pub_date
            
            # 提取干净的标题（有些 RSS 带有 HTML 标签，需要清洗）
            title = item.findtext("title")
            if not title: continue
            
            articles.append({
                "title": title,
                "url": item.findtext("link"),
                "seendate": formatted_time,
                "domain": source_name,
                "language": "en",
                "sourcecountry": "Global"
            })
        return articles
    except Exception as e:
        print(f"❌ {source_name} 抓取失败: {e}")
        return []

def analyze_with_ai(title):
    if not DEEPSEEK_API_KEY:
        return "未配置 DeepSeek Key", []
    ai_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    
    prompt = f"""
    你是一个情报分析师。请分析以下新闻/推文标题：
    "{title}"
    
    请严格按以下 JSON 格式输出（不要包含任何 markdown 代码块符号，只要纯 JSON）：
    {{
        "summary": "50字以内的中文核心摘要",
        "entities": [{{"text": "实体名称", "label": "ORG/PERSON/LOC"}}]
    }}
    """
    try:
        resp = ai_client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            timeout=20 
        )
        content = resp.choices[0].message.content.strip()
        content = content.replace("```json", "").replace("```", "").strip()
        data = json.loads(content)
        return data.get("summary", ""), data.get("entities", [])
    except Exception as e:
        print(f"⚠️ AI 分析失败: {e}")
        return "AI 分析超时或失败", []

def run():
    all_articles = []
    
    # 【多源配置中心】：你可以在这里随意增减信源！
    # RSSHub 官方公共实例经常抽风，如果这里报错，可以在网上搜最新的 rsshub.app 替代实例
    sources = [
        # 1. Google News (覆盖全球各类新闻)
        {"url": "https://news.google.com/rss/search?q=Iran+OR+IRGC+OR+Tehran&hl=en-US&gl=US&ceid=US:en", "name": "Google News"},
        
        # 2. X平台（推特）的替代方案：通过 RSSHub 抓取著名军事 OSINT 博主的推文
        # 这里的 OSINTdefender 和 sentdefender 是推特上极其著名的情报分析账号
        {"url": "https://rsshub.app/twitter/user/sentdefender", "name": "X - @sentdefender"},
        
        # 3. Reddit 地缘政治与军事板块
        {"url": "https://www.reddit.com/r/geopolitics/.rss", "name": "Reddit - Geopolitics"},
        
        # 4. 顶尖专业军事智库：美国海军学会新闻网 (USNI)
        {"url": "https://news.usni.org/feed", "name": "USNI News"}
    ]

    # 抓取所有源
    for source in sources:
        articles = fetch_rss_source(source["url"], source["name"])
        all_articles.extend(articles)
        time.sleep(2) # 防止请求过快被拦截

    print(f"\n📦 总计获取到 {len(all_articles)} 条原始数据。")
    inserted = 0
    
    for art in all_articles:
        title = art.get("title", "")
        if not title: continue
        
        # 查重
        try:
            safe_title = urllib.parse.quote(title)
            check_url = f"{base_url}/news?title=eq.{safe_title}"
            check_res = requests.get(check_url, headers=HEADERS, timeout=10)
            if check_res.status_code == 200 and check_res.json():
                print(f"⏭️ 跳过重复: {title[:20]}...")
                continue
        except Exception as e:
            pass
        
        print(f"📝 处理: [{art['domain']}] {title[:20]}...")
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
            "source": art.get("domain", "Unknown"),
            "url": art.get("url", ""),
            "lang": art.get("language", ""),
            "region": art.get("sourcecountry", ""),
            "published_at": art.get("seendate", ""),
        }
        
        try:
            res = requests.post(f"{base_url}/news", headers=HEADERS, json=payload, timeout=10)
            if res.status_code in [200, 201]:
                inserted += 1
                print(f"  ✅ 入库成功")
            else:
                print(f"  ❌ 入库失败 ({res.status_code}): {res.text}")
        except Exception as e:
            print(f"  ❌ 入库请求异常: {e}")
            
    print(f"\n🎉 任务完成，共入库 {inserted} 条最新情报。")

if __name__ == "__main__":
    run()
