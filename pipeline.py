import os
import time
import json
import requests
from datetime import datetime
from supabase import create_client
from fastembed import TextEmbedding
from openai import OpenAI

# 1. 获取环境变量（由 GitHub Actions 自动注入）
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError("❌ 缺少 SUPABASE_URL 或 SUPABASE_KEY 环境变量")

client = create_client(SUPABASE_URL, SUPABASE_KEY)

# 2. 初始化轻量级向量模型
print("⏳ 加载向量模型 fastembed...")
model = TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")

# 3. 抓取 GDELT
def fetch_gdelt():
    url = "https://api.gdeltproject.org/api/v2/doc/doc"
    params = {"query": "military exercise", "mode": "artlist", "maxrecords": 15, "format": "json", "timespan": "1440"}
    print("🔍 正在抓取 GDELT...")
    try:
        res = requests.get(url, params=params, timeout=20)
        if res.status_code == 200:
            return res.json().get("articles", [])
        print(f"⚠️ GDELT 返回状态码: {res.status_code}")
        return []
    except Exception as e:
        print(f"❌ 抓取失败: {e}")
        return []

# 4. 调用 AI 生成摘要
def generate_summary(title, content):
    if not DEEPSEEK_API_KEY:
        return ""
    ai_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    prompt = f"请阅读以下新闻并输出50字以内的核心情报摘要。不要废话：\n标题：{title}\n正文：{content}"
    try:
        resp = ai_client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3
        )
        return resp.choices[0].message.content.strip()
    except:
        return ""

# 5. 主流程
def run():
    articles = fetch_gdelt()
    inserted = 0
    
    for art in articles:
        title = art.get("title", "")
        if not title: continue
        
        # 查重：简化的查重，只查标题
        try:
            exist = client.table("news").select("id").eq("title", title).execute()
            if exist.data:
                continue
        except: pass
        
        print(f"📝 处理: {title[:20]}...")
        # 提取 384 维向量
        embedding = list(model.embed([title]))[0].tolist()
        # 生成摘要
        summary = generate_summary(title, title)
        
        payload = {
            "title": title,
            "content": title,
            "embedding": embedding,
            "summary": summary,
            "source": art.get("domain", ""),
            "url": art.get("url", ""),
            "lang": art.get("language", ""),
            "region": art.get("sourcecountry", ""),
            "published_at": art.get("seendate", ""),
        }
        
        try:
            client.table("news").insert(payload).execute()
            inserted += 1
            print(f"  ✅ 入库成功")
        except Exception as e:
            print(f"  ❌ 入库失败: {e}")
            
    print(f"🎉 任务完成，共入库 {inserted} 条。")

if __name__ == "__main__":
    run()
