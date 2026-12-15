import os
import time
import urllib.parse
from datetime import datetime
from jobs import intel_core as core

core.init_runtime()

def main():
    print("🚀 启动全自动多源情报流水线...")
    model = core.get_embedding_model()
    articles = core.collect_articles()
    print(f"📦 多源抓取去重后共 {len(articles)} 条")

    inserted = 0
    new_articles = []
    fulltext_budget = 6

    for art in articles:
        title = art.get("title", "")
        if not title:
            continue
        try:
            check_url = f"{core.BASE_URL}/news?title=eq.{urllib.parse.quote(title)}"
            r = core.SESSION.get(check_url, headers=core.HEADERS, timeout=10)
            if r.status_code == 200 and r.json():
                continue
        except Exception:
            pass

        try:
            embedding = list(model.embed([title]))[0].tolist()
        except Exception as e:
            print(f"⚠️ 向量计算失败: {e}")
            continue

        is_cn = art.get("lang", "").startswith("zh")
        summary, entities, topic_tag, region_tag, title_zh = core.analyze_with_ai(title, is_cn)

        content_for_news = title
        if fulltext_budget > 0 and art.get("url"):
            try:
                txt, st_code = core.fetch_article_content_with_cache(art.get("url"), title)
                if txt:
                    content_for_news = txt[:2000]
                fulltext_budget -= 1
            except Exception as e:
                print(f"⚠️ 正文缓存预热失败: {e}")

        payload = {
            "title": title,
            "title_zh": title_zh,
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
            r = core.SESSION.post(f"{core.BASE_URL}/news", headers=core.HEADERS, json=payload, timeout=12)
            if r.status_code in [200, 201]:
                inserted += 1
                new_articles.append(art)
                print(f"✅ 入库: [{topic_tag}/{region_tag}] {title_zh[:35]}")
            else:
                print(f"❌ 入库失败({r.status_code}): {r.text[:160]}")
        except Exception as e:
            print(f"❌ 入库异常: {e}")
        time.sleep(0.5)

    print(f"🎉 本轮新入库 {inserted} 条")

    recent = core.fetch_recent_news(40)
    pool_source = recent if recent else new_articles

    scopes = ["🌍 全球+国内综合", "🌍 全球军政与地缘战略", "🇨🇳 国内政经与战略动态"]
    push_parts = [f"### 📅 每日情报深度内参 ({datetime.now().strftime('%Y-%m-%d')})"]
    any_report = False

    for scope in scopes:
        print(f"🧠 正在生成内参范围：{scope}")
        pool = core.build_daily_news_pool(scope, existing_news=pool_source)
        report = core.generate_deep_daily_report(pool, scope)
        if report and not report.startswith("⚠️"):
            any_report = True
            core.save_deep_report_to_history(report, scope)
            short = report[:450] + ("..." if len(report) > 450 else "")
            push_parts.append(f"\n**{scope}**\n{short}")
        else:
            print(f"⚠️ 范围 {scope} 生成失败或为空")

    if any_report:
        push_parts.append(f"\n[打开情报指挥中心查看完整版]({core.SITE_URL})")
        core.send_to_wecom("\n".join(push_parts))
    else:
        print("⚠️ 三份内参均未成功生成，跳过微信推送")

    due_rows, pending_cnt = core.get_due_ledger_summary(notified_only=True)
    print(f"🔔 判断台账：待验证 {pending_cnt} 条，本次未提醒到期 {len(due_rows)} 条")
    if due_rows:
        lines = [f"### 🔔 判断台账到期回测提醒 ({datetime.now().strftime('%Y-%m-%d')})", ""]
        for idx, row in enumerate(due_rows[:5], 1):
            title = str(row.get("title", ""))[:80]
            conf = row.get("confidence", "")
            win = row.get("time_window", "")
            lines.append(f"{idx}. **{title}**（置信度：{conf or '未知'} | 窗口：{win or '未知'}）")
        lines.append("")
        lines.append(f"共 {len(due_rows)} 条判断已到期，请登录判断台账更新验证状态或延后提醒。")
        lines.append(f"[打开判断台账]({core.SITE_URL})")
        core.send_to_wecom("\n".join(lines))
        for row in due_rows:
            if row.get("id"):
                core.mark_ledger_notified(row["id"])

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        err = (
            f"### ⚠️ 情报流水线运行失败\n"
            f"> 时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
            f"> 错误：{str(e)[:500]}\n\n"
            f"[查看 Actions](https://github.com/feng08-tech/ai-news-agent/actions)"
        )
        core.send_to_wecom(err)
        raise
