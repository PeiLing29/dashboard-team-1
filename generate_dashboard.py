#!/usr/bin/env python3
"""
Viral Posts Dashboard Generator
--------------------------------
Pulls the posts table from Supabase and bakes a static dashboard into
docs/index.html for GitHub Pages.

- Videos play inline via Instagram's official /embed/ iframe (never expires).
- Status writes go straight to Supabase from the browser using the anon key
  (baked into the page). RLS + a column-level grant limit anon to updating
  the status column only, so the key is safe to publish — no login needed.

Env: SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY.
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")  # public key, baked into the page
# Set on GitHub → Settings → Secrets and variables → Actions → Variables.
# Falls back to sensible defaults so the page still builds before they're set.
BRAND = os.environ.get("BRAND") or "爆款雷达"
SYNC_DAY = os.environ.get("SYNC_DAY") or "每周"
TRACKER_LABEL = {"IG": BRAND + " 竞对"}
STATUSES = ["未处理", "拍摄中", "已处理", "跳过"]

# comment-bait CTA patterns — require an explicit gated keyword:
# 留言「X」 / comment "X" / comment WORD below / comment the word X / drop a comment / type "X"
BAIT_RE = re.compile(
    r"留言"
    r"|(?i:comment)\s*[\"'“”‘’『「【]"        # comment "X"
    r"|(?i:comment)\s+[A-Z0-9]{2,}\b"          # comment WORD (all-caps keyword)
    r"|(?i:comment\s+the\s+word)\b"            # comment the word X
    r"|(?i:comment\s+\S{1,20}\s+below)\b"      # comment X below
    r"|(?i:drop\s+a\s+comment)"
    r"|(?i:type)\s*[\"'“”‘’]?\S{1,20}[\"'“”‘’]?(?i:\s+below)\b",
)

OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "index.html")


def fetch_posts(key):
    """Fetch all rows from the Supabase posts table (paginated)."""
    rows, offset, page = [], 0, 1000
    while True:
        url = f"{SUPABASE_URL}/rest/v1/posts?select=*&order=viral_score.desc.nullslast"
        req = urllib.request.Request(url, headers={
            "apikey": key,
            "Range-Unit": "items", "Range": f"{offset}-{offset+page-1}",
        })
        with urllib.request.urlopen(req, timeout=60) as resp:
            batch = json.loads(resp.read())
        rows.extend(batch)
        if len(batch) < page:
            break
        offset += page
    return rows


def _handle(name):
    """Normalise a competitor handle the way sync_content.py does, so the two
    scripts always agree on what '@Nike' and 'instagram.com/nike/' mean."""
    n = (name or "").strip()
    if "instagram.com" in n:
        parts = [p for p in urllib.parse.urlparse(n).path.split("/") if p]
        if not parts or parts[0] in ("p", "reel", "reels", "stories", "tv"):
            return ""
        n = parts[0]
    return n.lstrip("@").strip().lower()


def fetch_active_handles(key):
    """Handles ticked `active` in the competitors table.

    Returns None when the table cannot be read or is empty. The caller then
    skips filtering, so a key problem or an older schema still builds the full
    dashboard instead of an empty one.
    """
    url = f"{SUPABASE_URL}/rest/v1/competitors?select=username,active"
    req = urllib.request.Request(url, headers={"apikey": key})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            rows = json.loads(resp.read())
    except Exception as exc:
        print(f"  WARNING: cannot read the competitors table ({exc}) - "
              "showing every account that has posts")
        return None
    if not rows:
        print("  WARNING: the competitors table is empty - "
              "showing every account that has posts")
        return None
    return {h for h in (_handle(r.get("username"))
                        for r in rows if r.get("active")) if h}


def normalize(r):
    post_id = str(r.get("post_id") or "").strip()
    if not post_id:
        return None
    caption = (r.get("caption") or "")[:1000]
    tr = (r.get("transcript") or "")
    brk = (r.get("ai_breakdown") or "")
    er = r.get("engagement_rate") or 0
    return {
        "id": post_id,
        "tracker": TRACKER_LABEL.get(r.get("tracker"), r.get("tracker") or "AI Competitors"),
        "competitor": r.get("competitor") or "",
        "caption": caption,
        "transcript": tr if tr not in ("(转录失败)", "(视频不可用)", "(无口播内容)") else "",
        "brk": "" if brk.strip() == "(拆解失败)" else brk[:600],
        "my": "" if (r.get("my_script") or "").strip() == "(改写失败)" else (r.get("my_script") or "")[:4000],
        "tags": r.get("hashtags") or "",
        "bait": bool(BAIT_RE.search(caption)),
        "type": r.get("post_type") or "",
        "likes": r.get("likes") or 0,
        "comments": r.get("comments") or 0,
        "er": round(float(er) * 100, 2),
        "followers": r.get("followers") or 0,
        "date": r.get("post_date") or "",
        "url": r.get("post_url") or f"https://www.instagram.com/p/{post_id}/",
        "video": bool(r.get("is_video")) or (r.get("post_type") in ("Video", "Reel")) or bool(r.get("video_url")),
        "ratio": 0,
        "score": float(r.get("viral_score") or 0),
        "status": r.get("status") or "未处理",
    }


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<script>
/* 主题:dark(默认)/ light / system,存在 localStorage 'vr-theme',整个网站共用 */
(function () {
  var KEY = 'vr-theme', root = document.documentElement, pref = 'dark';
  try { pref = localStorage.getItem(KEY) || 'dark'; } catch (e) {}
  var mq = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;
  function apply() {
    var dark = pref === 'dark' || (pref === 'system' && mq && mq.matches);
    root.setAttribute('data-theme', dark ? 'dark' : 'light');
    root.setAttribute('data-theme-pref', pref);
  }
  function changed() { apply(); document.dispatchEvent(new Event('themechange')); }
  apply();
  window.vrTheme = {
    get: function () { return pref; },
    set: function (v) { pref = v; try { localStorage.setItem(KEY, v); } catch (e) {} changed(); }
  };
  if (mq && mq.addEventListener) mq.addEventListener('change', function () { if (pref === 'system') changed(); });
  window.addEventListener('storage', function (e) { if (e.key === KEY) { pref = e.newValue || 'dark'; changed(); } });
})();
</script>
<title>__BRAND__ · 竞对爆款看板</title>
<link rel="icon" href="data:image/webp;base64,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">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Kanit:ital,wght@0,600;0,800;1,800;1,900&family=Noto+Sans+SC:wght@400;500;700&display=swap" rel="stylesheet">
<style>
  /* Team 1 look: night black + white ink + electric blue #1f4bff, one red streak accent,
     Kanit italic display (racing badge), checkered flag details. Dark is the default. */
  :root {
    color-scheme: light;
    --bg: #f3f4f8; --card: #ffffff; --card-hi: #eef1f8; --border: #dfe3ec; --border-hi: #b9c3dc;
    --text: #0a0d16; --muted: #4f5871; --faint: #858da3; --accent: #1f4bff; --blue: #1f4bff; --green: #0f8f57;
    --orange: #b86a00; --pink: #e0245e; --red: #e5202a; --hot: #e5202a;
    --header-bg: rgba(243,244,248,.9); --inset: #f3f4f8; --embed: #e7eaf2;
    --shim-a: #e7eaf2; --shim-b: #f6f7fb; --scroll: #c3cbe0; --scroll-hi: #9eabcc; --ghost: #aab3c9;
    --cnt-bg: rgba(10,13,22,.07); --shadow: rgba(20,32,80,.16); --check: #0a0d16;
  }
  :root[data-theme="dark"] {
    color-scheme: dark;
    --bg: #05070d; --card: #0d111c; --card-hi: #131a2b; --border: #1d2436; --border-hi: #2f3b5e;
    --text: #f2f4f8; --muted: #a7adbd; --faint: #687089; --accent: #5b7cff; --blue: #1f4bff; --green: #3fd68f;
    --orange: #ffb547; --pink: #ff6b9d; --red: #ff2d2d; --hot: #ff4646;
    --header-bg: rgba(5,7,13,.86); --inset: #080b14; --embed: #070a12;
    --shim-a: #0a0e18; --shim-b: #131a2b; --scroll: #1d2436; --scroll-hi: #2f3b5e; --ghost: #2f3b5e;
    --cnt-bg: rgba(255,255,255,.07); --shadow: rgba(0,0,0,.55); --check: #f2f4f8;
  }
  :root {
    --font: 'Noto Sans SC', -apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
    --disp: 'Kanit', 'Noto Sans SC', -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html { scrollbar-color: var(--scroll) var(--bg); }
  body { background: var(--bg); color: var(--text); font-family: var(--font);
    -webkit-font-smoothing: antialiased; }
  :root[data-theme="dark"] body { background:
    radial-gradient(90% 50% at 85% -10%, rgba(31,75,255,.16), transparent 60%), var(--bg); background-attachment: fixed; }
  ::selection { background: rgba(31,75,255,.35); }
  ::-webkit-scrollbar { width: 10px; height: 10px; }
  ::-webkit-scrollbar-track { background: var(--bg); }
  ::-webkit-scrollbar-thumb { background: var(--scroll); border-radius: 8px; }
  ::-webkit-scrollbar-thumb:hover { background: var(--scroll-hi); }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 6px; }

  .ic { width: 14px; height: 14px; stroke: currentColor; stroke-width: 2;
    stroke-linecap: round; stroke-linejoin: round; fill: none; flex: none; }

  header { position: sticky; top: 0; z-index: 50; background: var(--header-bg);
    backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
    border-bottom: 1px solid var(--border); padding: 12px 20px 14px; }
  /* checkered flag strip + red streak along the header's bottom edge */
  header::after { content: ''; position: absolute; left: 0; right: 0; bottom: -7px; height: 6px;
    background:
      linear-gradient(90deg, transparent 0 62%, var(--red) 62% 74%, transparent 74%) ,
      repeating-conic-gradient(var(--check) 0 25%, transparent 0 50%) 0 0 / 6px 6px;
    opacity: .6; pointer-events: none; }
  .hrow { display: flex; flex-wrap: wrap; gap: 9px; align-items: center; max-width: 1440px; margin: 0 auto; }
  .brand { display: flex; align-items: center; gap: 10px; margin-right: auto; }
  .mark { width: 48px; height: 48px; flex: none; display: grid; place-items: center; }
  .mark img { width: 48px; height: 48px; object-fit: contain;
    filter: drop-shadow(0 4px 14px rgba(31,75,255,.45)); }
  h1 { font-family: var(--disp); font-style: italic; font-size: 25px; font-weight: 800;
    letter-spacing: -.01em; white-space: nowrap; line-height: 1; text-transform: uppercase; }
  h1 b { color: var(--blue); font-weight: 900; }
  :root[data-theme="dark"] h1 b { color: #3d66ff; }
  h1 .tag { font-style: normal; font-weight: 600; font-size: 11px; letter-spacing: .12em;
    color: #fff; background: var(--blue); padding: 3px 8px 2px; border-radius: 4px;
    margin-left: 8px; vertical-align: 5px; transform: skewX(-10deg); display: inline-block; }
  h1 small { display: block; color: var(--faint); font-family: var(--font); font-style: normal; font-weight: 400;
    font-size: 11px; letter-spacing: 0; text-transform: none; margin-top: 5px; }

  .search { position: relative; }
  .search > .ic { position: absolute; left: 11px; top: 50%; transform: translateY(-50%);
    color: var(--faint); width: 13.5px; pointer-events: none; }
  input#fSearch { background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 8px 12px 8px 32px; font-size: 13px; font-family: var(--font);
    width: 210px; transition: border-color .18s, background .18s; }
  input#fSearch:hover { border-color: var(--border-hi); }
  input#fSearch:focus { border-color: var(--blue); outline: none; box-shadow: 0 0 0 3px rgba(31,75,255,.18); }
  input#fSearch::placeholder { color: var(--faint); }

  select, .btn { background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 8px 11px; font-size: 13px; font-family: var(--font);
    cursor: pointer; transition: border-color .18s, background .18s, color .18s;
    display: inline-flex; align-items: center; gap: 6px; }
  select:hover, .btn:hover { border-color: var(--border-hi); background: var(--card-hi); }
  .btn:active { transform: scale(.97); }
  .btn.on { border-color: var(--blue); color: #fff; background: var(--blue); }

  .tabs { display: flex; gap: 7px; flex-wrap: wrap; max-width: 1440px; margin: 12px auto 0; }
  .trow { display: flex; align-items: flex-start; gap: 10px; max-width: 1440px; margin: 14px auto 0; }
  .trow .tabs { flex: 1; margin: 0; }
  .tab { display: inline-flex; align-items: center; gap: 7px; background: var(--card);
    border: 1px solid var(--border); border-radius: 999px; padding: 6.5px 14px;
    font-size: 13px; color: var(--muted); cursor: pointer; user-select: none;
    transition: border-color .18s, background .18s, color .18s, transform .18s; }
  .tab:hover { border-color: var(--border-hi); color: var(--text); }
  .tab .cnt { font-family: var(--disp); font-weight: 600; font-size: 11.5px;
    background: var(--cnt-bg); padding: 0 7.5px; border-radius: 99px; line-height: 18px;
    font-variant-numeric: tabular-nums; }
  .tab.on { color: #fff; background: var(--blue); border-color: var(--blue);
    box-shadow: 0 6px 18px rgba(31,75,255,.35); }
  .tab.on .cnt { background: rgba(255,255,255,.22); }
  body.dragging .tab.droppable { border-style: dashed; border-color: var(--accent); }
  .tab.over { background: rgba(31,75,255,.25); color: var(--text); transform: scale(1.07); }

  .chips { display: flex; gap: 6px; flex-wrap: wrap; max-width: 1440px; margin: 9px auto 0; align-items: center; }
  .chips .lbl { font-family: var(--disp); font-style: italic; font-weight: 800; font-size: 12px;
    color: var(--faint); margin-right: 4px; letter-spacing: .04em; }
  .chip2 { display: inline-flex; align-items: center; gap: 5.5px; background: var(--card);
    border: 1px solid var(--border); border-radius: 999px; padding: 4.5px 12px;
    font-size: 12px; color: var(--muted); cursor: pointer; user-select: none;
    transition: border-color .18s, color .18s, background .18s;
    font-variant-numeric: tabular-nums; }
  .chip2 .ic { width: 12.5px; height: 12.5px; }
  .chip2:hover { border-color: var(--border-hi); color: var(--text); }
  .chip2.on { border-color: var(--accent); color: var(--accent); background: rgba(31,75,255,.1); }

  main { max-width: 1440px; margin: 26px auto; padding: 0 20px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(305px, 1fr)); gap: 18px; }

  .card { position: relative; background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; overflow: hidden; display: flex; flex-direction: column;
    transition: transform .22s cubic-bezier(.2,.7,.3,1), border-color .22s, box-shadow .22s;
    animation: fadeUp .45s cubic-bezier(.2,.7,.3,1) both; }
  .card:hover { transform: translateY(-3px); border-color: var(--blue);
    box-shadow: 0 14px 34px var(--shadow), 0 0 0 1px rgba(31,75,255,.25); }
  /* 真爆款 = checkered flag finish line on top */
  .card.outlier::before { content: ''; position: absolute; top: 0; left: 0; right: 0; height: 8px; z-index: 2;
    background:
      linear-gradient(90deg, var(--blue) 0 55%, var(--red) 55% 70%, transparent 70%),
      repeating-conic-gradient(#fff 0 25%, #0a0d16 0 50%) 0 0 / 8px 8px; }
  .card[draggable] { cursor: grab; }
  .card.lifting { opacity: .45; }
  .card.saved { border-color: var(--green); }
  @keyframes fadeUp { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }

  .embed { position: relative; width: 100%; aspect-ratio: 4/5; background: var(--embed); }
  .embed iframe { position: absolute; inset: 0; width: 100%; height: 100%; border: 0; }
  .embed .ph { position: absolute; inset: 0; display: grid; place-items: center;
    background: linear-gradient(110deg, var(--shim-a) 8%, var(--shim-b) 18%, var(--shim-a) 33%);
    background-size: 200% 100%; animation: shimmer 1.5s linear infinite; }
  .embed .ph .ic { width: 30px; height: 30px; color: var(--ghost); stroke-width: 1.6; }
  @keyframes shimmer { to { background-position-x: -200%; } }

  .meta { padding: 13px 15px 14px; display: flex; flex-direction: column; gap: 9px; }
  .row1 { display: flex; align-items: center; gap: 7px; font-size: 13px; flex-wrap: wrap; }
  .handle { color: var(--ghost); cursor: grab; display: inline-flex; }
  .handle .ic { width: 13px; height: 13px; }
  .who { font-weight: 700; color: var(--accent); text-decoration: none; }
  .who:hover { text-decoration: underline; }
  .badge { display: inline-flex; align-items: center; gap: 4px; font-size: 10.5px; font-weight: 500;
    padding: 2.5px 8px; border-radius: 999px; border: 1px solid var(--border); color: var(--muted); }
  .badge .ic { width: 10.5px; height: 10.5px; }
  .badge.bnew { color: var(--red); border-color: rgba(255,45,45,.45); background: rgba(255,45,45,.08); }
  .badge.bhorse { color: var(--orange); border-color: rgba(255,181,71,.45); background: rgba(255,181,71,.08); }
  .badge.bbait { color: var(--accent); border-color: rgba(31,75,255,.45); background: rgba(31,75,255,.08); }
  .date { margin-left: auto; color: var(--faint); font-size: 11px; font-variant-numeric: tabular-nums; }

  .nums { display: flex; gap: 6px; flex-wrap: wrap; }
  .num { display: inline-flex; align-items: center; gap: 5px; background: var(--inset);
    border: 1px solid var(--border); border-radius: 9px; padding: 4px 9px;
    font-size: 11px; color: var(--muted); }
  .num .ic { width: 11.5px; height: 11.5px; }
  .num b { font-family: var(--disp); color: var(--text); font-size: 13.5px; font-weight: 600;
    font-variant-numeric: tabular-nums; }
  .num.hot { border-color: rgba(255,45,45,.35); }
  .num.hot .ic, .num.hot b { color: var(--hot); }
  .num.hot b, .num.x b { font-style: italic; font-weight: 800; }
  .num.x { border-color: var(--blue); background: var(--blue); }
  .num.x .ic, .num.x b { color: #fff; }
  .num.er .ic, .num.er b { color: var(--green); }

  .cap { color: var(--muted); font-size: 12.5px; line-height: 1.6; display: -webkit-box;
    -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; cursor: pointer; }
  .cap.open { -webkit-line-clamp: unset; }
  .cap b { color: var(--text); font-weight: 700; }
  .ai { border-left: 3px solid var(--blue); background: rgba(31,75,255,.07);
    padding: 8px 11px; border-radius: 0 10px 10px 0; font-size: 12px; line-height: 1.65;
    color: var(--muted); }
  .ai b { color: var(--accent); font-weight: 700; }
  .mine { border-left: 3px solid var(--red); background: rgba(255,45,45,.06);
    padding: 8px 11px; border-radius: 0 10px 10px 0; font-size: 12px; line-height: 1.65;
    color: var(--muted); cursor: pointer; display: -webkit-box; -webkit-line-clamp: 4;
    -webkit-box-orient: vertical; overflow: hidden; white-space: pre-wrap; }
  .mine.open { -webkit-line-clamp: unset; }
  .mine b { color: var(--red); font-weight: 700; }

  .srow { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
  .srow label { font-size: 12px; color: var(--faint); }
  .status { flex: 1; padding: 6px 9px; font-size: 12.5px; }
  .status.s未处理 { color: var(--muted); }
  .status.s拍摄中 { color: var(--accent); border-color: rgba(31,75,255,.55); }
  .status.s已处理 { color: var(--green); border-color: rgba(63,214,143,.5); }
  .status.s跳过 { color: var(--red); border-color: rgba(255,45,45,.5); }
  .abtn { display: inline-flex; align-items: center; gap: 5px; background: var(--inset);
    color: var(--muted); border: 1px solid var(--border); border-radius: 9px;
    padding: 6px 10px; font-size: 11.5px; font-family: var(--font); cursor: pointer;
    text-decoration: none; transition: color .18s, border-color .18s, background .18s, transform .1s; }
  .abtn .ic { width: 12px; height: 12px; }
  .abtn:hover { color: #fff; background: var(--blue); border-color: var(--blue); }
  .abtn:active { transform: scale(.95); }

  .more { text-align: center; margin: 28px 0 44px; }
  .more button { background: var(--blue); color: #fff; border: 0;
    border-radius: 999px; padding: 11px 32px; font-size: 15px; font-family: var(--disp);
    font-style: italic; font-weight: 800; letter-spacing: .02em; cursor: pointer;
    box-shadow: 0 8px 22px rgba(31,75,255,.35); transition: transform .18s, box-shadow .18s; }
  .more button:hover { transform: translateY(-2px); box-shadow: 0 12px 28px rgba(31,75,255,.45); }

  .empty { color: var(--faint); text-align: center; padding: 70px 0; display: flex;
    flex-direction: column; align-items: center; gap: 12px; font-size: 14px; }
  .empty .ic { width: 34px; height: 34px; stroke-width: 1.5; color: var(--ghost); }

  footer { color: var(--faint); font-size: 11px; text-align: center; padding: 26px 22px 30px;
    display: flex; flex-direction: column; align-items: center; gap: 10px; }
  footer img { width: 36px; height: 36px; opacity: .85; }

  #toast { position: fixed; bottom: 26px; left: 50%; transform: translateX(-50%) translateY(8px);
    background: var(--card-hi); border: 1px solid var(--border-hi); border-radius: 11px;
    padding: 11px 20px; font-size: 13px; display: none; z-index: 99; opacity: 0;
    box-shadow: 0 12px 32px var(--shadow); transition: opacity .2s, transform .2s; }
  #toast.show { display: block; opacity: 1; transform: translateX(-50%) translateY(0); }

  .theme { display: inline-flex; gap: 2px; padding: 3px; background: var(--card);
    border: 1px solid var(--border); border-radius: 10px; }
  .theme button { display: inline-flex; align-items: center; justify-content: center; width: 30px; height: 28px;
    border: 0; border-radius: 7px; background: transparent; color: var(--faint); cursor: pointer;
    transition: color .18s, background .18s; }
  .theme button:hover { color: var(--text); }
  .theme button[aria-pressed="true"] { background: var(--blue); color: #fff; }
  .theme .ic { width: 15px; height: 15px; }
  /* ===== Team 1 controls: racing-badge parallelograms, blue chevrons, Kanit numbers ===== */
  input#fSearch, select, .btn { height: 36px; }
  select, .btn { border-radius: 8px; font-weight: 600; }
  select { appearance: none; -webkit-appearance: none; padding-right: 30px; }
  select, select:hover, select.btn, select.btn:hover {
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%231f4bff' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E");
    background-repeat: no-repeat; background-position: right 10px center; background-size: 12px; }
  select option { background: var(--card); color: var(--text); }
  select:hover, .btn:hover { border-color: var(--blue); box-shadow: 0 0 0 3px rgba(31,75,255,.14); }
  select:focus { border-color: var(--blue); outline: none; box-shadow: 0 0 0 3px rgba(31,75,255,.22); }
  .btn.on { box-shadow: 0 6px 18px rgba(31,75,255,.35); }

  /* parallelogram shape drawn behind the content, so the text itself stays upright */
  .tab, .chip2, .btn.primary { position: relative; isolation: isolate; background: transparent;
    border-color: transparent; border-radius: 0; --sk-bg: var(--card); --sk-bd: var(--border); }
  .tab::before, .chip2::before, .btn.primary::before { content: ''; position: absolute; inset: 0; z-index: -1;
    transform: skewX(-14deg); background: var(--sk-bg); border: 1px solid var(--sk-bd); border-radius: 5px;
    transition: background .18s, border-color .18s, box-shadow .18s; }
  .tab { padding: 7px 18px; font-weight: 600; }
  .tab .cnt { font-style: italic; font-weight: 800; }
  .tab:hover { --sk-bd: var(--blue); }
  .tab.on { background: transparent; border-color: transparent; box-shadow: none; color: #fff;
    --sk-bg: var(--blue); --sk-bd: var(--blue); }
  .tab.on::before { box-shadow: 0 6px 18px rgba(31,75,255,.4); }
  body.dragging .tab.droppable { border-color: transparent; --sk-bd: var(--accent); }
  body.dragging .tab.droppable::before { border-style: dashed; }
  .tab.over { background: transparent; --sk-bg: rgba(31,75,255,.28); --sk-bd: var(--blue); }

  .chip2 { padding: 5px 14px; font-weight: 500; }
  .chip2:hover { --sk-bd: var(--blue); }
  .chip2.on { background: transparent; border-color: transparent; color: #fff;
    --sk-bg: var(--blue); --sk-bd: var(--blue); }

  .btn.primary { color: #fff; --sk-bg: var(--blue); --sk-bd: var(--blue); padding: 8px 18px; margin-left: 4px; }
  .btn.primary:hover { background: transparent; box-shadow: none; --sk-bg: #3d66ff; --sk-bd: #3d66ff; }
  .btn.primary::before { box-shadow: 0 6px 18px rgba(31,75,255,.35); }

  .badge { border-radius: 4px; font-weight: 600; letter-spacing: .03em; }
  .badge:not([class*=" b"]) { font-family: var(--disp); font-style: italic; text-transform: uppercase;
    color: var(--text); background: var(--cnt-bg); border-color: transparent; }
  .num { border-radius: 7px; }

  .srow { flex-wrap: nowrap; gap: 6px; }
  .srow .status { flex: 1 1 60px; min-width: 0; }
  .abtn { height: 30px; border-radius: 7px; font-weight: 600; padding: 0 9px; flex: none; }
  .abtn.brief { background: var(--blue); border-color: var(--blue); color: #fff; }
  .abtn.brief:hover { background: #3d66ff; border-color: #3d66ff; }
  .status { height: 30px; padding: 0 28px 0 10px; border-radius: 7px; background-position: right 8px center; }

  .theme { border-radius: 9px; height: 36px; align-items: center; }
  .theme button { height: 28px; }
  .theme button[aria-pressed="true"] { box-shadow: 0 4px 12px rgba(31,75,255,.4); }

  #toast { font-weight: 600; border-width: 1px 1px 1px 4px; }

  @media (max-width: 640px) {
    h1 { font-size: 21px; } .mark, .mark img { width: 40px; height: 40px; }
    input#fSearch { width: 100%; } .search { flex: 1 1 100%; }
  }
  @media (prefers-reduced-motion: reduce) {
    * { animation: none !important; transition: none !important; }
  }
</style>
</head>
<body>
<svg style="display:none" xmlns="http://www.w3.org/2000/svg">
  <symbol id="i-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></symbol>
  <symbol id="i-moon" viewBox="0 0 24 24"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></symbol>
  <symbol id="i-monitor" viewBox="0 0 24 24"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/></symbol>
  <symbol id="i-flame" viewBox="0 0 24 24"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></symbol>
  <symbol id="i-search" viewBox="0 0 24 24"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></symbol>
  <symbol id="i-heart" viewBox="0 0 24 24"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.29 1.51 4.04 3 5.5l7 7Z"/></symbol>
  <symbol id="i-msg" viewBox="0 0 24 24"><path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/></symbol>
  <symbol id="i-users" viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></symbol>
  <symbol id="i-trend" viewBox="0 0 24 24"><path d="M22 7l-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/></symbol>
  <symbol id="i-zap" viewBox="0 0 24 24"><path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/></symbol>
  <symbol id="i-star" viewBox="0 0 24 24"><path d="M12 2l2.9 6.9 7.1.6-5.4 4.7 1.6 7-6.2-3.7-6.2 3.7 1.6-7L2 9.5l7.1-.6z"/></symbol>
  <symbol id="i-magnet" viewBox="0 0 24 24"><path d="m6 15-4-4 6.75-6.77a7.79 7.79 0 0 1 11 11L13 22l-4-4 6.39-6.36a2.14 2.14 0 0 0-3-3L6 15"/><path d="m5 8 4 4"/><path d="m12 15 4 4"/></symbol>
  <symbol id="i-copy" viewBox="0 0 24 24"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></symbol>
  <symbol id="i-clip" viewBox="0 0 24 24"><rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M9 12h6"/><path d="M9 16h6"/></symbol>
  <symbol id="i-ext" viewBox="0 0 24 24"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></symbol>
  <symbol id="i-key" viewBox="0 0 24 24"><circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/></symbol>
  <symbol id="i-video" viewBox="0 0 24 24"><path d="m10 8 6 4-6 4Z"/><rect x="2" y="4" width="20" height="16" rx="3"/></symbol>
  <symbol id="i-image" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/></symbol>
  <symbol id="i-layers" viewBox="0 0 24 24"><path d="M12 2 2 7l10 5 10-5-10-5z"/><path d="m2 17 10 5 10-5"/><path d="m2 12 10 5 10-5"/></symbol>
  <symbol id="i-grip" viewBox="0 0 24 24"><circle cx="9" cy="5" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="9" cy="19" r="1"/><circle cx="15" cy="5" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="15" cy="19" r="1"/></symbol>
  <symbol id="i-pct" viewBox="0 0 24 24"><path d="M19 5 5 19"/><circle cx="6.5" cy="6.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/></symbol>
  <symbol id="i-mic" viewBox="0 0 24 24"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></symbol>
</svg>
<header>
  <div class="hrow">
    <div class="brand">
      <div class="mark"><img src="data:image/webp;base64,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" alt="Team 1 logo"></div>
      <h1>Team <b>1</b><span class="tag">OOTD RADAR</span><small id="updated"></small></h1>
    </div>
    <div class="search"><svg class="ic"><use href="#i-search"/></svg>
      <input id="fSearch" placeholder="搜文案 / hashtag / 账号"></div>
    <select id="fTracker"><option value="">全部 Tracker</option></select>
    <select id="fComp"><option value="">全部 Competitor</option></select>
    <select id="fSort">
      <option value="x">按 爆款倍数 (vs 自家平均)</option>
      <option value="score">按 Viral Score</option>
      <option value="er">按 Engagement Rate</option>
      <option value="comments">按 Comments</option>
      <option value="likes">按 Likes</option>
      <option value="date">按 最新日期</option>
    </select>
    <button class="btn" id="fVideo"><svg class="ic"><use href="#i-video"/></svg>只看视频</button>

    <a class="btn primary" href="team.html" target="_top" title="工作台"><svg class="ic"><use href="#i-users"/></svg>工作台</a>
  </div>
  <div class="trow"><div class="tabs" id="tabs"></div>
    <div class="theme" role="group" aria-label="主题">
      <button type="button" data-t="light" title="浅色" aria-label="浅色"><svg class="ic"><use href="#i-sun"/></svg></button>
      <button type="button" data-t="dark" title="深色" aria-label="深色"><svg class="ic"><use href="#i-moon"/></svg></button>
      <button type="button" data-t="system" title="跟随系统" aria-label="跟随系统"><svg class="ic"><use href="#i-monitor"/></svg></button>
    </div>
  </div>
  <div class="chips" id="presets"></div>
  <div class="chips" id="trends"></div>
</header>
<main>
  <div class="grid" id="grid"></div>
  <div class="empty" id="empty" style="display:none"><svg class="ic"><use href="#i-search"/></svg>没有符合条件的帖子</div>
  <div class="more" id="moreWrap" style="display:none"><button id="moreBtn">载入更多</button></div>
</main>
<footer><img src="data:image/webp;base64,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" alt=""><span>@team1.ootd · 数据来源 Supabase · __SYNC_DAY__自动更新 · 状态更改即时同步全团队 · 视频由 Instagram 官方 embed 播放</span></footer>
<div id="toast"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const DATA = JSON.parse(document.getElementById('data').textContent);
const SUPA = '__SUPA_URL__';
const ANON = '__SUPA_ANON__';
const STATUSES = __STATUSES__;
document.getElementById('updated').textContent = '更新于 __UPDATED__';
const PAGE = 48;
let shown = PAGE;
let videoOnly = false;
let curTab = '全部';

const $ = id => document.getElementById(id);
const fmt = n => n >= 1e6 ? (n/1e6).toFixed(1)+'M' : n >= 1e3 ? (n/1e3).toFixed(1)+'K' : String(n);
const getKey = () => ANON;  // anon key is baked in — safe, can only change status
const I = n => '<svg class="ic"><use href="#i-' + n + '"/></svg>';
const esc = s => String(s).replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const byRec = {}; DATA.forEach(d => byRec[d.id] = d);
const TRENDS = __TRENDS__;
DATA.forEach(d => {
  d.days = d.date ? Math.max(0, Math.floor((Date.now() - new Date(d.date + 'T00:00:00')) / 864e5)) : null;
  d.horse = d.followers > 0 && d.followers < 50000 && ((d.x || 0) >= 2 || d.score >= 10);
});
const PRESETS = [
  { k: 'px', icon: 'trend', label: '真爆款 ×2+', f: d => (d.x || 0) >= 2 },
  { k: 'pn', icon: 'star', label: '近7天', f: d => d.days !== null && d.days <= 7 },
  { k: 'ph', icon: 'zap', label: '黑马', f: d => d.horse },
  { k: 'pb', icon: 'magnet', label: '引流帖', f: d => d.bait },
];
const presetOn = {};

function toast(msg, ok) {
  const t = $('toast'); t.textContent = msg; t.classList.add('show');
  t.style.borderColor = ok ? 'var(--green)' : 'var(--red)';
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2600);
}

// filters
const comps = [...new Set(DATA.map(d => d.competitor))].sort();
comps.forEach(c => { const o = document.createElement('option'); o.value = c; o.textContent = '@'+c; $('fComp').appendChild(o); });
[...new Set(DATA.map(d => d.tracker))].forEach(t => { const o = document.createElement('option'); o.value = t; o.textContent = t; $('fTracker').appendChild(o); });

function matchQ(d) {
  const q = ($('fSearch').value || '').trim().toLowerCase();
  return !q || (d.caption + ' ' + (d.tags || '') + ' ' + (d.transcript || '') + ' ' + (d.brk || '') + ' ' + d.competitor).toLowerCase().includes(q);
}

function basePool() {
  const t = $('fTracker').value, c = $('fComp').value;
  return DATA.filter(d => (!t || d.tracker === t) && (!c || d.competitor === c) && (!videoOnly || d.video)
    && matchQ(d) && PRESETS.every(p => !presetOn[p.k] || p.f(d)));
}

function filtered() {
  const s = $('fSort').value;
  let arr = basePool().filter(d => curTab === '全部' || d.status === curTab);
  const key = { score:'score', er:'er', comments:'comments', likes:'likes', x:'x' }[s];
  if (s === 'date') arr.sort((a,b) => (b.date||'').localeCompare(a.date||''));
  else arr.sort((a,b) => (b[key]||0) - (a[key]||0));
  return arr;
}

let dragRec = null;

function renderTabs() {
  const pool = basePool();
  const counts = { '全部': pool.length };
  STATUSES.forEach(s => counts[s] = pool.filter(d => d.status === s).length);
  $('tabs').innerHTML = '';
  ['全部', ...STATUSES].forEach(name => {
    const el = document.createElement('div');
    el.className = 'tab' + (curTab === name ? ' on' : '') + (name !== '全部' ? ' droppable' : '');
    el.innerHTML = esc(name) + ' <span class="cnt">' + counts[name] + '</span>';
    el.onclick = () => { curTab = name; shown = PAGE; render(); };
    if (name !== '全部') {
      el.ondragover = e => { if (dragRec) { e.preventDefault(); el.classList.add('over'); } };
      el.ondragleave = () => el.classList.remove('over');
      el.ondrop = e => {
        e.preventDefault(); el.classList.remove('over');
        const d = byRec[dragRec]; dragRec = null;
        if (d && d.status !== name) setStatus(d, name);
      };
    }
    $('tabs').appendChild(el);
  });
}

const io = new IntersectionObserver(entries => {
  entries.forEach(e => {
    if (e.isIntersecting) {
      const el = e.target, pid = el.dataset.pid;
      if (!el.querySelector('iframe')) {
        const f = document.createElement('iframe');
        f.src = 'https://www.instagram.com/p/' + pid + '/embed/';
        f.loading = 'lazy'; f.allow = 'autoplay; encrypted-media';
        el.appendChild(f);
      }
      io.unobserve(el);
    }
  });
}, { rootMargin: '400px' });

async function setStatus(d, val) {
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?post_id=eq.' + encodeURIComponent(d.id), {
      method: 'PATCH',
      headers: { 'apikey': ANON, 'Content-Type': 'application/json', 'Prefer': 'return=minimal' },
      body: JSON.stringify({ status: val })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    d.status = val;
    cacheStatus(d.id, val);
    toast('✓ @' + d.competitor + ' 已移到「' + val + '」', true);
  } catch (e) {
    toast('更新失败: ' + e.message + (String(e.message).includes('401') || String(e.message).includes('403') ? ' — 密钥无效?' : ''), false);
  }
  render();
}

function card(d, idx) {
  const el = document.createElement('div');
  el.className = 'card' + ((d.x || 0) >= 2 ? ' outlier' : '');
  el.style.animationDelay = Math.min(idx % PAGE, 14) * 30 + 'ms';
  el.draggable = true;
  el.ondragstart = e => {
    dragRec = d.id;
    e.dataTransfer.effectAllowed = 'move';
    el.classList.add('lifting');
    document.body.classList.add('dragging');
  };
  el.ondragend = () => {
    el.classList.remove('lifting');
    document.body.classList.remove('dragging');
    dragRec = null;
  };
  const typeIcon = d.video ? 'video' : (d.type === 'Carousel' ? 'layers' : 'image');
  const days = d.days, horse = d.horse;
  const ago = days === null ? '' : (days === 0 ? '今天' : days + '天前');
  const lines = (d.caption || '').split('\\n').map(l => l.trim()).filter(Boolean);
  const hook = lines[0] || '';
  const tr = (d.transcript && d.transcript !== '(转录失败)' && d.transcript !== '(无口播内容)') ? d.transcript : '';
  el.innerHTML = `
    <div class="embed" data-pid="${d.id}"><div class="ph"><svg class="ic"><use href="#i-${typeIcon}"/></svg></div></div>
    <div class="meta">
      <div class="row1">
        <span class="handle" title="拖到上方 tab 即可归类">${I('grip')}</span>
        <a class="who" href="https://www.instagram.com/${d.competitor}/" target="_blank">@${d.competitor}</a>
        <span class="badge">${d.type || '-'}</span>
        ${days !== null && days <= 7 ? '<span class="badge bnew">' + I('star') + '新帖</span>' : ''}
        ${horse ? '<span class="badge bhorse">' + I('zap') + '黑马</span>' : ''}
        ${d.bait ? '<span class="badge bbait" title="「留言XX」引流打法 — 评论被引流放大,漏斗设计值得学">' + I('magnet') + '引流</span>' : ''}
        <span class="date" title="${d.date || ''}">${ago}</span>
      </div>
      <div class="nums">
        <span class="num hot" title="Viral Score">${I('flame')}<b>${d.score}</b></span>
        ${(d.x || 0) >= 2 ? '<span class="num x" title="是自家平均热度的多少倍">' + I('trend') + '<b>×' + d.x + '</b></span>' : ''}
        <span class="num er" title="Engagement Rate">${I('pct')}<b>${d.er}%</b></span>
        <span class="num" title="Likes">${I('heart')}<b>${d.likes > 0 ? fmt(d.likes) : '隐藏'}</b></span>
        <span class="num" title="Comments">${I('msg')}<b>${fmt(d.comments)}</b></span>
        <span class="num" title="Followers">${I('users')}<b>${fmt(d.followers)}</b></span>
      </div>
      <div class="cap" onclick="this.classList.toggle('open')"></div>
      ${d.brk ? '<div class="ai" onclick="this.classList.toggle(&quot;open&quot;)"></div>' : ''}
      ${d.my ? '<div class="mine" onclick="this.classList.toggle(&quot;open&quot;)"></div>' : ''}
      <div class="srow"><label>状态</label><select class="status btn s${d.status}"></select>
        <button class="abtn copy" title="复制完整文案">${I('copy')}文案</button>
        ${tr ? '<button class="abtn mic" title="复制视频口播逐字稿">' + I('mic') + '口播</button>' : ''}
        ${d.my ? '<button class="abtn minec" title="复制我的改写口播稿(可直接拍)">' + I('mic') + '我的稿</button>' : ''}
        <button class="abtn brief" title="复制拍摄 Brief(数据+Hook+AI拆解+我的稿+口播稿+文案)">${I('clip')}Brief</button>
        <a class="abtn" href="${d.url}" target="_blank" title="打开 Instagram 原帖">${I('ext')}</a></div>
    </div>`;
  const capEl = el.querySelector('.cap');
  const restTxt = lines.slice(1).join('\\n');
  capEl.innerHTML = hook ? '<b>' + esc(hook) + '</b>' + (restTxt ? '<br>' + esc(restTxt).replace(/\\n/g, '<br>') : '') : '';
  const aiEl = el.querySelector('.ai');
  if (aiEl) aiEl.innerHTML = '<b>💡 AI 拆解</b><br>' + esc(d.brk).split(String.fromCharCode(10)).join('<br>');
  const myEl = el.querySelector('.mine');
  if (myEl) myEl.innerHTML = '<b>🎬 我的版本(可直接拍)</b><br>' + esc(d.my).split(String.fromCharCode(10)).join('<br>');
  const sel = el.querySelector('.status');
  STATUSES.forEach(s => { const o = document.createElement('option'); o.value = s; o.textContent = s; sel.appendChild(o); });
  sel.value = d.status;
  sel.onchange = () => setStatus(d, sel.value);
  el.querySelector('.copy').onclick = () =>
    navigator.clipboard.writeText(d.caption || '').then(() => toast('✓ 文案已复制', true));
  const micBtn = el.querySelector('.mic');
  if (micBtn) micBtn.onclick = () =>
    navigator.clipboard.writeText(tr).then(() => toast('✓ 口播稿已复制', true));
  const mineBtn = el.querySelector('.minec');
  if (mineBtn) mineBtn.onclick = () =>
    navigator.clipboard.writeText(d.my).then(() => toast('✓ 我的改写稿已复制', true));
  el.querySelector('.brief').onclick = () => {
    const NL = String.fromCharCode(10);
    const parts = ['🎬 爆款参考 @' + d.competitor + ((d.x || 0) >= 2 ? '(自家平均 ×' + d.x + ')' : ''),
      '📊 🔥' + d.score + ' | ER ' + d.er + '% | ❤️ ' + (d.likes > 0 ? fmt(d.likes) : '隐藏') +
      ' | 💬 ' + fmt(d.comments) + ' | 👥 ' + fmt(d.followers) + (ago ? ' | ' + ago : ''),
      '🔗 ' + d.url, '✍️ Hook: ' + hook];
    if (d.brk) parts.push('——— AI 拆解 ———', d.brk);
    if (d.my) parts.push('——— 我的版本(可直接拍)———', d.my);
    if (tr) parts.push('——— 竞对原口播稿 ———', tr);
    parts.push('——— 完整文案 ———', d.caption || '');
    navigator.clipboard.writeText(parts.join(NL)).then(() => toast('✓ Brief 已复制,可直接发给拍摄/剪辑', true));
  };
  io.observe(el.querySelector('.embed'));
  return el;
}

function render() {
  renderTabs();
  const arr = filtered();
  const grid = $('grid'); grid.innerHTML = '';
  arr.slice(0, shown).forEach((d, i) => grid.appendChild(card(d, i)));
  $('empty').style.display = arr.length ? 'none' : '';
  $('moreWrap').style.display = arr.length > shown ? '' : 'none';
}


function applyStatusCache() {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    Object.keys(c).forEach(rid => { const d = byRec[rid]; if (d) d.status = c[rid]; });
  } catch (e) {}
}

function cacheStatus(rid, val) {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    c[rid] = val; localStorage.setItem('st_cache', JSON.stringify(c));
  } catch (e) {}
}

// live status refresh (so weekly-baked page shows current statuses)
async function refreshStatuses() {
  applyStatusCache(); render();  // last-known statuses first
  if (Date.now() - (+localStorage.getItem('st_ts') || 0) < 600000) return;  // 10-min throttle
  localStorage.setItem('st_ts', String(Date.now()));
  const fresh = {};
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?select=post_id,status', { headers: { 'apikey': ANON } });
    if (!r.ok) return;
    (await r.json()).forEach(row => {
      const d = byRec[row.post_id];
      if (d) d.status = row.status || '未处理';
      if (row.status && row.status !== '未处理') fresh[row.post_id] = row.status;
    });
    localStorage.setItem('st_cache', JSON.stringify(fresh));
    render();
  } catch (e) {}
}

['fTracker','fComp','fSort'].forEach(id => $(id).onchange = () => { shown = PAGE; render(); });
$('fSearch').oninput = () => { shown = PAGE; render(); };
$('fVideo').onclick = () => { videoOnly = !videoOnly; $('fVideo').classList.toggle('on', videoOnly); shown = PAGE; render(); };
$('moreBtn').onclick = () => { shown += PAGE; render(); };

// preset quick filters
$('presets').innerHTML = '<span class="lbl">快筛</span>';
PRESETS.forEach(p => {
  const c = document.createElement('span'); c.className = 'chip2';
  c.innerHTML = I(p.icon) + esc(p.label);
  c.onclick = () => { presetOn[p.k] = !presetOn[p.k]; c.classList.toggle('on', presetOn[p.k]); shown = PAGE; render(); };
  $('presets').appendChild(c);
});

// trending hashtags among outlier posts
if (TRENDS.length) {
  $('trends').innerHTML = '<span class="lbl">爆款热词</span>';
  TRENDS.forEach(([tag, n]) => {
    const c = document.createElement('span'); c.className = 'chip2';
    c.textContent = '#' + tag + ' ' + n;
    c.onclick = () => { $('fSearch').value = $('fSearch').value === tag ? '' : tag; shown = PAGE; render(); };
    $('trends').appendChild(c);
  });
} else { $('trends').style.display = 'none'; }

render();
refreshStatuses();
</script>
<script>
(function () {
  var bs = document.querySelectorAll('.theme button');
  function mark() { bs.forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-t') === vrTheme.get())); }); }
  bs.forEach(function (b) { b.addEventListener('click', function () { vrTheme.set(b.getAttribute('data-t')); }); });
  document.addEventListener('themechange', mark);
  mark();
})();
</script>
</body>
</html>
"""


TEAM_TEMPLATE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<script>
/* 主题:light(默认)/ dark / system,存在 localStorage 'vr-theme',整个网站共用 */
(function () {
  var KEY = 'vr-theme', root = document.documentElement, pref = 'light';
  try { pref = localStorage.getItem(KEY) || 'light'; } catch (e) {}
  var mq = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;
  function apply() {
    var dark = pref === 'dark' || (pref === 'system' && mq && mq.matches);
    root.setAttribute('data-theme', dark ? 'dark' : 'light');
    root.setAttribute('data-theme-pref', pref);
  }
  function changed() { apply(); document.dispatchEvent(new Event('themechange')); }
  apply();
  window.vrTheme = {
    get: function () { return pref; },
    set: function (v) { pref = v; try { localStorage.setItem(KEY, v); } catch (e) {} changed(); }
  };
  if (mq && mq.addEventListener) mq.addEventListener('change', function () { if (pref === 'system') changed(); });
  window.addEventListener('storage', function (e) { if (e.key === KEY) { pref = e.newValue || 'light'; changed(); } });
})();
</script>
<title>工作台</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap" rel="stylesheet">
<style>
  :root {
    color-scheme: light;
    --bg: #f5f6fa; --card: #ffffff; --card-hi: #f2f4f8; --border: #e1e5ed; --border-hi: #c8d0dd;
    --text: #151b26; --muted: #586276; --faint: #8a93a4; --accent: #2563eb; --green: #11905a;
    --orange: #c2690b; --pink: #d6336c; --red: #d92d2d; --fire1: #ff8a3d; --fire2: #ff4d6d; --hot: #e0561f;
    --header-bg: rgba(245,246,250,.88); --inset: #f5f6fa; --embed: #eceff5;
    --shim-a: #eceff5; --shim-b: #f8f9fc; --scroll: #c8d0dd; --scroll-hi: #a9b3c3; --ghost: #b3bccb;
    --cnt-bg: rgba(21,27,38,.06); --shadow: rgba(30,40,60,.13); --overlay: rgba(245,246,250,.92);
  }
  :root[data-theme="dark"] {
    color-scheme: dark;
    --bg: #0a0d13; --card: #11151d; --card-hi: #151a24; --border: #1d2430; --border-hi: #2c3546;
    --text: #e8ecf3; --muted: #8a94a6; --faint: #5b6577; --accent: #5ea1ff; --green: #3fd68f;
    --orange: #f0a33f; --pink: #ff6b9d; --red: #ff5c5c; --fire1: #ff8a3d; --fire2: #ff4d6d; --hot: #ff7a4d;
    --header-bg: rgba(10,13,19,.86); --inset: #0c0f16; --embed: #080b10;
    --shim-a: #0b0e15; --shim-b: #121826; --scroll: #232c3b; --scroll-hi: #2c3546; --ghost: #2c3546;
    --cnt-bg: rgba(255,255,255,.06); --shadow: rgba(0,0,0,.45); --overlay: rgba(6,8,12,.88);
  }
  :root {
    --font:'Inter',-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;
    --disp:'Space Grotesk','Inter','PingFang SC','Microsoft YaHei',sans-serif;
  }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { background:var(--bg); color:var(--text); font-family:var(--font); -webkit-font-smoothing:antialiased; }
  ::selection { background:rgba(94,161,255,.3); }
  ::-webkit-scrollbar { width:10px; } ::-webkit-scrollbar-thumb { background:var(--scroll); border-radius:8px; }
  :focus-visible { outline:2px solid var(--accent); outline-offset:2px; border-radius:6px; }
  .ic { width:14px; height:14px; stroke:currentColor; stroke-width:2; stroke-linecap:round; stroke-linejoin:round; fill:none; flex:none; }

  header { position:sticky; top:0; z-index:50; background:var(--header-bg);
    backdrop-filter:blur(14px); border-bottom:1px solid var(--border); padding:13px 20px; }
  .hrow { display:flex; flex-wrap:wrap; gap:10px; align-items:center; max-width:1200px; margin:0 auto; }
  .brand { display:flex; align-items:center; gap:10px; margin-right:auto; }
  .mark { width:31px; height:31px; border-radius:9px; display:grid; place-items:center;
    background:linear-gradient(135deg,var(--fire1),var(--fire2)); box-shadow:0 4px 16px rgba(255,92,80,.35); }
  .mark .ic { width:17px; height:17px; color:#fff; }
  h1 { font-family:var(--disp); font-size:16.5px; font-weight:700; line-height:1.15; }
  h1 small { display:block; color:var(--faint); font-family:var(--font); font-weight:400; font-size:10.5px; }
  .me { display:flex; align-items:center; gap:8px; font-size:13px; color:var(--muted); cursor:pointer;
    background:var(--card); border:1px solid var(--border); border-radius:10px; padding:7px 12px;
    transition:border-color .18s; }
  .me:hover { border-color:var(--border-hi); }
  .me b { color:var(--text); }

  nav { display:flex; gap:7px; max-width:1200px; margin:12px auto 0; flex-wrap:wrap; }
  .ntab { display:inline-flex; align-items:center; gap:7px; background:var(--card);
    border:1px solid var(--border); border-radius:999px; padding:7px 16px; font-size:13.5px;
    color:var(--muted); cursor:pointer; user-select:none; transition:all .18s; }
  .ntab:hover { border-color:var(--border-hi); color:var(--text); }
  .ntab.on { color:var(--text); background:linear-gradient(135deg,rgba(255,138,61,.15),rgba(255,77,109,.15));
    border-color:rgba(255,120,90,.45); }

  main { max-width:1200px; margin:22px auto; padding:0 20px; }
  .page { display:none; } .page.on { display:block; }

  .stats { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:18px; }
  .stat { flex:1; min-width:130px; background:var(--card); border:1px solid var(--border);
    border-radius:14px; padding:14px 16px; }
  .stat .v { font-family:var(--disp); font-size:26px; font-weight:700; font-variant-numeric:tabular-nums; }
  .stat .l { color:var(--faint); font-size:12px; margin-top:2px; }
  .stat.sh .v { color:var(--orange); } .stat.dn .v { color:var(--green); } .stat.pd .v { color:var(--accent); }

  section { background:var(--card); border:1px solid var(--border); border-radius:16px;
    padding:16px 18px; margin-bottom:16px; }
  section h2 { font-size:14px; font-weight:600; display:flex; align-items:center; gap:8px; margin-bottom:12px; }
  section h2 .ic { color:var(--orange); }
  section h2 small { color:var(--faint); font-weight:400; font-size:11.5px; margin-left:auto; }
  .row { display:flex; align-items:center; gap:10px; padding:10px 0; border-top:1px solid var(--border);
    font-size:13px; flex-wrap:wrap; }
  .row .hookline { flex:1; min-width:200px; color:var(--text); overflow:hidden; text-overflow:ellipsis;
    white-space:nowrap; }
  .row .hookline small { color:var(--faint); display:block; font-size:11px; margin-top:1px; }
  .row .who2 { color:var(--accent); text-decoration:none; font-weight:600; font-size:12px; white-space:nowrap; }
  .xb { font-family:var(--disp); font-weight:600; font-size:11px; color:var(--orange);
    border:1px solid rgba(240,163,63,.4); background:rgba(240,163,63,.07); border-radius:99px;
    padding:2px 8px; white-space:nowrap; }
  .pill { display:inline-flex; align-items:center; gap:4px; background:var(--inset); color:var(--muted);
    border:1px solid var(--border); border-radius:9px; padding:5.5px 10px; font-size:11.5px;
    cursor:pointer; text-decoration:none; font-family:var(--font); transition:all .18s; white-space:nowrap; }
  .pill .ic { width:11px; height:11px; }
  .pill:hover { color:var(--accent); border-color:rgba(94,161,255,.5); }
  .pill.ok:hover { color:var(--green); border-color:rgba(63,214,143,.5); }
  .pill.bad:hover { color:var(--red); border-color:rgba(255,92,92,.5); }
  .none { color:var(--faint); font-size:13px; padding:14px 0 6px; }

  .act { display:flex; gap:9px; padding:7px 0; border-top:1px solid var(--border);
    font-size:12.5px; color:var(--muted); }
  .act time { color:var(--faint); font-variant-numeric:tabular-nums; white-space:nowrap; }
  .act b { color:var(--text); font-weight:600; }
  .act .to { color:var(--orange); }

  #radarWrap { height:calc(100vh - 150px); min-height:500px; border:1px solid var(--border);
    border-radius:16px; overflow:hidden; }
  #radarWrap iframe { width:100%; height:100%; border:0; }

  .sop { max-width:820px; }
  .sop h3 { font-size:15px; margin:22px 0 10px; display:flex; gap:8px; align-items:center; }
  .sop h3 .ic { color:var(--orange); }
  .sop ol { margin:0 0 8px 22px; color:var(--muted); font-size:13.5px; line-height:1.9; }
  .sop ol b { color:var(--text); }
  .sop p { color:var(--muted); font-size:13px; line-height:1.7; margin-bottom:6px; }
  .sop table { border-collapse:collapse; font-size:13px; margin:8px 0; }
  .sop td, .sop th { border:1px solid var(--border); padding:7px 14px; color:var(--muted); }
  .sop th { color:var(--text); background:var(--card-hi); }

  #mission { border:1px solid rgba(255,120,90,.35); border-radius:16px; padding:15px 18px;
    margin-bottom:14px; background:linear-gradient(135deg,rgba(255,138,61,.10),rgba(255,77,109,.10)); }
  #mission .mt { font-weight:600; font-size:14px; display:flex; gap:8px; align-items:center; }
  #mission .mt .ic { color:var(--orange); }
  #mission .md { color:var(--muted); font-size:12.5px; margin-top:5px; line-height:1.6; }
  #mission .md b { color:var(--text); font-family:var(--disp); }
  #overlay { position:fixed; inset:0; background:var(--overlay); backdrop-filter:blur(6px);
    z-index:200; display:none; place-items:center; }
  #overlay.show { display:grid; }
  .obox { background:var(--card); border:1px solid var(--border-hi); border-radius:18px;
    padding:28px 30px; width:min(92vw,380px); }
  .obox h2 { font-family:var(--disp); font-size:18px; margin-bottom:6px; }
  .obox p { color:var(--muted); font-size:13px; margin-bottom:16px; }
  .obox input, .obox select { width:100%; background:var(--inset); color:var(--text);
    border:1px solid var(--border); border-radius:10px; padding:10px 13px; font-size:14px;
    font-family:var(--font); margin-bottom:11px; }
  .obox input:focus, .obox select:focus { border-color:var(--accent); outline:none; }
  .obox button { width:100%; background:linear-gradient(135deg,var(--fire1),var(--fire2));
    color:#fff; border:0; border-radius:10px; padding:11px; font-size:14px; font-weight:600;
    font-family:var(--font); cursor:pointer; }
  .obox button:active { transform:scale(.98); }

  #toast { position:fixed; bottom:26px; left:50%; transform:translateX(-50%) translateY(8px);
    background:var(--card-hi); border:1px solid var(--border-hi); border-radius:11px;
    padding:11px 20px; font-size:13px; display:none; z-index:300; opacity:0;
    box-shadow:0 12px 32px var(--shadow); transition:opacity .2s, transform .2s; }
  #toast.show { display:block; opacity:1; transform:translateX(-50%) translateY(0); }
  .theme { display: inline-flex; gap: 2px; padding: 3px; background: var(--card);
    border: 1px solid var(--border); border-radius: 10px; }
  .theme button { display: inline-flex; align-items: center; justify-content: center; width: 30px; height: 28px;
    border: 0; border-radius: 7px; background: transparent; color: var(--faint); cursor: pointer;
    transition: color .18s, background .18s; }
  .theme button:hover { color: var(--text); }
  .theme button[aria-pressed="true"] { background: var(--card-hi); color: var(--accent);
    box-shadow: inset 0 0 0 1px var(--border-hi); }
  .theme .ic { width: 15px; height: 15px; }
  @media (prefers-reduced-motion: reduce) { * { animation:none!important; transition:none!important; } }
</style>
</head>
<body>
<svg style="display:none" xmlns="http://www.w3.org/2000/svg">
  <symbol id="i-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></symbol>
  <symbol id="i-moon" viewBox="0 0 24 24"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></symbol>
  <symbol id="i-monitor" viewBox="0 0 24 24"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/></symbol>
  <symbol id="i-flame" viewBox="0 0 24 24"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></symbol>
  <symbol id="i-user" viewBox="0 0 24 24"><path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></symbol>
  <symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></symbol>
  <symbol id="i-check" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></symbol>
  <symbol id="i-x" viewBox="0 0 24 24"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></symbol>
  <symbol id="i-ext" viewBox="0 0 24 24"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></symbol>
  <symbol id="i-video" viewBox="0 0 24 24"><path d="m10 8 6 4-6 4Z"/><rect x="2" y="4" width="20" height="16" rx="3"/></symbol>
  <symbol id="i-book" viewBox="0 0 24 24"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></symbol>
  <symbol id="i-radar" viewBox="0 0 24 24"><path d="M19.07 4.93A10 10 0 0 0 6.99 3.34"/><path d="M4 6h.01"/><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35"/><path d="M16.24 7.76A6 6 0 1 0 8.23 16.67"/><path d="M12 18h.01"/><path d="M17.99 11.66A6 6 0 0 1 15.77 16.67"/><circle cx="12" cy="12" r="2"/><path d="m13.41 10.59 5.66-5.66"/></symbol>
  <symbol id="i-arrow" viewBox="0 0 24 24"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></symbol>
</svg>
<header>
  <div class="hrow">
    <div class="brand">
      <div class="mark"><svg class="ic"><use href="#i-flame"/></svg></div>
      <h1>工作台<small id="updated"></small></h1>
    </div>
    <div class="theme" role="group" aria-label="主题">
      <button type="button" data-t="light" title="浅色" aria-label="浅色"><svg class="ic"><use href="#i-sun"/></svg></button>
      <button type="button" data-t="dark" title="深色" aria-label="深色"><svg class="ic"><use href="#i-moon"/></svg></button>
      <button type="button" data-t="system" title="跟随系统" aria-label="跟随系统"><svg class="ic"><use href="#i-monitor"/></svg></button>
    </div>
    <div class="me" id="meBtn" title="点击修改身份">
      <svg class="ic"><use href="#i-user"/></svg><span id="meLabel">未登记</span>
    </div>
  </div>
  <nav>
    <div class="ntab on" data-p="work"><svg class="ic"><use href="#i-clock"/></svg>今日工作</div>
    <div class="ntab" data-p="radar"><svg class="ic"><use href="#i-radar"/></svg>爆款雷达</div>
    <div class="ntab" data-p="sop"><svg class="ic"><use href="#i-book"/></svg>SOP</div>
  </nav>
</header>
<main>
  <div class="page on" id="p-work">
    <div id="mission"></div>
    <div class="stats">
      <div class="stat pd"><div class="v" id="stPending">–</div><div class="l">未处理(待挑选)</div></div>
      <div class="stat sh"><div class="v" id="stShoot">–</div><div class="l">拍摄中</div></div>
      <div class="stat dn"><div class="v" id="stDone">–</div><div class="l">已处理</div></div>
    </div>
    <section id="secShoot">
      <h2><svg class="ic"><use href="#i-video"/></svg>拍摄中队列<small>做完一条,点「完成」</small></h2>
      <div id="shootList"></div>
    </section>
    <section id="secPick">
      <h2><svg class="ic"><use href="#i-flame"/></svg>本周待挑选爆款 Top 8<small>看中就点「选中拍摄」,细看去爆款雷达</small></h2>
      <div id="pickList"></div>
    </section>
  </div>
  <div class="page" id="p-radar"><div id="radarWrap"></div></div>
  <div class="page sop" id="p-sop">
    <section>
      <h3><svg class="ic"><use href="#i-flame"/></svg>SOP-01 · Marketer 每周选题流程(周一,约30分钟)</h3>
      <ol>
        <li>打开<b>爆款雷达</b>,点快筛「<b>真爆款 ×2+</b>」+「<b>近7天</b>」</li>
        <li>看「爆款热词」确认本周主题方向(热词越多的主题越优先)</li>
        <li>挑 <b>3–5 条</b>适合改编的。标准:话题跟我们相关 / Hook 可复制 / 我们拍得出来</li>
        <li>每条点「<b>Brief</b>」复制 → 发到拍摄群</li>
        <li>把选中的卡片<b>拖到「拍摄中」</b></li>
        <li>明显不适合的拖「跳过」,保持未处理越少越好</li>
      </ol>
    </section>
    <section>
      <h3><svg class="ic"><use href="#i-video"/></svg>SOP-02 · Content Creator 拍摄改编流程(每条 ≤1天)</h3>
      <ol>
        <li>打开工作台「<b>今日工作</b>」,看拍摄中队列,从最旧的开始</li>
        <li>打开原帖看 <b>3 遍</b>:第1遍看整体 / 第2遍拆 Hook(前3秒为什么让人停下) / 第3遍记结构(几个镜头、什么节奏)</li>
        <li><b>改编不照抄</b>:换成我们的案例、口吻、行业。保留结构,替换内容</li>
        <li>拍摄 → 剪辑。<b>前3秒必须有钩子</b>,字幕开头即出</li>
        <li>发布后回到工作台,该条点「<b>完成</b>」</li>
      </ol>
    </section>
    <section>
      <h3><svg class="ic"><use href="#i-book"/></svg>SOP-03 · 状态定义(团队统一语言)</h3>
      <table>
        <tr><th>状态</th><th>意思</th><th>谁负责改</th></tr>
        <tr><td>未处理</td><td>还没人筛选过</td><td>Marketer 每周清理</td></tr>
        <tr><td>拍摄中</td><td>已选中,正在改编/拍摄/剪辑</td><td>Marketer 选中时拖入</td></tr>
        <tr><td>已处理</td><td>已发布或已完成改编</td><td>Creator 完成时点</td></tr>
        <tr><td>跳过</td><td>不适合我们,不再考虑</td><td>任何人</td></tr>
      </table>
    </section>
    <section>
      <h3><svg class="ic"><use href="#i-radar"/></svg>SOP-04 · 看到「引流」标签的帖子怎么学</h3>
      <p>带「引流」标的帖子,重点<b>不是内容,是漏斗</b>。记录三件事:</p>
      <ol>
        <li>留言<b>关键词</b>是什么?(例:留言「Start」)</li>
        <li>送的<b>诱饵</b>是什么?(模板 / 课程 / 清单)</li>
        <li>之后导去<b>哪里</b>?(DM 自动回复 → 链接 → 报名页)</li>
      </ol>
      <p>好的打法直接抄结构,用我们的 GHL / ManyChat 实现。</p>
    </section>
    <section>
      <h3><svg class="ic"><use href="#i-user"/></svg>SOP-05 · 竞对名单管理(发现好账号就加进来)</h3>
      <ol>
        <li>打开 Supabase「<b>competitors</b>」表,加一行</li>
        <li><b>Username</b>:贴账号名或 IG <b>主页</b>链接都行(带 ?igsh= 参数没关系;不要贴帖子链接)</li>
        <li><b>Tracker</b>:选 IG Competitors 或 AI Competitors</li>
        <li><b>Active</b>:打勾✅ — <b>没勾不会抓</b></li>
        <li>每周一自动生效;停止追踪 = 取消勾,不用删行</li>
      </ol>
      <p>加账号的标准:跟我们领域相关 / 内容有爆款相 / 值得学。发现雷达里某账号长期没爆款,把它 Active 取消,腾出额度换新的。</p>
    </section>
    <section>
      <h3><svg class="ic"><use href="#i-user"/></svg>SOP-06 · 第一次设置 & 常见问题</h3>
      <ol>
        <li><b>登记身份:</b>第一次打开工作台会弹「你是谁」→ 输名字、选角色。这决定你看到的任务卡和排版</li>
        <li><b>直接改状态:</b>雷达里把卡片拖到上方分类,或用卡片下拉选。看到绿色 ✓ 就成了。<b>不需要输任何密钥</b> —— 这套系统天生只允许改状态,改不了别的数据,所以安全无需登录</li>
      </ol>
      <p><b>常见问题:</b></p>
      <table>
        <tr><th>现象</th><th>原因</th><th>解决</th></tr>
        <tr><td>改了状态没反应 / 报错</td><td>网络断了,或页面是旧版</td><td>刷新页面(Ctrl+Shift+R)再试</td></tr>
        <tr><td>队友改的状态我看不到</td><td>页面最多 10 分钟同步一次</td><td>刷新页面即可;自己的改动是即时的</td></tr>
        <tr><td>网页打不开 / 数据是空的</td><td>每周自动更新那天可能还在跑</td><td>等 1 小时后再开;还不行找老板看 GitHub Actions</td></tr>
      </table>
      <p>状态存在云端(Supabase),换电脑、关机都不会丢,全团队实时共享。</p>
    </section>
  </div>
</main>
<div id="overlay"><div class="obox">
  <h2>👋 你是谁?</h2>
  <p>登记一次,方便团队知道是谁在操作。</p>
  <input id="oName" placeholder="你的名字" maxlength="20">
  <select id="oRole">
    <option value="Marketer">Marketer(选题/投放)</option>
    <option value="Content Creator">Content Creator(拍摄/剪辑)</option>
    <option value="Boss">Boss</option>
  </select>
  <button id="oSave">进入工作台</button>
</div></div>
<div id="toast"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const DATA = JSON.parse(document.getElementById('data').textContent);
const SUPA = '__SUPA_URL__';
const ANON = '__SUPA_ANON__';
document.getElementById('updated').textContent = '数据更新于 __UPDATED__';

const $ = id => document.getElementById(id);
const I = n => '<svg class="ic"><use href="#i-' + n + '"/></svg>';
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = n => n >= 1e6 ? (n/1e6).toFixed(1)+'M' : n >= 1e3 ? (n/1e3).toFixed(1)+'K' : String(n);
const getKey = () => ANON;  // anon key is baked in — safe, can only change status
const firstLine = c => ((c || '').split('\\n').map(l => l.trim()).filter(Boolean)[0] || '(无文案)');
const byRec = {}; DATA.forEach(d => byRec[d.id] = d);

function toast(msg, ok) {
  const t = $('toast'); t.textContent = msg; t.classList.add('show');
  t.style.borderColor = ok ? 'var(--green)' : 'var(--red)';
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2600);
}

// ---- mission card ----
function renderMission() {
  const role = localStorage.getItem('tm_role') || '';
  const name = localStorage.getItem('tm_name') || '';
  const pend = DATA.filter(d => d.status === '未处理').length;
  const hot = DATA.filter(d => d.status === '未处理' && (d.x || 0) >= 2).length;
  const queue = DATA.filter(d => d.status === '拍摄中').length;
  const done = DATA.filter(d => d.status === '已处理').length;
  const m = $('mission');
  if (role === 'Marketer') {
    m.innerHTML = '<div class="mt">' + I('flame') + esc(name) + ',任务:从待挑选里选出值得拍的</div>'
      + '<div class="md">待挑选 <b>' + pend + '</b> 条(其中真爆款 ×2+ 有 <b>' + hot + '</b> 条)'
      + ' · 从下面清单直接选,或去雷达细看</div>';
  } else if (role === 'Content Creator') {
    m.innerHTML = '<div class="mt">' + I('video') + esc(name) + ',任务:清空拍摄中队列</div>'
      + '<div class="md">队列还有 <b>' + queue + '</b> 条待做 · 已完成共 <b>' + done + '</b> 条</div>';
  } else {
    m.innerHTML = '<div class="mt">' + I('flame') + '团队概览</div>'
      + '<div class="md">待挑选 <b>' + pend + '</b> 条 · 拍摄中 <b>' + queue + '</b> 条 · 已完成 <b>' + done + '</b> 条</div>';
  }
}

function orderSections() {
  // Marketer sees picks first; Creator sees shooting queue first
  if ((localStorage.getItem('tm_role') || '') === 'Marketer') {
    $('secShoot').parentNode.insertBefore($('secPick'), $('secShoot'));
  } else {
    $('secPick').parentNode.insertBefore($('secShoot'), $('secPick'));
  }
}

// ---- identity ----
function meLabel() {
  const n = localStorage.getItem('tm_name'), r = localStorage.getItem('tm_role');
  $('meLabel').innerHTML = n ? '<b>' + esc(n) + '</b>&nbsp;· ' + esc(r || '') : '未登记';
}
function showOverlay() {
  $('oName').value = localStorage.getItem('tm_name') || '';
  $('oRole').value = localStorage.getItem('tm_role') || 'Marketer';
  $('overlay').classList.add('show');
}
$('oSave').onclick = () => {
  const n = $('oName').value.trim();
  if (!n) { $('oName').focus(); return; }
  localStorage.setItem('tm_name', n);
  localStorage.setItem('tm_role', $('oRole').value);
  $('overlay').classList.remove('show');
  meLabel(); orderSections(); renderMission();
  refreshStatuses();
};
$('meBtn').onclick = showOverlay;
meLabel();
if (!localStorage.getItem('tm_name')) showOverlay();

// ---- tabs ----
document.querySelectorAll('.ntab').forEach(t => t.onclick = () => {
  document.querySelectorAll('.ntab').forEach(x => x.classList.toggle('on', x === t));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('on', p.id === 'p-' + t.dataset.p));
  if (t.dataset.p === 'radar' && !$('radarWrap').querySelector('iframe')) {
    const f = document.createElement('iframe'); f.src = 'index.html'; $('radarWrap').appendChild(f);
  }
});

// ---- status write ----
async function setStatus(d, val) {
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?post_id=eq.' + encodeURIComponent(d.id), {
      method: 'PATCH',
      headers: { 'apikey': ANON, 'Content-Type': 'application/json', 'Prefer': 'return=minimal' },
      body: JSON.stringify({ status: val })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    d.status = val;
    cacheStatus(d.id, val);
    toast('✓ @' + d.competitor + ' → ' + val, true);
  } catch (e) {
    toast('失败: ' + e.message, false);
  }
  renderWork();
}

// ---- 今日工作 ----
function pillBtn(cls, icon, label) {
  return '<button class="pill ' + cls + '">' + I(icon) + label + '</button>';
}

function renderWork() {
  const pend = DATA.filter(d => d.status === '未处理');
  const shoot = DATA.filter(d => d.status === '拍摄中');
  const done = DATA.filter(d => d.status === '已处理');
  $('stPending').textContent = pend.length;
  $('stShoot').textContent = shoot.length;
  $('stDone').textContent = done.length;

  // shooting queue
  const sl = $('shootList'); sl.innerHTML = '';
  if (!shoot.length) sl.innerHTML = '<div class="none">队列是空的 — Marketer 去爆款雷达挑几条拖进「拍摄中」</div>';
  shoot.forEach(d => {
    const r = document.createElement('div'); r.className = 'row';
    r.innerHTML = '<a class="who2" href="https://www.instagram.com/' + d.competitor + '/" target="_blank">@' + esc(d.competitor) + '</a>'
      + ((d.x || 0) >= 2 ? '<span class="xb">×' + d.x + '</span>' : '')
      + '<span class="hookline">' + esc(firstLine(d.caption)) + '</span>'
      + '<a class="pill" href="' + d.url + '" target="_blank">' + I('ext') + '原帖</a>'
      + pillBtn('ok', 'check', '完成') + pillBtn('bad', 'x', '退回');
    const btns = r.querySelectorAll('button');
    btns[0].onclick = () => setStatus(d, '已处理');
    btns[1].onclick = () => setStatus(d, '未处理');
    sl.appendChild(r);
  });

  // picks
  const picks = pend.filter(d => (d.x || 0) >= 2).sort((a, b) => (b.x || 0) - (a.x || 0)).slice(0, 8);
  const pl = $('pickList'); pl.innerHTML = '';
  if (!picks.length) pl.innerHTML = '<div class="none">暂时没有 ×2 以上的未处理爆款 — 等周一自动抓新数据</div>';
  picks.forEach(d => {
    const r = document.createElement('div'); r.className = 'row';
    r.innerHTML = '<span class="xb">×' + d.x + '</span>'
      + '<a class="who2" href="https://www.instagram.com/' + d.competitor + '/" target="_blank">@' + esc(d.competitor) + '</a>'
      + '<span class="hookline">' + esc(firstLine(d.caption))
      + '<small>🔥' + d.score + ' · ER ' + d.er + '% · 💬' + fmt(d.comments) + '</small></span>'
      + '<a class="pill" href="' + d.url + '" target="_blank">' + I('ext') + '原帖</a>'
      + pillBtn('ok', 'video', '选中拍摄') + pillBtn('bad', 'x', '跳过');
    const btns = r.querySelectorAll('button');
    btns[0].onclick = () => setStatus(d, '拍摄中');
    btns[1].onclick = () => setStatus(d, '跳过');
    pl.appendChild(r);
  });
  renderMission();
}

function applyStatusCache() {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    Object.keys(c).forEach(rid => { const d = byRec[rid]; if (d) d.status = c[rid]; });
  } catch (e) {}
}

function cacheStatus(rid, val) {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    c[rid] = val; localStorage.setItem('st_cache', JSON.stringify(c));
  } catch (e) {}
}

// ---- live statuses from Supabase ----
async function refreshStatuses() {
  applyStatusCache(); renderWork();  // last-known statuses first
  if (Date.now() - (+localStorage.getItem('st_ts') || 0) < 600000) return;  // 10-min throttle
  localStorage.setItem('st_ts', String(Date.now()));
  const fresh = {};
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?select=post_id,status', { headers: { 'apikey': ANON } });
    if (!r.ok) return;
    (await r.json()).forEach(row => {
      const d = byRec[row.post_id];
      if (d) d.status = row.status || '未处理';
      if (row.status && row.status !== '未处理') fresh[row.post_id] = row.status;
    });
    localStorage.setItem('st_cache', JSON.stringify(fresh));
    renderWork();
  } catch (e) {}
}

orderSections();
renderMission();
renderWork();
refreshStatuses();
</script>
<script>
(function () {
  var bs = document.querySelectorAll('.theme button');
  function mark() { bs.forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-t') === vrTheme.get())); }); }
  bs.forEach(function (b) { b.addEventListener('click', function () { vrTheme.set(b.getAttribute('data-t')); }); });
  document.addEventListener('themechange', mark);
  mark();
})();
</script>
</body>
</html>
"""


def main():
    svc = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or SUPABASE_ANON_KEY or "").strip()
    if not svc:
        print("ERROR: SUPABASE_SERVICE_ROLE_KEY is not set.")
        sys.exit(1)
    if not SUPABASE_ANON_KEY:
        print("ERROR: SUPABASE_ANON_KEY is not set (needed for browser reads/writes).")
        sys.exit(1)
    if not SUPABASE_URL:
        print("ERROR: SUPABASE_URL is not set.")
        sys.exit(1)

    print("Fetching posts from Supabase...")
    rows = fetch_posts(svc)
    print(f"  {len(rows)} rows")
    posts = [normalize(r) for r in rows]
    posts = [p for p in posts if p]

    # de-dup by post id (keep first)
    seen, unique = set(), []
    for p in posts:
        if p["id"] not in seen:
            seen.add(p["id"])
            unique.append(p)

    # Only accounts still ticked `active` belong on the board. Unticking one in
    # Supabase hides it here; its rows stay in the table, so ticking it back
    # later brings the whole history with it.
    active = fetch_active_handles(svc)
    if active is not None:
        kept = [p for p in unique if _handle(p["competitor"]) in active]
        dropped = sorted({p["competitor"] for p in unique
                          if _handle(p["competitor"]) not in active})
        if kept:
            if dropped:
                print("  hidden (active not ticked): " + ", ".join(dropped))
            print(f"  {len(unique)} -> {len(kept)} posts after the active filter")
            unique = kept
        elif unique:
            print("  WARNING: that would hide every post - skipping the active "
                  "filter. Check the usernames in the competitors table.")

    # outlier multiplier: post score vs the account's own median score
    import statistics
    by_comp = {}
    for p in unique:
        by_comp.setdefault(p["competitor"], []).append(p["score"] or 0)
    for p in unique:
        scores = [s for s in by_comp[p["competitor"]] if s > 0]
        med = statistics.median(scores) if len(scores) >= 3 else 0
        p["x"] = round((p["score"] or 0) / med, 1) if med > 0 else 0

    # trending hashtags among outlier posts
    from collections import Counter
    cnt = Counter()
    for p in unique:
        if (p.get("x") or 0) >= 2 or (p["score"] or 0) >= 10:
            for tag in re.split(r"[,\s]+", p.get("tags") or ""):
                tag = tag.strip().lstrip("#").lower()
                if len(tag) >= 2:
                    cnt[tag] += 1
    trends = [[t, n] for t, n in cnt.most_common(15) if n >= 2][:10]

    myt = timezone(timedelta(hours=8))
    updated = datetime.now(myt).strftime("%Y-%m-%d %H:%M") + " (GMT+8)"
    payload = json.dumps(unique, ensure_ascii=False).replace("</", "<\\/")
    html = (
        HTML_TEMPLATE
        .replace("__BRAND__", BRAND)
        .replace("__SYNC_DAY__", SYNC_DAY)
        .replace("__DATA__", payload)
        .replace("__UPDATED__", updated)
        .replace("__SUPA_URL__", SUPABASE_URL)
        .replace("__SUPA_ANON__", SUPABASE_ANON_KEY)
        .replace("__STATUSES__", json.dumps(STATUSES, ensure_ascii=False))
        .replace("__TRENDS__", json.dumps(trends, ensure_ascii=False))
    )

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\nWrote {OUT_PATH} with {len(unique)} posts.")

    # team portal — slim payload (no captions beyond first 200 chars needed for hooks)
    team_html = (
        TEAM_TEMPLATE
        .replace("__DATA__", payload)
        .replace("__UPDATED__", updated)
        .replace("__SUPA_URL__", SUPABASE_URL)
        .replace("__SUPA_ANON__", SUPABASE_ANON_KEY)
    )
    team_path = os.path.join(os.path.dirname(OUT_PATH), "team.html")
    with open(team_path, "w", encoding="utf-8") as f:
        f.write(team_html)
    print(f"Wrote {team_path}")


if __name__ == "__main__":
    main()
