import os
import json
import time
import urllib.parse
from datetime import datetime
from jobs import intel_core as core

# ================= 预设专题订阅模板 =================
SUBSCRIPTION_TEMPLATES = {
    "日本全动态": {
        "name": "日本全动态（政军经外）",
        "keywords": "首相, 自民党, 防卫省, 自卫队, 日美同盟, 中日关系, 日本央行, 半导体, 丰田, 索尼",
        "topic_tags": "日本动态",
        "region_tags": "日本",
        "min_level_rank": 2,
        "auto_assess": True
    },
    "台海与南海局势": {
        "name": "台海与南海局势",
        "keywords": "台海, 台湾, 南海, 解放军, 军舰, 军演, 菲律宾, 美国海军",
        "topic_tags": "国内政经, 大国与欧美, 外交与高层",
        "region_tags": "中国, 欧美",
        "min_level_rank": 2,
        "auto_assess": True
    },
    "全球AI算力与半导体": {
        "name": "全球AI算力与半导体",
        "keywords": "AI, 芯片, 半导体, 算力, Nvidia, 英伟达, 台积电, 出口管制, 数据中心",
        "topic_tags": "AI与科技, 全球经济, 大国与欧美",
        "region_tags": "全球",
        "min_level_rank": 2,
        "auto_assess": True
    },
    "中东局势": {
        "name": "中东局势",
        "keywords": "伊朗, 以色列, 加沙, 红海, 胡塞, 叙利亚, 沙特, 原油, 霍尔木兹",
        "topic_tags": "中东局势",
        "region_tags": "中东",
        "min_level_rank": 2,
        "auto_assess": True
    },
    "国内政策与经济": {
        "name": "国内政策与经济",
        "keywords": "国务院, 发改委, 财政部, 央行, 外交部, 经济, 消费, 房地产, 产业政策",
        "topic_tags": "国内政经, 外交与高层",
        "region_tags": "中国",
        "min_level_rank": 2,
        "auto_assess": True
    },
    "全球经济与能源": {
        "name": "全球经济与能源",
        "keywords": "美联储, 通胀, 利率, 原油, OPEC, 能源, 供应链, 贸易, 关税",
        "topic_tags": "全球经济",
        "region_tags": "全球",
        "min_level_rank": 2,
        "auto_assess": True
    },
    "欧美大国博弈": {
        "name": "欧美大国博弈",
        "keywords": "美国, 白宫, 特朗普, 拜登, 北约, 欧盟, 制裁, 军援, 峰会",
        "topic_tags": "大国与欧美, 外交与高层",
        "region_tags": "欧美",
        "min_level_rank": 2,
        "auto_assess": True
    }
}

def list_templates():
    return list(SUBSCRIPTION_TEMPLATES.items())

def create_template_subscription(template_key, enabled=True, push_enabled=True):
    tpl = SUBSCRIPTION_TEMPLATES.get(template_key)
    if not tpl:
        return False
    return core.save_subscription(
        tpl["name"],
        tpl["keywords"],
        tpl["topic_tags"],
        tpl["region_tags"],
        tpl["min_level_rank"],
        push_enabled,
        enabled
    )

# ================= 订阅命中自动研判摘要 =================
def generate_alert_summary(item):
    """为订阅命中生成简短自动研判（限制调用）。"""
    key = os.environ.get("DEEPSEEK_API_KEY", core.DEEPSEEK_API_KEY)
    if not key:
        return ""
    title_zh = item.get("title_zh") or item.get("title", "")
    raw = item.get("title", "")
    summary = item.get("summary", "")
    ents = core.parse_entities(item.get("entities"))
    ent_text = ", ".join([str(e.get("text", "")) for e in ents[:5] if e.get("text")])
    prompt = f"""你是开源情报参谋。请基于以下新闻生成 100 字以内的自动研判摘要。
要求：明确影响与趋势判断，并标注置信度（高/中/低）；不要客套话。

【中文标题】{title_zh}
【原文标题】{raw}
【已有摘要】{summary or "无"}
【实体】{ent_text or "无"}

直接输出：
自动研判：……（置信度：高/中/低）"""
    try:
        client = core.get_ai_client()
        resp = client.chat.completions.create(
            model=core.get_model_name(),
            messages=[
                {"role": "system", "content": "你是严谨的情报参谋，只输出简短研判。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3, timeout=20
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        print(f"⚠️ 订阅自动研判失败: {e}", flush=True)
        return ""

def push_burst_and_subscription_alerts_v2(items):
    """升级版：订阅命中时按订阅 auto_assess 自动附加简短研判。"""
    subs = core.fetch_subscriptions()
    burst_sent, sub_sent = 0, 0
    summary_budget = 5  # 单次最多生成 5 条自动研判，控制成本

    for it in items:
        key = core.stable_key(f"{it.get('title', '')}|{it.get('url', '')}")
        if core.was_pushed(key):
            continue

        title_zh = it.get("title_zh") or it.get("title", "")
        raw_title = it.get("title", "")
        url = it.get("url", "")
        topic = it.get("topic_tag", "")
        region = it.get("region_tag", "")
        source = it.get("source", "未知")
        summary = str(it.get("summary", ""))[:140]
        level = core.classify_push_level(it)
        matched_subs = [s for s in subs if core.item_matches_subscription(it, s)]

        if level == "burst":
            extra = f"\n> **摘要：** {summary}" if summary else ""
            res = core.send_to_wecom(
                f"### ⚡ 突发情报警报\n"
                f"> **中文：** {title_zh}\n"
                f"> **原文：** {raw_title[:140]}{extra}\n"
                f"> **主题/区域：** {topic}/{region}\n"
                f"> **来源：** {source}\n\n"
                f"[点击查看原文]({url})\n"
                f"[打开指挥中心]({core.SITE_URL})"
            )
            if res == "success":
                core.log_push(key, title_zh, "burst")
                burst_sent += 1
            continue

        if matched_subs:
            sub_names = "、".join([s.get("name", "") for s in matched_subs[:3]])
            auto_assess = any(bool(s.get("auto_assess", True)) for s in matched_subs)
            auto_note = ""
            if auto_assess and summary_budget > 0:
                auto = generate_alert_summary(it)
                if auto:
                    auto_note = f"\n> {auto}"
                    summary_budget -= 1
            extra = f"\n> **摘要：** {summary}" if summary else ""
            res = core.send_to_wecom(
                f"### 📨 订阅命中：{sub_names}\n"
                f"> **中文：** {title_zh}\n"
                f"> **原文：** {raw_title[:140]}{extra}{auto_note}\n"
                f"> **主题/区域：** {topic}/{region}\n\n"
                f"[点击查看原文]({url})\n"
                f"[打开指挥中心]({core.SITE_URL})"
            )
            if res == "success":
                core.log_push(key, title_zh, f"sub:{sub_names}")
                sub_sent += 1

    return burst_sent, sub_sent

# ================= 判断台账自动验证建议 =================
def generate_verification_hint(row):
    """根据原判断与最新相关情报生成验证建议。"""
    title = str(row.get("title", "")).strip()
    if not title:
        return "缺少标题，无法生成验证建议。"

    # 先找最近相关情报
    try:
        results, _ = core.hybrid_search(title[:60])
    except Exception:
        results = []
    picked = []
    seen = set()
    for it in results or []:
        key = str(it.get("id") or it.get("title") or it.get("url"))
        if key in seen:
            continue
        seen.add(key)
        picked.append(it)
        if len(picked) >= 5:
            break

    key = os.environ.get("DEEPSEEK_API_KEY", core.DEEPSEEK_API_KEY)
    if not key:
        return "未配置 DeepSeek API Key，无法生成自动验证建议。"

    lines = []
    for idx, it in enumerate(picked, 1):
        t_zh = it.get("title_zh") or it.get("title", "")
        pub = str(it.get("published_at") or it.get("seendate") or "")[:16]
        src = it.get("source", "")
        summary = it.get("summary", "")
        lines.append(f"[{idx}] {t_zh} | {src} | {pub} | {summary}")

    prompt = f"""你是一名情报研判质量审核员。请根据最新相关新闻，判断下面这条原始研判是否已被证实、证伪或仍待观察，并给出建议状态。

【原始研判】
标题：{title}
置信度：{row.get("confidence", "")}
紧迫度：{row.get("urgency", "")}
时间窗口：{row.get("time_window", "")}
研判全文：{str(row.get("assessment", ""))[:1500]}

【后续相关情报】
{chr(10).join(lines) if lines else "暂未检索到后续相关情报。"}

请严格输出：
验证建议：……（建议状态：已验证/证伪/部分正确/仍待观察；理由：……）"""
    try:
        client = core.get_ai_client()
        resp = client.chat.completions.create(
            model=core.get_model_name(),
            messages=[
                {"role": "system", "content": "你是严谨的情报质量审核员，只基于给定材料给建议。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.25, timeout=30
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        return f"⚠️ 验证建议生成失败: {e}"

def update_verification_hint(ledger_id, hint):
    if not core.BASE_URL:
        return False
    try:
        r = core.SESSION.patch(
            f"{core.BASE_URL}/assessment_ledger?id=eq.{ledger_id}",
            headers=core.HEADERS,
            json={"verification_hint": hint, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")},
            timeout=10
        )
        return r.status_code in [200, 204]
    except Exception:
        return False

def check_and_notify_due_ledger():
    due_rows, pending_cnt = core.get_due_ledger_summary(notified_only=True)
    print(f"🔔 判断台账：待验证 {pending_cnt} 条，本次未提醒到期 {len(due_rows)} 条", flush=True)
    if not due_rows:
        return 0, pending_cnt

    lines = [f"### 🔔 判断台账到期回测提醒 ({datetime.now().strftime('%Y-%m-%d')})", ""]
    processed = 0

    for idx, row in enumerate(due_rows[:5], 1):
        lid = row.get("id")
        title = str(row.get("title", ""))[:80]
        conf = row.get("confidence", "")
        win = row.get("time_window", "")

        hint = row.get("verification_hint") or ""
        if not hint and processed < 3:
            hint = generate_verification_hint(row)
            if lid and hint:
                update_verification_hint(lid, hint)
        processed += 1

        lines.append(f"{idx}. **{title}**")
        lines.append(f"   - 置信度：{conf or '未知'} | 窗口：{win or '未知'}")
        if hint:
            lines.append(f"   - {hint[:260]}")

    lines.append("")
    lines.append(f"共 {len(due_rows)} 条判断已到期，请登录判断台账更新验证状态或延后提醒。")
    lines.append(f"[打开判断台账]({core.SITE_URL})")

    res = core.send_to_wecom("\n".join(lines))
    print(f"📱 判断到期提醒推送结果：{res}", flush=True)
    if res == "success":
        for row in due_rows:
            if row.get("id"):
                core.mark_ledger_notified(row["id"])
    return len(due_rows), pending_cnt
