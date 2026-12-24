#!/usr/bin/env python3
"""
ELORA Radar - free, keyless signal collector.

Pulls from public endpoints that need no API key, scores every item on a
comparable 0-100 "heat" scale, and writes:

    docs/data/radar.json    current snapshot (items, ranks, deltas, source health)
    docs/data/history.json  compact per-run history for sparklines and movers
    docs/data/days/*.json   one archived snapshot per calendar day (45 kept)

Standard library only. Every source is isolated: one dead endpoint can never
break the run, it just shows up as unavailable on the board.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import html as htmllib
import datetime as dt
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "docs", "data")
DAYS = os.path.join(DATA, "days")

UA = "EloraRadar/1.0 (+https://github.com/XXHimanshuXX/elora-radar)"
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
NOW = dt.datetime.now(dt.timezone.utc)
STAMP = NOW.replace(microsecond=0).isoformat().replace("+00:00", "Z")

HISTORY_KEEP = 240      # ~10 days of hourly runs
DAYS_KEEP = 45


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------

def fetch(url, timeout=25, headers=None, retries=1):
    hdrs = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            return raw.decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - we report, never raise
            last = exc
            if attempt < retries:
                time.sleep(1.5)
    raise RuntimeError(f"{type(last).__name__}: {last}")


def fetch_json(url, timeout=25, headers=None, retries=1):
    return json.loads(fetch(url, timeout=timeout, headers=headers, retries=retries))


def ago(ts):
    """ISO timestamp -> hours old (float), or None."""
    if not ts:
        return None
    try:
        s = ts.replace("Z", "+00:00")
        if len(s) == 10:
            s += "T00:00:00+00:00"
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return max(0.0, (NOW - d).total_seconds() / 3600.0)
    except Exception:
        return None


def heat(raw, cap):
    """Log curve: raw engagement -> 0..100, stable across runs."""
    if not raw or raw <= 0:
        return 0.0
    return round(min(100.0, 100.0 * math.log1p(raw) / math.log1p(cap)), 1)


def recency_factor(hours):
    if hours is None:
        return 1.0
    if hours <= 12:
        return 1.0
    if hours >= 96:
        return 0.72
    return round(1.0 - 0.28 * (hours - 12) / 84, 3)


def clip(text, n=260):
    # Some feeds (Lobsters, GitHub trending) hand back HTML in titles/descriptions.
    # Strip tags before collapsing whitespace so the dashboard never prints markup.
    text = strip_tags(text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[: n - 1] + "\u2026" if len(text) > n else text


def strip_tags(s):
    return htmllib.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


# --------------------------------------------------------------------------
# sources - each returns (items, meta)
# --------------------------------------------------------------------------

def src_hn():
    ids = fetch_json("https://hacker-news.firebaseio.com/v0/topstories.json")[:70]
    items = []

    def one(i):
        try:
            d = fetch_json(f"https://hacker-news.firebaseio.com/v0/item/{i}.json", timeout=15)
        except Exception:
            return None
        if not d or d.get("type") != "story" or not d.get("title"):
            return None
        if d.get("dead") or d.get("deleted"):
            return None
        return d

    with ThreadPoolExecutor(max_workers=20) as pool:
        for d in pool.map(one, ids):
            if not d:
                continue
            score = int(d.get("score") or 0)
            comments = int(d.get("descendants") or 0)
            if score < 25:
                continue
            hours = ago(dt.datetime.fromtimestamp(d.get("time", 0), dt.timezone.utc).isoformat())
            items.append({
                "key": str(d["id"]),
                "title": clip(d["title"], 200),
                "url": d.get("url") or f"https://news.ycombinator.com/item?id={d['id']}",
                "author": d.get("by") or "",
                "discuss": f"https://news.ycombinator.com/item?id={d['id']}",
                "metrics": {"points": score, "comments": comments},
                "raw": score + 2 * comments,
                "cap": 1500,
                "hours": hours,
            })
    return items


def src_github_trending():
    text = fetch("https://github.com/trending?since=daily", timeout=30)
    blocks = re.split(r'<article class="Box-row"', text)[1:]
    items = []
    for b in blocks:
        b = b.split("</article>")[0]
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="/([^"]+)"', b)
        if not m:
            continue
        repo = m.group(1).strip().strip("/")
        if repo.count("/") != 1:
            continue
        desc = re.search(r'<p class="col-9[^"]*"[^>]*>(.*?)</p>', b, re.S)
        lang = re.search(r'itemprop="programmingLanguage">([^<]+)<', b)
        today = re.search(r"([\d,]+)\s+stars?\s+today", b)
        total = re.search(r'/stargazers"[^>]*>(.*?)</a>', b, re.S)
        total_n = int(re.sub(r"[^\d]", "", strip_tags(total.group(1))) or 0) if total else 0
        today_n = int(today.group(1).replace(",", "")) if today else 0
        items.append({
            "key": repo,
            "title": repo,
            "url": f"https://github.com/{repo}",
            "desc": clip(strip_tags(desc.group(1)) if desc else "", 200),
            "lang": (lang.group(1) if lang else "").strip(),
            "metrics": {"stars_today": today_n, "stars": total_n},
            "raw": today_n or max(1, total_n // 200),
            "cap": 2500,
            "hours": None,  # "today" is a window, not an item age
        })
    return items


def src_github_rising():
    since = (NOW - dt.timedelta(days=30)).strftime("%Y-%m-%d")
    hdrs = {"Accept": "application/vnd.github+json"}
    if TOKEN:
        hdrs["Authorization"] = f"Bearer {TOKEN}"
    q = f"created:>{since} stars:>150"
    url = ("https://api.github.com/search/repositories?q="
           + urllib.parse.quote(q) + "&sort=stars&order=desc&per_page=30")
    d = fetch_json(url, timeout=30, headers=hdrs, retries=0)
    items = []
    for r in d.get("items", []):
        stars = int(r.get("stargazers_count") or 0)
        if stars < 150:
            continue
        hours = ago(r.get("created_at"))
        items.append({
            "key": r["full_name"],
            "title": r["full_name"],
            "url": r["html_url"],
            "desc": clip(r.get("description") or "", 200),
            "lang": r.get("language") or "",
            "metrics": {
                "stars": stars,
                "forks": int(r.get("forks_count") or 0),
                "age_days": round((hours or 0) / 24, 1),
            },
            "raw": stars,
            "cap": 45000,
            "hours": hours,
        })
    return items


def src_hf_models():
    d = fetch_json("https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=30")
    items = []
    for m in d:
        mid = m.get("id") or ""
        if not mid:
            continue
        trend = float(m.get("trendingScore") or 0)
        likes = int(m.get("likes") or 0)
        dl = int(m.get("downloads") or 0)
        items.append({
            "key": mid,
            "title": mid,
            "url": f"https://huggingface.co/{mid}",
            "desc": clip(", ".join((m.get("tags") or [])[:6]), 160),
            "lang": (m.get("pipeline_tag") or "model").replace("-", " "),
            "metrics": {"likes": likes, "downloads": dl, "trending": round(trend, 1)},
            "raw": trend or likes,
            "cap": 2200,
            "hours": ago(m.get("createdAt")),
        })
    return items


def src_hf_papers():
    d = fetch_json("https://huggingface.co/api/daily_papers?limit=30")
    items = []
    for p in d:
        paper = p.get("paper") or {}
        pid = paper.get("id") or p.get("id")
        title = p.get("title") or paper.get("title")
        if not pid or not title:
            continue
        up = int(paper.get("upvotes") or 0)
        com = int(p.get("numComments") or paper.get("numComments") or 0)
        org = paper.get("organization")
        if isinstance(org, dict):
            org = org.get("name") or org.get("fullname") or ""
        if not isinstance(org, str) or not org.strip():
            authors = paper.get("authors") or []
            first = authors[0].get("name", "") if authors and isinstance(authors[0], dict) else ""
            org = first
        org = (org or "paper").strip()
        items.append({
            "key": pid,
            "title": clip(title, 200),
            "url": f"https://huggingface.co/papers/{pid}",
            "desc": clip(p.get("summary") or paper.get("summary") or "", 260),
            "lang": clip(org, 40),
            "metrics": {"upvotes": up, "comments": com, "arxiv": pid},
            "raw": up + 0.5 * com,
            "cap": 60,
            "hours": ago(p.get("publishedAt") or paper.get("submittedOnDailyAt")),
        })
    return items


def src_devto():
    d = fetch_json("https://dev.to/api/articles?tag=ai&top=7&per_page=30")
    items = []
    for a in d:
        title = a.get("title")
        if not title:
            continue
        reactions = int(a.get("positive_reactions_count") or 0)
        comments = int(a.get("comments_count") or 0)
        items.append({
            "key": str(a.get("id")),
            "title": clip(title, 200),
            "url": a.get("url") or a.get("canonical_url"),
            "desc": clip(a.get("description") or "", 220),
            "author": (a.get("user") or {}).get("name") or "",
            "lang": ", ".join((a.get("tag_list") or [])[:3]),
            "metrics": {
                "reactions": reactions,
                "comments": comments,
                "read_min": int(a.get("reading_time_minutes") or 0),
            },
            "raw": reactions + 2 * comments,
            "cap": 500,
            "hours": ago(a.get("published_at")),
        })
    return items


def src_lobsters():
    d = fetch_json("https://lobste.rs/hottest.json")
    items = []
    for s in d:
        title = s.get("title")
        if not title:
            continue
        score = int(s.get("score") or 0)
        comments = int(s.get("comment_count") or 0)
        items.append({
            "key": s.get("short_id") or str(s.get("created_at")),
            "title": clip(title, 200),
            "url": s.get("url") or s.get("comments_url"),
            "desc": clip(s.get("description") or "", 220),
            "author": s.get("submitter_user") or "",
            "discuss": s.get("comments_url") or "",
            "lang": ", ".join((s.get("tags") or [])[:3]),
            "metrics": {"score": score, "comments": comments},
            "raw": score + 2 * comments,
            "cap": 200,
            "hours": ago(s.get("created_at")),
        })
    return items


def src_wire():
    """Headline wire - no engagement metric, so it never enters the ranking."""
    # Broad AI/LLM news OR-query. The feed returns up to 100 items, sorted by
    # relevance; we take the first 26 distinct headlines. "-movie -film" keeps
    # entertainment coverage (e.g. the film "A.I.") out of the wire.
    q = '("artificial intelligence" OR "generative AI" OR LLM OR OpenAI OR Anthropic) when:1d -movie -film'
    xml = fetch("https://news.google.com/rss/search?q=" + urllib.parse.quote(q)
                + "&hl=en-US&gl=US&ceid=US:en", timeout=30)
    out, seen = [], set()
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        t = re.search(r"<title>(.*?)</title>", block, re.S)
        l = re.search(r"<link>(.*?)</link>", block, re.S)
        p = re.search(r"<pubDate>(.*?)</pubDate>", block, re.S)
        s = re.search(r"<source[^>]*>(.*?)</source>", block, re.S)
        if not t or not l:
            continue
        title = strip_tags(t.group(1))
        title = re.sub(r"\s+-\s+[^-]{2,40}$", "", title).strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        pub = None
        if p:
            try:
                pub = dt.datetime.strptime(p.group(1).strip(), "%a, %d %b %Y %H:%M:%S %Z")
                pub = pub.replace(tzinfo=dt.timezone.utc)
            except Exception:
                pub = None
        out.append({
            "title": clip(title, 180),
            "url": htmllib.unescape(l.group(1).strip()),
            "outlet": strip_tags(s.group(1)) if s else "Google News",
            "hours": round((NOW - pub).total_seconds() / 3600, 1) if pub else None,
        })
        if len(out) >= 26:
            break
    return out


# --------------------------------------------------------------------------
# registry
# --------------------------------------------------------------------------

SOURCES = [
    {"id": "hn", "name": "Hacker News", "icon": "HN", "color": "#ff6600",
     "metric": "points + 2x comments", "fn": src_hn,
     "blurb": "What builders are arguing about right now."},
    {"id": "github", "name": "GitHub Trending", "icon": "GH", "color": "#e6edf3",
     "metric": "stars gained today", "fn": src_github_trending,
     "blurb": "Repos the world starred in the last 24 hours."},
    {"id": "rising", "name": "GitHub Rising", "icon": "NEW", "color": "#3fb950",
     "metric": "stars in first 30 days", "fn": src_github_rising,
     "blurb": "Brand-new projects already pulling thousands of stars."},
    {"id": "models", "name": "HF Models", "icon": "HF", "color": "#ffd21e",
     "metric": "trending score + likes", "fn": src_hf_models,
     "blurb": "Open model releases climbing the Hugging Face chart."},
    {"id": "papers", "name": "HF Papers", "icon": "PX", "color": "#b392f0",
     "metric": "upvotes + comments", "fn": src_hf_papers,
     "blurb": "Research the ML crowd is actually reading today."},
    {"id": "devto", "name": "dev.to", "icon": "DV", "color": "#7d8cff",
     "metric": "reactions + 2x comments", "fn": src_devto,
     "blurb": "Practitioner write-ups that survived the week."},
    {"id": "lobsters", "name": "Lobsters", "icon": "LB", "color": "#ff5c6c",
     "metric": "score + 2x comments", "fn": src_lobsters,
     "blurb": "The quieter, higher-signal link board."},
]


# --------------------------------------------------------------------------
# assembly
# --------------------------------------------------------------------------

def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def run_source(meta):
    t0 = time.time()
    try:
        items = meta["fn"]()
        status = "ok" if items else "empty"
        err = "" if items else "no items returned"
    except Exception as exc:  # noqa: BLE001
        items, status, err = [], "error", str(exc)[:200]
    ms = int((time.time() - t0) * 1000)
    out = []
    n = len(items)
    for idx, it in enumerate(items):
        absolute = heat(it["raw"], it["cap"]) * recency_factor(it["hours"])
        # Momentum: how close this item is to the top of its own source today.
        # The final heat index is half absolute engagement, half intra-source
        # standing, so one busy source cannot drown out the rest of the radar.
        standing = 100.0 * (n - idx) / n if n else 0.0
        s = 0.5 * absolute + 0.5 * standing
        out.append({
            "id": f"{meta['id']}:{it['key']}",
            "source": meta["id"],
            "title": it["title"],
            "url": it["url"],
            "desc": it.get("desc", ""),
            "author": it.get("author", ""),
            "discuss": it.get("discuss", ""),
            "tag": it.get("lang", ""),
            "metrics": it["metrics"],
            "hours": round(it["hours"], 1) if it["hours"] is not None else None,
            "score": round(s, 1),
            "absolute": round(absolute, 1),
            "standing": round(standing, 1),
        })
    return {
        "meta": {k: meta[k] for k in ("id", "name", "icon", "color", "metric", "blurb")},
        "status": status,
        "error": err,
        "ms": ms,
        "items": out,
    }


def main():
    os.makedirs(DAYS, exist_ok=True)
    prev = load_json(os.path.join(DATA, "radar.json"), {})
    prev_rank = {i["id"]: i.get("rank") for i in prev.get("items", []) if i.get("rank")}
    prev_score = {i["id"]: i.get("score", 0) for i in prev.get("items", [])}

    results = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(run_source, m): m["id"] for m in SOURCES}
        for fut in as_completed(futs):
            r = fut.result()
            results[r["meta"]["id"]] = r

    wire = []
    try:
        wire = src_wire()
    except Exception as exc:  # noqa: BLE001
        print(f"wire failed: {exc}", file=sys.stderr)

    sources, items = [], []
    for m in SOURCES:
        r = results.get(m["id"]) or {
            "meta": {k: m[k] for k in ("id", "name", "icon", "color", "metric", "blurb")},
            "status": "error", "error": "source did not run", "ms": 0, "items": [],
        }
        sources.append({
            **r["meta"], "status": r["status"], "error": r["error"],
            "ms": r["ms"], "count": len(r["items"]),
        })
        items.extend(r["items"])

    items.sort(key=lambda x: (-x["score"], x["title"].lower()))
    for n, it in enumerate(items, 1):
        it["rank"] = n
        pr = prev_rank.get(it["id"])
        it["prev_rank"] = pr
        it["rank_delta"] = (pr - n) if pr else None
        ps = prev_score.get(it["id"])
        it["score_delta"] = round(it["score"] - ps, 1) if ps is not None else None
        it["is_new"] = pr is None and bool(prev.get("items"))

    by_source = {}
    for s in sources:
        mine = [i for i in items if i["source"] == s["id"]]
        by_source[s["id"]] = {
            "count": len(mine),
            "top": round(mine[0]["score"], 1) if mine else 0,
            "median": round(sorted(i["score"] for i in mine)[len(mine) // 2], 1) if mine else 0,
        }

    live = [s for s in sources if s["status"] == "ok"]
    payload = {
        "generated_at": STAMP,
        "epoch": int(NOW.timestamp()),
        "window": "rolling 24h - 7d per source",
        "sources": sources,
        "by_source": by_source,
        "wire": wire,
        "stats": {
            "items": len(items),
            "live_sources": len(live),
            "total_sources": len(sources),
            "top_score": round(items[0]["score"], 1) if items else 0,
            "median_score": round(sorted(i["score"] for i in items)[len(items) // 2], 1) if items else 0,
            "new_items": sum(1 for i in items if i["is_new"]),
            "runtime_ms": sum(s["ms"] for s in sources),
        },
        "items": items,
    }

    with open(os.path.join(DATA, "radar.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))

    hist = load_json(os.path.join(DATA, "history.json"), {"runs": []})
    runs = [r for r in hist.get("runs", []) if r.get("t") != STAMP]
    runs.append({
        "t": STAMP,
        "e": int(NOW.timestamp()),
        "n": len(items),
        "live": len(live),
        "top": [{"id": i["id"], "s": i["score"]} for i in items[:30]],
        "bys": {k: v["count"] for k, v in by_source.items()},
    })
    runs = runs[-HISTORY_KEEP:]
    with open(os.path.join(DATA, "history.json"), "w", encoding="utf-8") as fh:
        json.dump({"runs": runs}, fh, ensure_ascii=False, separators=(",", ":"))

    day = NOW.strftime("%Y-%m-%d")
    dayfile = os.path.join(DAYS, f"{day}.json")
    if not os.path.exists(dayfile):
        with open(dayfile, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))

    keep = sorted(f for f in os.listdir(DAYS) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", f))
    for old in keep[:-DAYS_KEEP]:
        try:
            os.remove(os.path.join(DAYS, old))
        except OSError:
            pass

    print(f"[{STAMP}] {len(items)} items | {len(live)}/{len(sources)} sources live | "
          f"top {payload['stats']['top_score']}")
    for s in sources:
        flag = "ok " if s["status"] == "ok" else s["status"][:4]
        print(f"  {flag} {s['id']:<9} {s['count']:>3} items {s['ms']:>5}ms {s['error']}")
    if not live:
        sys.exit(1)


if __name__ == "__main__":
    main()
