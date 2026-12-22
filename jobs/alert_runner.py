
import os, re, inspect, requests
from datetime import datetime
from jobs import intel_core as core

SUBSCRIPTION_TEMPLATES = {
    "日本全动态":{"name":"日本全动态（政军经外）","keywords":"首相, 自民党, 防卫省, 自卫队, 日美同盟, 中日关系, 日本央行, 半导体","topic_tags":"日本动态","region_tags":"日本","min_level_rank":2,"auto_assess":True},
    "台海与南海局势":{"name":"台海与南海局势","keywords":"台海, 台湾, 南海, 解放军, 军舰, 军演, 菲律宾, 美国海军","topic_tags":"国内政经, 大国与欧美, 外交与高层","region_tags":"中国, 欧美","min_level_rank":2,"auto_assess":True},
    "全球AI算力与半导体":{"name":"全球AI算力与半导体","keywords":"AI, 芯片, 半导体, 算力, Nvidia, 英伟达, 台积电, 出口管制","topic_tags":"AI与科技, 全球经济","region_tags":"全球","min_level_rank":2,"auto_assess":True},
    "中东局势":{"name":"中东局势","keywords":"伊朗, 以色列, 加沙, 红海, 胡塞, 叙利亚, 沙特, 原油, 霍尔木兹","topic_tags":"中东局势","region_tags":"中东","min_level_rank":2,"auto_assess":True},
    "国内政策与经济":{"name":"国内政策与经济","keywords":"国务院, 发改委, 财政部, 央行, 外交部, 经济, 消费, 房地产","topic_tags":"国内政经, 外交与高层","region_tags":"中国","min_level_rank":2,"auto_assess":True},
    "全球经济与能源":{"name":"全球经济与能源","keywords":"美联储, 通胀, 利率, 原油, OPEC, 能源, 供应链, 贸易, 关税","topic_tags":"全球经济","region_tags":"全球","min_level_rank":2,"auto_assess":True},
    "欧美大国博弈":{"name":"欧美大国博弈","keywords":"美国, 白宫, 特朗普, 拜登, 北约, 欧盟, 制裁, 军援, 峰会","topic_tags":"大国与欧美, 外交与高层","region_tags":"欧美","min_level_rank":2,"auto_assess":True},
}

def list_templates():
    return list(SUBSCRIPTION_TEMPLATES.items())

def create_template_subscription(template_key, enabled=True, push_enabled=True):
    tpl = SUBSCRIPTION_TEMPLATES.get(template_key)
    if not tpl: return False
    try:
        sig = inspect.signature(core.save_subscription)
        if "auto_assess" in sig.parameters:
            return core.save_subscription(tpl["name"], tpl["keywords"], tpl["topic_tags"], tpl["region_tags"], tpl["min_level_rank"], push_enabled, enabled, auto_assess=tpl.get("auto_assess", True))
    except Exception: pass
    return core.save_subscription(tpl["name"], tpl["keywords"], tpl["topic_tags"], tpl["region_tags"], tpl["min_level_rank"], push_enabled, enabled)

def _truncate_bytes(text, limit=3800):
    b = text.encode("utf-8")
    if len(b) <= limit: return text
    b = b[:limit-80]
    while b:
        try: return b.decode("utf-8") + "\n\n> …消息过长已截断"
        except UnicodeDecodeError: b = b[:-1]
    return text[:limit//4]

def send_wecom_safe(content, max_retries=2):
    """直接请求企业微信 webhook，返回 'success' 或错误详情。"""
    url = os.environ.get("WECOM_WEBHOOK", "").strip()
    if not url:
        return "WECOM_WEBHOOK 未配置（请检查 GitHub Actions Secrets / Streamlit Secrets / .env）"
    content = _truncate_bytes(str(content or ""), 3800)
    last_err = ""
    for attempt in range(max_retries + 1):
        try:
            r = requests.post(url, json={"msgtype": "markdown", "markdown": {"content": content}}, timeout=15)
            j = {}
            try: j = r.json()
            except Exception: pass
            if r.status_code == 200 and j.get("errcode") == 0:
                return "success"
            last_err = f"HTTP {r.status_code} errcode={j.get('errcode')} errmsg={j.get('errmsg')}"
        except Exception as e:
            last_err = f"请求异常: {e}"
    return last_err

def _ai_call(prompt, system="你是严谨的情报参谋。", temperature=0.3, timeout=20, max_len=None):
    key = os.environ.get("DEEPSEEK_API_KEY") or getattr(core, "DEEPSEEK_API_KEY", "")
    if not key: return ""
    try:
        client = core.get_ai_client(); model = core.get_model_name()
        resp = client.chat.completions.create(model=model, messages=[{"role":"system","content":system},{"role":"user","content":prompt}], temperature=temperature, timeout=timeout)
        c = resp.choices[0].message.content if resp and resp.choices else ""
        c = c.strip() if isinstance(c, str) else ""
        return c[:max_len] if max_len and len(c) > max_len else c
    except Exception as e:
        print(f"⚠️ AI 调用失败: {e}", flush=True); return ""

def generate_alert_summary(item):
    title_zh = item.get("title_zh") or item.get("title", "")
    raw = item.get("title", ""); summary = item.get("summary", "")
    try: ents = core.parse_entities(item.get("entities"))
    except Exception: ents = []
    ent_text = ", ".join([str(e.get("text","")) for e in ents[:5] if e.get("text")])
    prompt = f"""你是开源情报参谋。基于以下新闻生成100字以内自动研判摘要，明确影响与趋势判断，标注置信度（高/中/低），不要客套话。
【中文标题】{title_zh}
【原文标题】{raw}
【已有摘要】{summary or "无"}
【实体】{ent_text or "无"}
直接输出：自动研判：……（置信度：高/中/低）"""
    return _ai_call(prompt, "你是严谨的情报参谋，只输出简短研判。", 0.3, 20, 200)

def push_burst_and_subscription_alerts_v2(items):
    try: subs = core.fetch_subscriptions()
    except Exception as e: print(f"⚠️ 获取订阅失败: {e}", flush=True); subs = []
    burst_sent = sub_sent = 0; summary_budget = 5
    for it in items:
        try:
            key = core.stable_key(f"{it.get('title','')}|{it.get('url','')}")
            try:
                if core.was_pushed(key): continue
            except Exception: pass
            title_zh = it.get("title_zh") or it.get("title","")
            raw_title = it.get("title",""); url = it.get("url","")
            topic = it.get("topic_tag",""); region = it.get("region_tag",""); source = it.get("source","未知")
            summary = str(it.get("summary",""))[:140]
            try: level = core.classify_push_level(it)
            except Exception: level = "normal"
            try: matched_subs = [s for s in subs if core.item_matches_subscription(it, s)]
            except Exception: matched_subs = []
            if level == "burst":
                extra = f"\n> **摘要：** {summary}" if summary else ""
                msg = f"### ⚡ 突发情报警报\n> **中文：** {title_zh}\n> **原文：** {raw_title[:140]}{extra}\n> **主题/区域：** {topic}/{region}\n> **来源：** {source}\n\n[点击查看原文]({url})\n[打开指挥中心]({getattr(core,'SITE_URL','')})"
                res = send_wecom_safe(msg)
                print(f"📱 突发推送: {title_zh[:40]} -> {res}", flush=True)
                if res == "success":
                    try: core.log_push(key, title_zh, "burst")
                    except Exception: pass
                    burst_sent += 1
                continue
            if matched_subs:
                sub_names = "、".join([s.get("name","") for s in matched_subs[:3]])
                auto_assess = any(bool(s.get("auto_assess", True)) for s in matched_subs)
                auto_note = ""
                if auto_assess and summary_budget > 0:
                    auto = generate_alert_summary(it)
                    if auto: auto_note = f"\n> {auto}"; summary_budget -= 1
                extra = f"\n> **摘要：** {summary}" if summary else ""
                msg = f"### 📨 订阅命中：{sub_names}\n> **中文：** {title_zh}\n> **原文：** {raw_title[:140]}{extra}{auto_note}\n> **主题/区域：** {topic}/{region}\n\n[点击查看原文]({url})\n[打开指挥中心]({getattr(core,'SITE_URL','')})"
                res = send_wecom_safe(msg)
                print(f"📨 订阅推送 [{sub_names}]: {title_zh[:40]} -> {res}", flush=True)
                if res == "success":
                    try: core.log_push(key, title_zh, f"sub:{sub_names}")
                    except Exception: pass
                    sub_sent += 1
        except Exception as e:
            print(f"⚠️ 单条推送异常，跳过: {e}", flush=True); continue
    return burst_sent, sub_sent

def generate_verification_hint(row):
    title = str(row.get("title","")).strip()
    if not title: return "缺少标题，无法生成验证建议。"
    try: results, _ = core.hybrid_search(title[:60])
    except Exception: results = []
    picked, seen = [], set()
    for it in results or []:
        k = str(it.get("id") or it.get("title") or it.get("url"))
        if k in seen: continue
        seen.add(k); picked.append(it)
        if len(picked) >= 5: break
    lines = [f"[{i}] {it.get('title_zh') or it.get('title','')} | {it.get('source','')} | {str(it.get('published_at') or it.get('seendate') or '')[:16]} | {it.get('summary','')}" for i, it in enumerate(picked, 1)]
    prompt = f"""你是情报研判质量审核员。根据最新相关新闻判断原始研判是否已被证实、证伪或仍待观察，并给出建议状态。
【原始研判】
标题：{title}
置信度：{row.get("confidence","")}｜紧迫度：{row.get("urgency","")}｜时间窗口：{row.get("time_window","")}
研判全文：{str(row.get("assessment",""))[:1500]}
【后续相关情报】
{chr(10).join(lines) if lines else "暂未检索到后续相关情报。"}
请严格输出：验证建议：……（建议状态：已验证/证伪/部分正确/仍待观察；理由：……）"""
    return _ai_call(prompt, "你是严谨的情报质量审核员。", 0.25, 30) or "⚠️ 验证建议生成失败（AI 未返回有效内容）。"

def update_verification_hint(ledger_id, hint):
    if not getattr(core, "BASE_URL", ""): return False
    try:
        r = core.SESSION.patch(f"{core.BASE_URL}/assessment_ledger?id=eq.{ledger_id}", headers=core.HEADERS,
                               json={"verification_hint": hint, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}, timeout=10)
        return r.status_code in [200, 204]
    except Exception: return False

def check_and_notify_due_ledger():
    due_rows, pending_cnt = core.get_due_ledger_summary(notified_only=True)
    print(f"🔔 判断台账：待验证 {pending_cnt} 条，本次到期 {len(due_rows)} 条", flush=True)
    if not due_rows: return 0, pending_cnt
    lines = [f"### 🔔 判断台账到期回测提醒 ({datetime.now().strftime('%Y-%m-%d')})", ""]
    for idx, row in enumerate(due_rows[:5], 1):
        title = " ".join(str(row.get("title","")).split())[:80]
        hint = row.get("verification_hint") or ""
        if not hint and idx <= 3:
            hint = generate_verification_hint(row)
            if row.get("id") and hint and not hint.startswith("⚠️"): update_verification_hint(row["id"], hint)
        lines.append(f"{idx}. **{title}**")
        lines.append(f"   - 置信度：{row.get('confidence') or '未知'} | 窗口：{row.get('time_window') or '未知'}")
        if hint: lines.append(f"   - {' '.join(str(hint).split())[:260]}")
    lines.append("")
    lines.append(f"共 {len(due_rows)} 条判断已到期，请登录判断台账更新状态或延后提醒。")
    lines.append(f"[打开判断台账]({getattr(core,'SITE_URL','')})")
    res = send_wecom_safe("\n".join(lines))
    print(f"📱 到期提醒推送结果：{res}", flush=True)
    if res == "success":
        for row in due_rows:
            if row.get("id"):
                try: core.mark_ledger_notified(row["id"])
                except Exception: pass
    return len(due_rows), pending_cnt
