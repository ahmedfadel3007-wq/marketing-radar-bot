#!/usr/bin/env python3
"""
Marketing Radar Bot — بوت رصد السوشيال ميديا ماركتينج

Modes:
  alerts  -> كل ساعة: يرصد الجديد ويبعت تنبيه بس لو فيه حاجة جديدة
  daily   -> تقرير يومي: تريندات + تحليل + أفكار محتوى + المنافسين + Next Actions
  weekly  -> تقرير أسبوعي شامل (Weekly Marketing Intelligence)
  test    -> يبعت رسالة تجربة لديسكورد وتليجرام عشان تتأكد إن الربط شغال

Environment variables (GitHub Secrets):
  ANTHROPIC_API_KEY      (required except for test)
  DISCORD_WEBHOOK_URL    (optional)
  TELEGRAM_BOT_TOKEN     (optional)
  TELEGRAM_CHAT_ID       (optional)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CAIRO = ZoneInfo("Africa/Cairo")
STATE_FILE = ROOT / "state" / "seen.json"
REPORTS = ROOT / "reports"
USER_AGENT = "MarketingRadarBot/1.0 (+https://github.com)"

DISCORD_LIMIT = 1900
TELEGRAM_LIMIT = 3900


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def now_cairo() -> dt.datetime:
    return dt.datetime.now(CAIRO)


def log(msg: str) -> None:
    print(f"[{now_cairo():%Y-%m-%d %H:%M}] {msg}", flush=True)


def load_config() -> dict:
    with open(ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log("state file is corrupted; starting fresh")
    return {"urls": [], "titles": [], "trends": []}


def save_state(state: dict) -> None:
    state["urls"] = state.get("urls", [])[-3000:]
    state["titles"] = state.get("titles", [])[-300:]
    state["trends"] = state.get("trends", [])[-200:]
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def norm_url(url: str) -> str:
    """Normalise a URL so the same article isn't alerted twice."""
    if not url:
        return ""
    try:
        p = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return url.strip().lower()
    query = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(p.query)
        if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref", "igsh"))
    ]
    host = p.netloc.lower().removeprefix("www.")
    path = p.path.rstrip("/")
    q = urllib.parse.urlencode(query)
    return f"{host}{path}" + (f"?{q}" if q else "")


def repo_link(rel_path: str) -> str:
    server = os.getenv("GITHUB_SERVER_URL")
    repo = os.getenv("GITHUB_REPOSITORY")
    branch = os.getenv("GITHUB_REF_NAME", "main")
    if server and repo:
        return f"{server}/{repo}/blob/{branch}/{urllib.parse.quote(rel_path)}"
    return rel_path


# ----------------------------------------------------------------------------
# Claude
# ----------------------------------------------------------------------------

SYSTEM_PROMPT = """You are a senior social-media-marketing intelligence analyst working for a marketer at an agency in Egypt.
Rules:
- Use the web_search tool for every factual claim. Never invent facts, numbers, trends, campaigns or links.
- Every item you report must come from a page you actually found in this session, with its real URL.
- Paraphrase in your own words; never copy long passages from sources.
- Prefer original/authoritative sources (platform newsrooms, reputable marketing & fashion trade press, major Arabic news sites).
- Only public information.
- Your FINAL message must contain the requested JSON wrapped in <json> ... </json> tags, and nothing after the closing tag."""


def ask_claude(prompt: str, max_searches: int, cfg: dict) -> str:
    import anthropic  # imported lazily so `test` mode works without the package

    client = anthropic.Anthropic(timeout=600)
    messages: list[dict] = [{"role": "user", "content": prompt}]
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": max_searches}]
    collected: list[str] = []

    for attempt in range(8):
        resp = client.messages.create(
            model=cfg["model"],
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            messages=messages,
            tools=tools,
        )
        collected.extend(b.text for b in resp.content if getattr(b, "type", "") == "text")
        if resp.stop_reason == "pause_turn":
            # Long search turn: send the paused assistant message back unchanged to continue.
            messages = messages + [{"role": "assistant", "content": resp.content}]
            continue
        break
    log(f"Claude finished (stop_reason={resp.stop_reason}, usage={getattr(resp, 'usage', '')})")
    return "\n".join(collected)


def extract_json(text: str) -> dict:
    blocks = re.findall(r"<json>(.*?)</json>", text, flags=re.S)
    raw = blocks[-1] if blocks else text[text.find("{"): text.rfind("}") + 1]
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    return json.loads(raw)


def common_context(cfg: dict, mode: str) -> str:
    today = now_cairo()
    comps = ", ".join(cfg["competitors"])
    plats = ", ".join(cfg["platforms"])
    return (
        f"Today is {today:%A %Y-%m-%d}, time {today:%H:%M} (Africa/Cairo).\n"
        f"Scope: {cfg['focus']}\n"
        f"Platforms to cover: {plats}\n"
        f"Competitor brands to monitor: {comps}\n"
        f"Output language: {cfg['language_instruction']}\n"
        f"Search in BOTH English and Arabic. Mode: {mode}.\n"
    )


# ----------------------------------------------------------------------------
# Delivery: Discord + Telegram
# ----------------------------------------------------------------------------

def _chunks(text: str, limit: int) -> list[str]:
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:  # very long single line
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current.strip():
        parts.append(current)
    return parts


def _post(url: str, payload: dict, form: bool = False) -> None:
    if form:
        data = urllib.parse.urlencode(payload).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
    else:
        data = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"}
    headers["User-Agent"] = USER_AGENT
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                r.read()
            return
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="ignore")[:300]
            if e.code == 429 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {e.code}: {body}") from None


def send_discord(text: str) -> bool:
    url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        log("Discord: DISCORD_WEBHOOK_URL not set — skipped")
        return False
    for part in _chunks(text, DISCORD_LIMIT):
        # flags=4 -> suppress link previews so messages stay compact
        _post(url, {"content": part, "flags": 4, "allowed_mentions": {"parse": []}})
        time.sleep(1)
    log("Discord: sent")
    return True


def send_telegram(text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        log("Telegram: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set — skipped")
        return False
    plain = text.replace("**", "").replace("__", "")
    api = f"https://api.telegram.org/bot{token}/sendMessage"
    for part in _chunks(plain, TELEGRAM_LIMIT):
        _post(api, {"chat_id": chat_id, "text": part, "disable_web_page_preview": "true"}, form=True)
        time.sleep(0.5)
    log("Telegram: sent")
    return True


def deliver(text: str) -> None:
    errors = []
    for name, fn in (("Discord", send_discord), ("Telegram", send_telegram)):
        try:
            fn(text)
        except Exception as e:  # keep going if one channel fails
            errors.append(f"{name}: {e}")
            log(f"{name} FAILED: {e}")
    if errors:
        # Fail the workflow run so GitHub emails you, but only after reports are saved.
        raise SystemExit("Delivery errors: " + " | ".join(errors))


# ----------------------------------------------------------------------------
# Mode: alerts (hourly)
# ----------------------------------------------------------------------------

IMPORTANCE_ORDER = {"عالية": 0, "متوسطة": 1, "منخفضة": 2}


def run_alerts(cfg: dict, state: dict, dry: bool) -> None:
    recent_titles = "\n".join(f"- {t}" for t in state.get("titles", [])[-120:]) or "(none yet)"
    prompt = common_context(cfg, "hourly alerts") + f"""
TASK: Find what is GENUINELY NEW (published/announced in roughly the last 48 hours, where a date can be seen) in:
1) platform updates, algorithm changes, new ad products;
2) social media & fashion marketing trends;
3) notable new campaigns/ads/collections/offers from the competitor brands above or other notable fashion brands (Egypt/MENA + global);
4) Egypt/MENA market news that matters to marketers (regulations, consumer protection, seasonal sales).
Run about {cfg['max_searches']['alerts']} short, distinct searches (English + Arabic).

Already reported — DO NOT repeat these stories (even from a different site):
{recent_titles}

Skip evergreen guides, SEO listicles and old news. If nothing new qualifies, return an empty list.

Return JSON:
<json>{{"items": [{{
  "category": "تحديثات المنصات | تريندات | حملات السوق | حركة منافس | السوق المصري",
  "platform": "platform or source",
  "title": "short title (Egyptian Arabic)",
  "summary": "1-2 sentences: what happened + why it matters to a marketer",
  "importance": "عالية | متوسطة | منخفضة",
  "lang": "EN | AR",
  "published": "YYYY-MM-DD or unknown",
  "url": "https://...",
  "next_action": "one concrete next action and/or suggested content idea"
}}]}}</json>"""
    data = extract_json(ask_claude(prompt, cfg["max_searches"]["alerts"], cfg))
    seen = set(state.get("urls", []))
    new = []
    for it in data.get("items", []):
        key = norm_url(it.get("url", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        new.append(it)
    new.sort(key=lambda x: IMPORTANCE_ORDER.get(x.get("importance", ""), 3))

    if not new:
        log("لا جديد في هذه الدورة")
        return

    stamp = now_cairo()
    rel = f"reports/alerts/{stamp:%Y-%m}/{stamp:%Y-%m-%d}.md"
    path = ROOT / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    md = [f"\n## {stamp:%H:%M} — {len(new)} تحديث جديد\n"]
    msg = [f"🔔 **بوت الرصد: {len(new)} تحديث جديد** — {stamp:%Y-%m-%d %H:%M}"]
    icons = {"عالية": "🔥", "متوسطة": "📌", "منخفضة": "▫️"}
    for it in new:
        icon = icons.get(it.get("importance", ""), "•")
        md.append(
            f"- {icon} **{it.get('title','')}** ({it.get('platform','')} · {it.get('category','')})\n"
            f"  - {it.get('summary','')}\n"
            f"  - 👉 {it.get('next_action','')}\n"
            f"  - {it.get('url','')}"
        )
        msg.append(
            f"\n{icon} **{it.get('title','')}** — {it.get('platform','')}\n"
            f"{it.get('summary','')}\n"
            f"👉 {it.get('next_action','')}\n"
            f"🔗 {it.get('url','')}"
        )
    with open(path, "a", encoding="utf-8") as f:
        if path.stat().st_size == 0:
            f.write(f"# تنبيهات {stamp:%Y-%m-%d}\n")
        f.write("\n".join(md) + "\n")

    state.setdefault("urls", []).extend(norm_url(i["url"]) for i in new)
    state.setdefault("titles", []).extend(i.get("title", "") for i in new)
    save_state(state)
    msg.append(f"\n📁 الأرشيف: {repo_link(rel)}")
    text = "\n".join(msg)
    print(text) if dry else deliver(text)


# ----------------------------------------------------------------------------
# Mode: daily
# ----------------------------------------------------------------------------

def run_daily(cfg: dict, state: dict, dry: bool) -> None:
    week_ago = (now_cairo() - dt.timedelta(days=7)).strftime("%Y-%m-%d")
    recent_trends = [t["name"] for t in state.get("trends", []) if t.get("date", "") >= week_ago]
    recent = "\n".join(f"- {t}" for t in recent_trends) or "(none)"
    prompt = common_context(cfg, "daily report") + f"""
TASK — DAILY TRENDS REPORT. Run about {cfg['max_searches']['daily']} short, distinct searches (English + Arabic).

PART 1 — Trends: find the 5-8 most relevant CURRENT trends (trending Reels/TikTok formats and sounds, hashtags/challenges,
fashion aesthetics/styles/colors on social, Egypt/MENA social trends, viral brand moments, seasonal moments in the next 2 weeks).
Trends already reported in the last 7 days (only include again if there is a meaningful new development):
{recent}

PART 2 — Trend analysis for each trend: lifecycle stage, why it's trending, fashion fit 1-5, how brands can use it.

PART 3 — Content ideas: 6-10 ready-to-shoot ideas for fashion brands built on today's trends
(mix Reels/TikTok, carousel, stories, creator/UGC, offers). Hooks and captions in Egyptian Arabic.

PART 4 — Competitor monitoring: for each competitor brand, search its activity in the last ~48h (campaigns, collections,
offers, collabs, viral posts, ads — incl. public Meta Ad Library/news). Include ONLY brands with a real new finding.

PART 5 — 3-5 prioritized next actions for today/this week.

Return JSON:
<json>{{
 "headline": "one-line headline of the day",
 "trends": [{{"name":"","platform":"","type":"فورمات|صوت|هاشتاج|موضوع|ستايل","stage":"صاعد|في الذروة|بيهدى","why":"","fashion_fit":4,"how_to_use":"","market":"مصر|الخليج|عالمي","url":""}}],
 "ideas": [{{"idea":"","based_on":"","platform_format":"","hook":"","caption":"","brand_type":"","next_action":"","priority_timing":""}}],
 "competitors": [{{"brand":"","platform":"","move":"حملة|عرض|كولكشن|كولاب|إعلان","details":"","tactic":"","lesson":"","url":"","response":""}}],
 "next_actions": ["..."]
}}</json>"""
    data = extract_json(ask_claude(prompt, cfg["max_searches"]["daily"], cfg))
    today = now_cairo()
    rel = f"reports/daily/{today:%Y-%m}/{today:%Y-%m-%d}.md"
    path = ROOT / rel
    path.parent.mkdir(parents=True, exist_ok=True)

    md = [f"# 📊 تقرير التريندات اليومي — {today:%Y-%m-%d}", "", f"> {data.get('headline','')}", ""]
    md += ["## 🔥 التريندات وتحليلها", "",
           "| التريند | المنصة | النوع | المرحلة | للفاشون | ليه طالع | إزاي تستغله | المصدر |",
           "|---|---|---|---|---|---|---|---|"]
    for t in data.get("trends", []):
        md.append(f"| {t.get('name','')} | {t.get('platform','')} | {t.get('type','')} | {t.get('stage','')} | "
                  f"{t.get('fashion_fit','')}/5 | {t.get('why','')} | {t.get('how_to_use','')} | [لينك]({t.get('url','')}) |")
    md += ["", "## 💡 أفكار محتوى جاهزة", ""]
    for i, idea in enumerate(data.get("ideas", []), 1):
        md += [f"### {i}. {idea.get('idea','')}",
               f"- **مبنية على:** {idea.get('based_on','')}",
               f"- **المنصة والفورمات:** {idea.get('platform_format','')}",
               f"- **الهوك:** {idea.get('hook','')}",
               f"- **الكابشن:** {idea.get('caption','')}",
               f"- **مناسبة لـ:** {idea.get('brand_type','')}",
               f"- **👉 الخطوة الجاية:** {idea.get('next_action','')}",
               f"- **الأولوية والتوقيت:** {idea.get('priority_timing','')}", ""]
    md += ["## 👀 حركة المنافسين", ""]
    comps = data.get("competitors", [])
    if not comps:
        md.append("مفيش حركة جديدة ملحوظة النهارده.")
    for c in comps:
        md += [f"### {c.get('brand','')} — {c.get('move','')} ({c.get('platform','')})",
               f"- {c.get('details','')}",
               f"- **التكتيك:** {c.get('tactic','')}",
               f"- **الدرس المستفاد:** {c.get('lesson','')}",
               f"- **👉 الرد المقترح:** {c.get('response','')}",
               f"- {c.get('url','')}", ""]
    md += ["## ✅ الخطوات الجاية (Next Actions)", ""]
    md += [f"- [ ] {a}" for a in data.get("next_actions", [])]
    path.write_text("\n".join(md) + "\n", encoding="utf-8")

    state.setdefault("trends", []).extend({"date": f"{today:%Y-%m-%d}", "name": t.get("name", "")} for t in data.get("trends", []))
    state.setdefault("urls", []).extend(norm_url(c.get("url", "")) for c in comps if c.get("url"))
    save_state(state)

    msg = [f"📊 **تقرير التريندات اليومي — {today:%Y-%m-%d}**", data.get("headline", ""), "", "🔥 **أهم التريندات:**"]
    for t in data.get("trends", []):
        msg.append(f"• **{t.get('name','')}** ({t.get('platform','')} · {t.get('stage','')} · فاشون {t.get('fashion_fit','')}/5)\n  {t.get('how_to_use','')}")
    msg += ["", "💡 **أفكار محتوى:**"]
    for idea in data.get("ideas", [])[:6]:
        msg.append(f"• **{idea.get('idea','')}** — {idea.get('platform_format','')}\n  🎬 الهوك: {idea.get('hook','')}")
    msg += ["", "👀 **المنافسين:**"]
    msg += [f"• **{c.get('brand','')}**: {c.get('details','')}\n  👉 {c.get('response','')}" for c in comps] or ["• مفيش حركة جديدة ملحوظة"]
    msg += ["", "✅ **Next Actions:**"] + [f"{n}. {a}" for n, a in enumerate(data.get("next_actions", []), 1)]
    msg += ["", f"📄 التقرير الكامل: {repo_link(rel)}"]
    text = "\n".join(msg)
    print(text) if dry else deliver(text)


# ----------------------------------------------------------------------------
# Mode: weekly
# ----------------------------------------------------------------------------

def _recent_reports(days: int = 7, max_chars: int = 45000) -> str:
    cutoff = (now_cairo() - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    files = sorted(
        p for sub in ("daily", "alerts") for p in (REPORTS / sub).rglob("*.md") if p.stem >= cutoff
    )
    out = ""
    for p in files:
        out += f"\n\n===== {p.relative_to(ROOT)} =====\n" + p.read_text(encoding="utf-8")
    return out[-max_chars:] if out else "(no reports saved this week yet)"


def run_weekly(cfg: dict, state: dict, dry: bool) -> None:
    today = now_cairo()
    start = today - dt.timedelta(days=7)
    week_range = f"{start:%Y-%m-%d} → {today:%Y-%m-%d}"
    prompt = common_context(cfg, "weekly report") + f"""
TASK — WEEKLY MARKETING INTELLIGENCE REPORT for {week_range}.
Below are this week's saved daily reports and alerts. Use them as the main input, then run about
{cfg['max_searches']['weekly']} extra searches to fill gaps: the week's biggest platform/algorithm/ad-product changes,
fashion marketing news, Egypt/MENA market & consumer news, and seasonal moments in the next 2-4 weeks.

THIS WEEK'S SAVED REPORTS:
{_recent_reports()}

Return JSON:
<json>{{
 "executive_summary": ["5 bullets"],
 "platform_updates": [{{"platform":"","change":"","impact":"","url":""}}],
 "trend_analysis": [{{"name":"","stage":"صاعد|في الذروة|بيهدى","verdict":"اركب عليه دلوقتي|راقب|سيبه","fashion_fit":4,"note":"","url":""}}],
 "competitors": {{"per_brand":[{{"brand":"","summary":"","tactics":"","url":""}}],"patterns":[""],"opportunities":[""]}},
 "weekly_content_plan": [{{"day":"الأحد","platform_format":"","idea":"","hook":"","caption":""}}],
 "next_actions": [{{"action":"","why":"","owner":"فريق الكونتنت|الميديا باينج|الكريتيف|السوشيال","deadline":""}}],
 "upcoming_moments": [{{"date":"","moment":"","prep":""}}],
 "sources": ["https://..."]
}}</json>"""
    data = extract_json(ask_claude(prompt, cfg["max_searches"]["weekly"], cfg))
    iso = today.isocalendar()
    rel = f"reports/weekly/{iso.year}-W{iso.week:02d}.md"
    path = ROOT / rel
    path.parent.mkdir(parents=True, exist_ok=True)

    md = [f"# 📈 تقرير الماركتينج الأسبوعي — {week_range}", "", "## الملخص التنفيذي", ""]
    md += [f"- {b}" for b in data.get("executive_summary", [])]
    md += ["", "## تحديثات المنصات والخوارزميات", ""]
    md += [f"- **{u.get('platform','')}**: {u.get('change','')} — *الأثر:* {u.get('impact','')} ([مصدر]({u.get('url','')}))"
           for u in data.get("platform_updates", [])]
    md += ["", "## تحليل التريندات", "", "| التريند | المرحلة | القرار | للفاشون | ملاحظة |", "|---|---|---|---|---|"]
    md += [f"| [{t.get('name','')}]({t.get('url','')}) | {t.get('stage','')} | {t.get('verdict','')} | {t.get('fashion_fit','')}/5 | {t.get('note','')} |"
           for t in data.get("trend_analysis", [])]
    comp = data.get("competitors", {}) or {}
    md += ["", "## رصد المنافسين", ""]
    md += [f"- **{c.get('brand','')}**: {c.get('summary','')} — *التكتيك:* {c.get('tactics','')} ([مصدر]({c.get('url','')}))"
           for c in comp.get("per_brand", [])]
    md += ["", "**أنماط في السوق:**"] + [f"- {p}" for p in comp.get("patterns", [])]
    md += ["", "**فرص محدش واخد باله منها:**"] + [f"- {o}" for o in comp.get("opportunities", [])]
    md += ["", "## أفكار محتوى للأسبوع الجاي", "", "| اليوم | المنصة/الفورمات | الفكرة | الهوك | الكابشن |", "|---|---|---|---|---|"]
    md += [f"| {d.get('day','')} | {d.get('platform_format','')} | {d.get('idea','')} | {d.get('hook','')} | {d.get('caption','')} |"
           for d in data.get("weekly_content_plan", [])]
    md += ["", "## ✅ Next Actions", "", "| الأكشن | ليه | المسؤول | الديدلاين |", "|---|---|---|---|"]
    md += [f"| {a.get('action','')} | {a.get('why','')} | {a.get('owner','')} | {a.get('deadline','')} |"
           for a in data.get("next_actions", [])]
    md += ["", "## مواسم ومناسبات جاية", ""]
    md += [f"- **{m.get('date','')} — {m.get('moment','')}**: {m.get('prep','')}" for m in data.get("upcoming_moments", [])]
    md += ["", "## المصادر", ""] + [f"- {s}" for s in data.get("sources", [])]
    path.write_text("\n".join(md) + "\n", encoding="utf-8")

    msg = [f"📈 **تقرير الماركتينج الأسبوعي — {week_range}**", "", "**الملخص التنفيذي:**"]
    msg += [f"• {b}" for b in data.get("executive_summary", [])]
    msg += ["", "✅ **Next Actions للأسبوع الجاي:**"]
    msg += [f"{n}. {a.get('action','')} — {a.get('owner','')} ({a.get('deadline','')})"
            for n, a in enumerate(data.get("next_actions", []), 1)]
    msg += ["", f"📄 التقرير الكامل: {repo_link(rel)}"]
    text = "\n".join(msg)
    print(text) if dry else deliver(text)


# ----------------------------------------------------------------------------

def run_test() -> None:
    deliver(f"✅ **بوت رصد الماركتينج متوصّل!** — {now_cairo():%Y-%m-%d %H:%M}\n"
            "من دلوقتي هتوصلك هنا التنبيهات والتقارير اليومية والأسبوعية.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Marketing Radar Bot")
    ap.add_argument("mode", choices=["alerts", "daily", "weekly", "test"])
    ap.add_argument("--dry-run", action="store_true", help="print messages instead of sending them")
    args = ap.parse_args()

    if args.mode == "test":
        run_test()
        return
    if not os.getenv("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is not set (add it in GitHub → Settings → Secrets and variables → Actions)")

    cfg, state = load_config(), load_state()
    {"alerts": run_alerts, "daily": run_daily, "weekly": run_weekly}[args.mode](cfg, state, args.dry_run)


if __name__ == "__main__":
    main()
