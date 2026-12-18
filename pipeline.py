import os
import sys
import time
import urllib.parse
from datetime import datetime
from jobs import intel_core as core


def main():
    core.init_runtime()
    print("🚀 启动军事装备位置+调动+预测流水线...", flush=True)
    model = core.get_embedding_model()

    queries = [
        ('(aircraft carrier OR carrier strike group OR warship OR destroyer OR submarine OR fighter jet OR missile OR troop deployment OR military movement OR naval exercise) when:1d', False, "军事装备-英文"),
        ('全球 (航母 OR 舰艇 OR 驱逐舰 OR 潜艇 OR 战机 OR 导弹 OR 军演 OR 军事部署 OR 军事调动 OR 部队调动 OR 武器交付) when:1d', True, "军事装备-中文"),
        ('(geopolitics OR military OR defense OR NATO OR Russia OR Ukraine OR Iran OR Israel OR Taiwan) when:1d', False, "Google News Global"),
        ('日本 (首相 OR 防卫省 OR 自卫队 OR 日美 OR 中日 OR 航母 OR 导弹) when:2d', True, "日本动态-中文"),
        ('中国 (政策 OR 经济 OR 国防部 OR 解放军 OR 台海 OR 航母 OR 导弹) when:1d', True, "国内综合资讯")
    ]
    merged = {}
    for q, is_cn, src in queries:
        for a in core.fetch_google_rss(q, is_cn=is_cn, max_records=6, source_name=src):
            k = str(a.get("url") or a.get("title")).strip()
            if k and k not in merged:
                merged[k] = a
        time.sleep(1)

    articles = list(merged.values())[:40]
    print(f"📦 抓取去重后 {len(articles)} 条", flush=True)

    inserted = 0
    for art in articles:
        title = art.get("title", "")
        if not title:
            continue
        try:
            r = core.SESSION.get(f"{core.BASE_URL}/news?title=eq.{urllib.parse.quote(title)}", headers=core.HEADERS, timeout=10)
            if r.status_code == 200 and r.json():
                continue
        except Exception:
            pass
        try:
            embedding = list(model.embed([title]))[0].tolist()
        except Exception:
            continue

        is_cn = art.get("lang", "").startswith("zh")
        summary, entities, topic_tag, region_tag, title_zh, mil_info = core.analyze_with_ai(title, is_cn)

        payload = {
            "title": title,
            "title_zh": title_zh,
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
            "region_tag": region_tag,
            **mil_info
        }
        try:
            r = core.SESSION.post(f"{core.BASE_URL}/news", headers=core.HEADERS, json=payload, timeout=12)
            if r.status_code in [200, 201]:
                inserted += 1
                print(f"✅ 入库 [{topic_tag}] {title_zh[:30]} | {mil_info.get('mil_equip_name')} @ {mil_info.get('mil_location')}", flush=True)
        except Exception as e:
            print(f"❌ 入库异常: {e}", flush=True)
        time.sleep(0.4)

    print(f"🎉 本轮新入库 {inserted} 条", flush=True)

    pool = core.fetch_all_news(40)
    burst_cnt, sub_cnt = core.push_burst_and_subscription_alerts(pool[:30])
    print(f"⚡ 突发：{burst_cnt} | 订阅：{sub_cnt}", flush=True)

    push_parts = [f"### 📅 每日深度内参 ({datetime.now().strftime('%Y-%m-%d')})"]
    for scope in ["🌍 全球+国内综合", "🛳️ 全球航母/舰艇/导弹/战机当前位置与调动", "🇯🇵 日本全动态"]:
        if "日本" in scope:
            jp = [x for x in pool if x.get("region_tag") == "日本" or x.get("topic_tag") == "日本动态"]
            rep = core.generate_japan_report(jp[:25])
        elif "装备" in scope or "航母" in scope:
            mil = [x for x in pool if x.get("topic_tag") == "军事装备与调动" or x.get("mil_location")]
            rep = core.generate_deep_daily_report(mil[:30], scope)
        else:
            rep = core.generate_deep_daily_report(pool[:30], scope)
        if rep and not rep.startswith("⚠️"):
            core.save_deep_report_to_history(rep, scope)
            push_parts.append(f"\n**{scope}**\n{rep[:350]}...")
            print(f"✅ 内参成功：{scope}", flush=True)

    push_parts.append(f"\n[打开情报中心查看地图]({core.SITE_URL})")
    print(f"📱 微信推送结果：{core.send_to_wecom(chr(10).join(push_parts))}", flush=True)

    due, _ = core.get_due_ledger_summary(True)
    if due:
        lines = [f"### 🔔 判断台账到期 ({datetime.now().strftime('%Y-%m-%d')})"] + [f"- {r.get('title','')[:60]}（{r.get('confidence','')}）" for r in due[:5]] + [f"\n[打开台账]({core.SITE_URL})"]
        core.send_to_wecom("\n".join(lines))
        for r in due[:5]:
            if r.get("id"):
                core.mark_ledger_notified(r["id"])

    print("✅ 流水线执行完毕", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"❌ 顶层异常: {e}", flush=True)
        core.send_to_wecom(f"### ⚠️ 流水线失败\n> {str(e)[:400]}")
        sys.exit(1)
