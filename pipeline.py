import os
import time
import requests
import xml.etree.ElementTree as ET
import urllib.parse
from datetime import datetime
from fastembed import TextEmbedding
from openai import OpenAI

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

# 3. 抓取 Google News RSS
def fetch_google_news():
    # 【核心修改】把关键词改成了伊朗相关的
    keyword = "Iran OR IRGC OR Tehran OR military exercise"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(keyword)}&hl=en-US&gl=US&ceid=US:en"
    print(f"🔍 正在抓取: {keyword}...")
    try:
        res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        if res.status_code != 200:
            return []
        root = ET.fromstring(res.content)
        articles = []
        for item in root.findall(".//item")[:15]: 
            pub_date = item.findtext("pubDate")
            try: 
                formatted_time = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d %H:%M")
            except: 
                formatted_time = pub_date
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

# 4. 调用 AI 生成摘要
def analyze_with_ai(title):
    if not DEEPSEEK_API_KEY:
        return "未配置 DeepSeek Key", []
    ai_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    
    prompt = f"""
    你是一个情报分析师。请分析以下英文新闻标题：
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
        import json
        data = json.loads(content)
        return data.get("summary", ""), data.get("entities", [])
    except Exception as e:
        print(f"⚠️ AI 分析失败: {e}")
        return "AI 分析超时或失败", []

# 5. 主流程
def run():
    articles = fetch_google_news()
    print(f"📦 获取到 {len(articles)} 条原始数据。")
    inserted = 0
    
    for art in articles:
        title = art.get("title", "")
        if not title: continue
        
        try:
            safe_title = urllib.parse.quote(title)
            check_url = f"{base_url}/news?title=eq.{safe_title}"
            check_res = requests.get(check_url, headers=HEADERS, timeout=10)
            if check_res.status_code == 200 and check_res.json():
                print(f"⏭️ 跳过重复: {title[:20]}...")
                continue
        except Exception as e:
            pass
        
        print(f"📝 处理: {title[:20]}...")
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
            "source": art.get("domain") or "Google News",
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
            
    print(f"🎉 任务完成，共入库 {inserted} 条。")

if __name__ == "__main__":
    run()
