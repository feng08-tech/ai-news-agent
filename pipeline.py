import os
import time
import json
import requests
from datetime import datetime
from fastembed import TextEmbedding
from openai import OpenAI

# 1. 获取环境变量（由 GitHub Actions 自动注入）
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()

if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError("❌ 缺少 SUPABASE_URL 或 SUPABASE_KEY 环境变量")

# 处理 URL
clean_url = SUPABASE_URL.rstrip('/')
if clean_url.startswith("http"):
    domain = clean_url.replace("https://", "").replace("http://", "").split("/")[0]
    base_url = f"https://{domain}/rest/v1"
else:
    base_url = f"https://{clean_url}/rest/v1"

# 用 requests 原生请求头，完美兼容 sb_publishable_ 开头的密钥
HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation"
}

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
    except Exception as e:
        print(f"⚠️ AI 摘要生成失败: {e}")
        return ""

# 5. 主流程
def run():
    articles = fetch_gdelt()
    print(f"📦 获取到 {len(articles)} 条原始数据。")
    inserted = 0
    
    for art in articles:
        title = art.get("title", "")
        if not title: continue
        
        # 查重：简化的查重，只查标题
        try:
            check_url = f"{base_url}/news?title=eq.{requests.utils.quote(title)}"
            check_res = requests.get(check_url, headers=HEADERS, timeout=10)
            if check_res.status_code == 200 and check_res.json():
                print(f"⏭️ 跳过重复: {title[:20]}...")
                continue
        except Exception as e:
            print(f"⚠️ 查重请求异常: {e}")
        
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
            # 使用 REST API 插入
            res = requests.post(f"{base_url}/news", headers=HEADERS, json=payload, timeout=10)
            if res.status_code in [200, 201]:
                inserted += 1
                print(f"  ✅ 入库成功")
            else:
                print(f"  ❌ 入库失败 (状态码 {res.status_code}): {res.text}")
        except Exception as e:
            print(f"  ❌ 入库请求异常: {e}")
            
    print(f"🎉 任务完成，共入库 {inserted} 条。")

if __name__ == "__main__":
    run()
