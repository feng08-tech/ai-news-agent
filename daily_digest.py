import os
import sys
import traceback
from datetime import datetime

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

DEFAULT_SITE_URL = "https://feng-aieditor.streamlit.app"
os.environ.setdefault("SITE_URL", DEFAULT_SITE_URL)

from jobs import intel_core as core
from jobs import alert_runner as alert

try:
    from jobs import event_dedup
except Exception:
    event_dedup = None

FORCE_PUSH = str(os.environ.get("FORCE_PUSH", "false")).strip().lower() in ("1", "true", "yes")


def load_env():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(ROOT_DIR, ".env"))
    except Exception:
        pass
    if not os.environ.get("SITE_URL"):
        os.environ["SITE_URL"] = DEFAULT_SITE_URL
    if not getattr(core, "SITE_URL", ""):
        try:
            core.SITE_URL = os.environ["SITE_URL"]
        except Exception:
            pass


def get_recent_items(items, hours=24):
    now_ts = datetime.now().timestamp()
    for h in (hours, 48, 72):
        cutoff = now_ts - h * 3600
        recent = []
        for it in items or []:
            try:
                t = core.item_time(it)
                if t and t.timestamp() >= cutoff:
                    recent.append(it)
            except Exception:
                continue
        if recent:
            if h != hours:
                print(f"ℹ️ 近 {hours} 小时无数据，回退到近 {h} 小时。", flush=True)
            return recent[:40]
    return (items or [])[:30]


def send_daily_digest(recent):
    today_key = f"daily_digest|{datetime.now().strftime('%Y-%m-%d')}"
    if not FORCE_PUSH:
        try:
            if core.was_pushed(today_key):
                print("ℹ️ 今日摘要已推送过，跳过。", flush=True)
                return False
        except Exception:
            pass
    if not recent:
        print("ℹ️ 暂无情报可用于每日摘要。", flush=True)
        return False

    prefix = "【强制测试】" if FORCE_PUSH else ""
    lines = [
        f"### 🌍 {prefix}每日全球政军情报摘要 ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
        "",
    ]
    for i, it in enumerate(recent[:10], 1):
        title = str(it.get("title_zh") or it.get("title") or "").strip()
        summary = str(it.get("summary") or "").strip()[:110]
        size = int(it.get("_cluster_size") or 1)
        tag = f"（合并 {size} 源）" if size > 1 else ""
        if title:
            lines.append(f"{i}. **{title}**{tag}")
            if summary:
                lines.append(f"   - {summary}")
    lines.append("")
    site_url = getattr(core, "SITE_URL", "") or os.environ.get("SITE_URL", DEFAULT_SITE_URL)
    lines.append(f"[打开指挥中心]({site_url})")

    res = alert.send_wecom_safe("\n".join(lines))
    print(f"📨 每日摘要推送: {res}", flush=True)
    if res == "success":
        try:
            log_key = today_key if not FORCE_PUSH else f"{today_key}|force|{int(datetime.now().timestamp())}"
            core.log_push(log_key, "每日摘要", "daily_digest_force" if FORCE_PUSH else "daily_digest")
        except Exception:
            pass
        return True
    return False


def main():
    load_env()
    print(f"=== 每日推送开始 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===", flush=True)
    if FORCE_PUSH:
        print("🧪 FORCE_PUSH=true：忽略去重，最多测试 3 条。", flush=True)

    webhook = os.environ.get("WECOM_WEBHOOK", "").strip()
    if not webhook:
        print("❌ WECOM_WEBHOOK 未配置！请在 GitHub Actions Secrets 或 .env 中设置。", flush=True)
        sys.exit(1)

    print(
        f"🔑 环境检查：WECOM={'OK' if webhook else 'MISSING'} | "
        f"SUPABASE_URL={'OK' if os.environ.get('SUPABASE_URL') else 'MISSING'} | "
        f"DEEPSEEK={'OK' if os.environ.get('DEEPSEEK_API_KEY') else 'MISSING'} | "
        f"SITE_URL={os.environ.get('SITE_URL', '') or 'EMPTY'}",
        flush=True,
    )

    try:
        core.init_runtime()
    except Exception as e:
        print(f"⚠️ init_runtime 异常: {e}", flush=True)

    items = []
    try:
        items = core.fetch_all_news(120) or []
    except Exception as e:
        print(f"⚠️ fetch_all_news(120) 失败: {e}", flush=True)
        try:
            items = core.fetch_all_news(80) or []
        except Exception as e2:
            print(f"⚠️ fetch_all_news(80) 也失败: {e2}", flush=True)
            items = []

    recent_raw = get_recent_items(items, hours=24)
    print(f"📥 本次待处理情报: {len(recent_raw)} 条（总抓取 {len(items)} 条）", flush=True)

    recent = recent_raw
    if event_dedup and recent_raw:
        try:
            recent = event_dedup.dedup_for_push(recent_raw, threshold=0.58, time_window_hours=48)
            print(f"🧩 事件聚类：原始 {len(recent_raw)} -> {len(recent)} 条", flush=True)
        except Exception as e:
            print(f"⚠️ 事件聚类失败，回退原始列表: {e}", flush=True)
            recent = recent_raw

    try:
        send_daily_digest(recent[:3] if FORCE_PUSH else recent)
    except Exception:
        print("⚠️ 每日摘要推送异常:\n" + traceback.format_exc(), flush=True)

    try:
        push_items = recent[:3] if FORCE_PUSH else recent
        b, s = alert.push_burst_and_subscription_alerts_v2(push_items)
        print(f"✅ 突发推送 {b} 条，订阅推送 {s} 条", flush=True)
    except Exception:
        print("⚠️ 订阅推送异常:\n" + traceback.format_exc(), flush=True)

    try:
        due, pending = alert.check_and_notify_due_ledger()
        print(f"✅ 台账到期提醒 {due} 条，待验证 {pending} 条", flush=True)
    except Exception:
        print("⚠️ 台账提醒异常:\n" + traceback.format_exc(), flush=True)

    print("=== 每日推送结束 ===", flush=True)


if __name__ == "__main__":
    main()
