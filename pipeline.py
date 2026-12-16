import os
import sys
import time
import urllib.parse
from datetime import datetime
from jobs import intel_core as core

def print_env_diag():
    print("🔍 环境变量检查：", flush=True)
    print("  SUPABASE_URL :", bool(os.environ.get("SUPABASE_URL")), flush=True)
    print("  SUPABASE_KEY :", bool(os.environ.get("SUPABASE_KEY")), flush=True)
    print("  DEEPSEEK_KEY :", bool(os.environ.get("DEEPSEEK_API_KEY")), flush=True)
    print("  WECOM_WEBHOOK:", bool(os.environ.get("WECOM_WEBHOOK")), flush=True)
    print("  SITE_URL     :", os.environ.get("SITE_URL") or "(使用默认)", flush=True)

def main():
    print("🚀 启动全自动多源情报流水线...", flush=True)
    core.init_runtime()
    print_env_diag()

    if not core.BASE_URL or not core.HEADERS.get("apikey"):
        raise RuntimeError("❌ 缺少 SUPABASE_URL 或 SUPABASE_KEY，请检查 GitHub Secrets")

    if not core.WECOM_WEBHOOK:
        print("⚠️ 未检测到 WECOM_WEBHOOK，本次不会推送微信，请检查 GitHub Secrets 与 main.yml 的 env 传值", flush=True)

    print("⏳ 加载向量模型...", flush=True)
    model = core.get_embedding_model()
    if model is None:
        print("⚠️ 向量模型加载失败，继续执行抓取与摘要...", flush=True)

    print("🔍 开始多源抓取...", flush=True)
    articles = core.collect_articles()
    print(f"📦 多源抓取去重后共 {len(articles)} 条", flush=True)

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
                print(f"⏭️ 跳过重复: {title[:30]}", flush=True)
                continue
        except Exception:
            pass

        try:
            if model is not None:
                embedding = list(model.embed([title]))[0].tolist()
            else:
                embedding = []
        except Exception as e:
            print(f"⚠️ 向量计算失败: {e}", flush=True)
            continue

        is_cn = art.get("lang", "").startswith("zh")
        try:
            summary, entities, topic_tag, region_tag, title_zh = core.analyze_with_ai(title, is_cn)
        except Exception as e:
            print(f"⚠️ AI 分析失败: {e}", flush=True)
            summary, entities, topic_tag, region_tag, title_zh = title[:80], [], "其他", "全球", title

        content_for_news = title
        if fulltext_budget > 0 and art.get("url"):
            try:
                txt, st_code = core.fetch_article_content_with_cache(art.get("url"), title)
                if txt:
                    content_for_news = txt[:2000]
                fulltext_budget -= 1
            except Exception as e:
                print(f"⚠️ 正文缓存预热失败: {e}", flush=True)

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
                art["topic_tag"] = topic_tag
                art["region_tag"] = region_tag
                art["summary"] = summary
                art["title_zh"] = title_zh
                new_articles.append(art)
                print(f"✅ 入库: [{topic_tag}/{region_tag}] {title_zh[:35]}", flush=True)
            else:
                print(f"❌ 入库失败({r.status_code}): {r.text[:160]}", flush=True)
        except Exception as e:
            print(f"❌ 入库异常: {e}", flush=True)
        time.sleep(0.5)

    print(f"🎉 本轮新入库 {inserted} 条", flush=True)

    recent = core.fetch_recent_news(40)
    pool_source = recent if recent else new_articles
    print(f"📚 用于推送与内参的池子共 {len(pool_source)} 条", flush=True)

    # 1. 突发警报 + 订阅命中推送
    print("⚡ 检查突发警报与专题订阅命中...", flush=True)
    try:
        burst_cnt, sub_cnt = core.push_burst_and_subscription_alerts(pool_source[:30])
        print(f"突发警报推送：{burst_cnt} 条 | 订阅命中推送：{sub_cnt} 条", flush=True)
    except Exception as e:
        print(f"⚠️ 突发/订阅推送异常: {e}", flush=True)

    # 2. 三范围每日内参
    scopes = ["🌍 全球+国内综合", "🌍 全球军政与地缘战略", "🇨🇳 国内政经与战略动态"]
    push_parts = [f"### 📅 每日情报深度内参 ({datetime.now().strftime('%Y-%m-%d')})"]
    any_report = False

    for scope in scopes:
        print(f"🧠 正在生成内参范围：{scope}", flush=True)
        try:
            pool = core.build_daily_news_pool(scope, existing_news=pool_source)
            report = core.generate_deep_daily_report(pool, scope)
            if report and not report.startswith("⚠️"):
                any_report = True
                core.save_deep_report_to_history(report, scope)
                short = report[:350] + ("..." if len(report) > 350 else "")
                push_parts.append(f"\n**{scope}**\n{short}")
                print(f"✅ 内参生成成功：{scope}", flush=True)
            else:
                print(f"⚠️ 范围 {scope} 生成失败或为空", flush=True)
        except Exception as e:
            print(f"❌ 范围 {scope} 生成异常: {e}", flush=True)

    # 3. 自动日本专题深度内参
    print("🇯🇵 正在生成日本专题深度内参...", flush=True)
    try:
        jp_items = [it for it in pool_source if it.get("region_tag") == "日本" or it.get("topic_tag") == "日本动态"]
        if len(jp_items) < 5:
            jp_fresh = core.fetch_japan_comprehensive()
            seen = {str(x.get("url") or x.get("title")) for x in jp_items}
            for x in jp_fresh:
                k = str(x.get("url") or x.get("title"))
                if k not in seen:
                    jp_items.append(x)
                    seen.add(k)
        if jp_items:
            jp_report = core.generate_japan_report(jp_items[:25])
            if jp_report and not jp_report.startswith("⚠️"):
                core.save_deep_report_to_history(jp_report, "🇯🇵 日本全动态")
                jp_short = jp_report[:320] + ("..." if len(jp_report) > 320 else "")
                push_parts.append(f"\n**🇯🇵 日本专题深度内参**\n{jp_short}")
                print(f"✅ 日本专题内参生成成功，共参考 {len(jp_items[:25])} 条", flush=True)
            else:
                print("⚠️ 日本专题内参生成失败", flush=True)
        else:
            print("⚠️ 暂无可用于生成日本专题内参的情报", flush=True)
    except Exception as e:
        print(f"❌ 日本专题内参异常: {e}", flush=True)

    if any_report or len(push_parts) > 1:
        push_parts.append(f"\n[打开情报指挥中心查看完整版]({core.SITE_URL})")
        res = core.send_to_wecom("\n".join(push_parts))
        print(f"📱 每日内参+日本专题微信推送结果：{res}", flush=True)
    else:
        print("⚠️ 所有内参均未成功生成，跳过微信推送", flush=True)

    # 4. 判断台账到期提醒
    try:
        due_rows, pending_cnt = core.get_due_ledger_summary(notified_only=True)
        print(f"🔔 判断台账：待验证 {pending_cnt} 条，本次未提醒到期 {len(due_rows)} 条", flush=True)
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
            res2 = core.send_to_wecom("\n".join(lines))
            print(f"📱 判断到期提醒推送结果：{res2}", flush=True)
            for row in due_rows:
                if row.get("id"):
                    core.mark_ledger_notified(row["id"])
    except Exception as e:
        print(f"⚠️ 判断台账到期检查异常: {e}", flush=True)

    print("✅ 流水线全部执行完毕", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"❌ 流水线顶层异常: {e}", flush=True)
        try:
            core.send_to_wecom(
                f"### ⚠️ 情报流水线运行失败\n"
                f"> 时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
                f"> 错误：{str(e)[:500]}\n\n"
                f"[查看 Actions](https://github.com/feng08-tech/ai-news-agent/actions)"
            )
        except Exception:
            pass
        sys.exit(1)
