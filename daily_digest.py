import os, sys, traceback
from datetime import datetime, timedelta
from jobs import intel_core as core
from jobs import alert_runner as alert

def load_env():
    # GitHub Actions 直接使用 Secrets -> os.environ；本地可选 .env
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except Exception:
        pass

def main():
    load_env()
    print(f"=== 每日推送开始 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===", flush=True)
    webhook = os.environ.get("WECOM_WEBHOOK", "").strip()
    if not webhook:
        print("❌ WECOM_WEBHOOK 未配置！请在 GitHub Actions Secrets 或 .env 中设置。", flush=True)
        sys.exit(1)

    try:
        core.init_runtime()
    except Exception as e:
        print(f"⚠️ init_runtime 异常: {e}", flush=True)

    # 1) 抓取或读取最新情报
    items = []
    try:
        items = core.fetch_all_news(120) or []
    except Exception as e:
        print(f"⚠️ fetch_all_news 失败: {e}", flush=True)
        try: items = core.fetch_all_news(80) or []
        except Exception: pass

    # 只取近 24 小时，没有则取最新 20 条
    cutoff = datetime.now() - timedelta(days=1)
    recent = []
    for it in items:
        try:
            t = core.item_time(it)
            if t and t.replace(tzinfo=None) >= cutoff:
                recent.append(it)
        except Exception:
            pass
    if not recent:
        recent = items[:20]
    print(f"📥 本次待处理情报: {len(recent)} 条", flush=True)

    # 2) 每日摘要推送
    try:
        today_key = f"daily_digest|{datetime.now().strftime('%Y-%m-%d')}"
        already = False
        try: already = core.was_pushed(today_key)
        except Exception: already = False
        if not already and recent:
            lines = [f"### 🌍 每日全球政军情报摘要 ({datetime.now().strftime('%Y-%m-%d')})", ""]
            for i, it in enumerate(recent[:10], 1):
                t = str(it.get("title_zh") or it.get("title") or "").strip()
                s = str(it.get("summary") or "").strip()[:100]
                if t:
                    lines.append(f"{i}. **{t}**")
                    if s: lines.append(f"   - {s}")
            lines.append("")
            lines.append(f"[打开指挥中心]({getattr(core,'SITE_URL','')})")
            res = alert.send_wecom_safe("\n".join(lines))
            print(f"📨 每日摘要推送: {res}", flush=True)
            if res == "success":
                try: core.log_push(today_key, "每日摘要", "daily_digest")
                except Exception: pass
        else:
            print("ℹ️ 今日摘要已推送过或暂无情报。", flush=True)
    except Exception:
        print("⚠️ 每日摘要推送异常:\n" + traceback.format_exc(), flush=True)

    # 3) 突发 + 订阅推送
    try:
        b, s = alert.push_burst_and_subscription_alerts_v2(recent)
        print(f"✅ 突发推送 {b} 条，订阅推送 {s} 条", flush=True)
    except Exception:
        print("⚠️ 订阅推送异常:\n" + traceback.format_exc(), flush=True)

    # 4) 判断台账到期提醒
    try:
        due, pending = alert.check_and_notify_due_ledger()
        print(f"✅ 台账到期提醒 {due} 条，待验证 {pending} 条", flush=True)
    except Exception:
        print("⚠️ 台账提醒异常:\n" + traceback.format_exc(), flush=True)

    print("=== 每日推送结束 ===", flush=True)

if __name__ == "__main__":
    main()
