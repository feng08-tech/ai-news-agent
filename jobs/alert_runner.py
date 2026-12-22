import json
import re
from datetime import datetime
from urllib.parse import urlparse, urlunparse

STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "at", "by",
    "from", "is", "are", "was", "were", "be", "been", "being", "as", "that", "this",
    "it", "its", "will", "would", "could", "should", "has", "have", "had", "not",
    "新闻", "最新", "消息", "报道", "表示", "今天", "今日", "官方",
}
PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)
CJK = re.compile(r"[\u4e00-\u9fff]")
EN = re.compile(r"[a-zA-Z0-9]+")


def normalize_url(url):
    try:
        u = str(url or "").strip()
        if not u:
            return ""
        p = urlparse(u)
        q = []
        for part in p.query.split("&"):
            if part and not any(x in part.split("=", 1)[0].lower() for x in ["utm_", "fbclid", "gclid", "ref", "source"]):
                q.append(part)
        return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), "", "&".join(q), ""))
    except Exception:
        return str(url or "").strip()


def token_set(text):
    s = PUNCT.sub(" ", str(text or "").lower())
    tokens = {w for w in s.split() if w and w not in STOP}
    tokens.update(m for m in EN.findall(s) if len(m) >= 3 and m not in STOP)
    chars = [c for c in s if CJK.match(c)]
    for i in range(len(chars) - 1):
        pair = chars[i] + chars[i + 1]
        if pair not in STOP:
            tokens.add(pair)
    return tokens


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def ent_set(it):
    ents = it.get("entities")
    if isinstance(ents, str):
        try:
            ents = json.loads(ents)
        except Exception:
            ents = []
    out = set()
    if isinstance(ents, list):
        for e in ents:
            if isinstance(e, dict) and e.get("text"):
                out.add(str(e["text"]).lower())
            elif isinstance(e, str):
                out.add(e.lower())
    return out


def ts(it):
    for k in ["published_at", "seendate", "time", "created_at"]:
        v = it.get(k)
        if not v:
            continue
        s = str(v).strip().replace("Z", "").replace("T", " ")
        for fmt in [
            "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
            "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d",
        ]:
            try:
                return datetime.strptime(s[:19], fmt).timestamp()
            except Exception:
                continue
    return 0.0


def sim(a, b):
    ua, ub = normalize_url(a.get("url")), normalize_url(b.get("url"))
    if ua and ub and ua == ub:
        return 1.0
    ta = token_set(f"{a.get('title_zh','')} {a.get('title','')} {a.get('summary','')}")
    tb = token_set(f"{b.get('title_zh','')} {b.get('title','')} {b.get('summary','')}")
    ha = token_set(f"{a.get('title_zh','')} {a.get('title','')}")
    hb = token_set(f"{b.get('title_zh','')} {b.get('title','')}")
    return min(
        1.0,
        jaccard(ha, hb) * 0.62
        + jaccard(ta, tb) * 0.28
        + jaccard(ent_set(a), ent_set(b)) * 0.10,
    )


def priority(it):
    src = str(it.get("source") or "").lower()
    score = 5 if any(
        k in src for k in ["reuters", "ap", "afp", "bbc", "路透", "美联", "法新", "新华社", "央视"]
    ) else 0
    score += 2 if it.get("summary") else 0
    score += 1 if it.get("title_zh") else 0
    score += 1 if it.get("url") else 0
    return score


def dedup_for_push(items, threshold=0.58, time_window_hours=48):
    items = [x for x in (items or []) if isinstance(x, dict)]
    items.sort(key=ts, reverse=True)
    clusters = []
    win = time_window_hours * 3600

    for it in items:
        t = ts(it)
        placed = False
        for cl in clusters:
            rt = ts(cl["rep"])
            if t and rt and abs(t - rt) > win:
                continue
            if sim(it, cl["rep"]) >= threshold:
                cl["items"].append(it)
                if priority(it) > priority(cl["rep"]):
                    cl["rep"] = it
                placed = True
                break
        if not placed:
            clusters.append({"rep": it, "items": [it]})

    results = []
    for idx, cl in enumerate(clusters):
        rep = dict(cl["rep"])
        members = cl["items"]
        srcs = []
        for m in members:
            s = str(m.get("source") or "").strip()
            if s and s not in srcs:
                srcs.append(s)
        rep["_cluster_id"] = idx
        rep["_cluster_size"] = len(members)
        rep["_cluster_sources"] = srcs[:8]
        results.append(rep)

    results.sort(key=ts, reverse=True)
    return results
