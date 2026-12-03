#!/usr/bin/env python3
"""
ناقل مجاني: بيقرا الشيت اللي بوت Claude بيكتب فيه، ويبعت أي صفوف جديدة
على ديسكورد (وتليجرام لو متظبط)، ويحدّث بيانات التطبيق docs/data.json.
مفيش أي ذكاء اصطناعي هنا، فمفيش أي تكلفة.

التشغيل:  python relay.py            (عادي)
          python relay.py --dry-run  (يطبع الرسايل بس من غير ما يبعت)
"""
import base64
import csv
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

# الاتنين دول بيتحطوا في GitHub Secrets (مش في الكود) عشان محدش يشوفهم
SHEET_ID = os.environ.get("SHEET_ID", "").strip()          # رقم الشيت السري
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")          # باسورد التطبيق
PBKDF2_ITER = 250000

# كل تاب في الشيت: رقمه (gid) وأسامي الأعمدة بالترتيب
TABS = {
    "alerts": (961142479, ["time", "category", "platform", "title", "summary", "importance", "lang", "link", "next"]),
    "trends": (101, ["date", "trend", "platform", "type", "stage", "why", "fashion", "how", "market", "link"]),
    "ideas": (102, ["date", "idea", "trend", "format", "hook", "caption", "brand_type", "status", "next", "priority"]),
    "competitors": (103, ["brand", "type", "notes", "active"]),
    "moves": (104, ["date", "brand", "platform", "move", "details", "tactic", "lesson", "link", "next"]),
    "weekly": (105, ["week", "summary", "actions", "link"]),
    "daily": (106, ["date", "headline", "summary", "jobs", "design", "ideas", "campaigns", "actions"]),
}
# المفتاح اللي بنعرف بيه الصف (عشان ما نبعتهوش مرتين)
KEY_COLS = {
    "alerts": ["time", "title", "link"],
    "trends": ["date", "trend"],
    "ideas": ["date", "idea"],
    "moves": ["date", "brand", "details"],
    "weekly": ["week"],
    "daily": ["date"],
}
NOTIFY_ORDER = ["daily", "alerts", "moves", "trends", "ideas", "weekly"]
MAX_ITEMS_PER_MSG = 20      # أقصى عدد عناصر من كل نوع في الرسالة الواحدة
KEEP_IN_APP = 400           # أقصى عدد صفوف من كل نوع في التطبيق

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(ROOT, "state", "relay_seen.json")
DATA_FILE = os.path.join(ROOT, "docs", "data.json")
CAIRO = timezone(timedelta(hours=2))
DRY_RUN = "--dry-run" in sys.argv


# ---------------------------------------------------------------- reading
def fetch_tab(gid):
    url = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid={gid}"
    req = urllib.request.Request(url, headers={"User-Agent": "marketing-radar-relay"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read().decode("utf-8-sig", errors="replace")
            ctype = r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            return None             # التاب مش موجود (لسه)
        if e.code in (401, 403):
            raise SystemExit("❌ الشيت مش متشارك. خليه: Share → Anyone with the link → Viewer")
        raise
    if "text/html" in ctype or body.lstrip().lower().startswith(("<!doctype", "<html")):
        raise SystemExit("❌ الشيت مش متشارك. خليه: Share → Anyone with the link → Viewer")
    return list(csv.reader(io.StringIO(body)))


def read_all():
    data = {}
    for name, (gid, cols) in TABS.items():
        rows = fetch_tab(gid)
        if rows is None:
            print(f"ℹ️ التاب {name} مش موجود، هتخطاه")
            data[name] = []
            continue
        items = []
        for row in rows[1:]:                       # أول صف = العناوين
            row = [c.strip() for c in row] + [""] * len(cols)
            item = dict(zip(cols, row[: len(cols)]))
            if name == "competitors" and not item["active"]:
                continue                           # سطر ملاحظات مش براند
            if any(item.values()):
                items.append(item)
        data[name] = items
        print(f"✓ {name}: {len(items)} صف")
    return data


# ---------------------------------------------------------------- filtering
# نفس القواعد في docs/reports.js
_AR = "\u0621-\u0652"
EGYPT = re.compile(
    rf"(?:^|[^{_AR}])[وف]?(?:[بلك]?(?:ال)?|لل)مصر(?:ي|ية|يين|يات|يه|يا|ى)?(?![{_AR}])"
    r"|القاهرة|[اإ]سكندرية|الجيزة|الساحل الشمالي|فرعون|فراعنة|egypt|\bcairo\b|\bEGP\b|\.eg(?![a-z0-9-])", re.I)
JOBS = re.compile(r"طلبات?\s+(?:ال)?شغل|خمسات|mostaql|khamsat|\bbayt\b|مستقل\s+و|وظايف|وظائف", re.I)


def is_egypt(s):
    return bool(EGYPT.search(s) or EGYPT.search(urllib.parse.unquote(s)))


# رضوى: فاشون، أكل ومشروبات، تصميم وباكدجينج بس
_OUT = r"عقار|سيارة|سيارات|عربيات|بيوتي|بنوك|فينتك|تيليكوم|دهانات"
OUT = re.compile(_OUT)
OUT_TAG = re.compile(_OUT + r"|تعليم|ترفيه|حفلات|أبلكيشنز")
# تقارير اتكتبت قبل 4 ديسمبر كانت لقارئ تاني: براندات برّه المجالات من غير ما يتقال مجالها
OLD_UNTIL = "2026-12-04"
OLD_DROP = re.compile(r"\b(?:Visa|Jotun|Parker|ORA)\b", re.ASCII)
OLD_EDITS = [("/MINI", ""), ("وMINI ", ""), ("Bath & Body Works و", ""), (" + إعلانات تفاعلية لاختيار اللون", "")]


def _tags(s):
    return [t.strip() for t in re.split(r"[،,/]", s) if t.strip()]


def in_scope(key, line, date):
    """السطر بعد ما نشيل منه اللي برّه المجالات، أو فاضي لو كله برّه."""
    if date < OLD_UNTIL:
        for a, b in OLD_EDITS:
            line = line.replace(a, b)
        if OLD_DROP.search(line):
            return ""
    if key == "design":                                  # • التريند — المجالات — اللينك
        p = line.split(" — ")
        if len(p) >= 3:
            if OUT.search(p[0]):
                return ""
            every = _tags(p[1])
            kept = [t for t in every if not OUT_TAG.search(t)]
            if not kept:
                return ""
            if len(kept) < len(every):
                p[1] = "، ".join(kept)
            return " — ".join(p)
    if key == "ideas":                                   # • المجال: الفكرة
        m = re.match(r"^(?:•\s*)?([^:]{1,30}):(.*)$", line)
        if m:
            return "" if all(OUT_TAG.search(t) for t in _tags(m[1])) or OUT.search(m[2]) else line
    return "" if OUT.search(line) else line


def clean_text(key, text, date):
    kept = (l.strip() for l in (text or "").splitlines())
    kept = (in_scope(key, l, date) for l in kept if l and not is_egypt(l) and not JOBS.search(l))
    return "\n".join(l for l in kept if l)


def sanitize(data):
    """قبل أي إرسال أو تشفير: مفيش محتوى مصري ولا طلبات شغل، والتقارير في مجالات رضوى بس."""
    out = {}
    for tab, items in data.items():
        if tab in ("daily", "weekly"):            # تقارير: نشيل السطر مش التقرير كله
            out[tab] = [{k: (v if k in ("date", "week") else clean_text(k, v, x.get("date") or x.get("week", "")))
                         for k, v in x.items() if k != "jobs"} for x in items]
        else:
            out[tab] = [x for x in items if not any(is_egypt(v) for v in x.values())]
    return out


def row_key(tab, item):
    raw = tab + "|" + "|".join(item.get(c, "") for c in KEY_COLS[tab])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- formatting
IMP = {"عالية": "🔴", "متوسطة": "🟠", "منخفضة": "🟢"}


def link(u):
    return f"<{u}>" if u.startswith("http") else u


def clip(s, n):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def clip_lines(s, n):
    """زي clip بس بيحافظ على السطور (للتقرير الأسبوعي)"""
    lines = [re.sub(r"[ \t]+", " ", l).strip() for l in (s or "").splitlines()]
    s = "\n".join(l for l in lines if l)
    return s if len(s) <= n else s[: n - 1] + "…"


def fmt_alerts(items):
    rank = {"عالية": 0, "متوسطة": 1, "منخفضة": 2}
    items = sorted(items, key=lambda x: rank.get(x["importance"], 3))
    out = [f"🔔 **{len(items)} تحديث جديد في السوق**"]
    for x in items[:MAX_ITEMS_PER_MSG]:
        block = [f"{IMP.get(x['importance'], '•')} **{clip(x['title'], 200)}**"
                 + (f"  ·  {x['platform']}" if x["platform"] else "")]
        if x["summary"]:
            block.append(f"> {clip(x['summary'], 350)}")
        if x["next"]:
            block.append(f"👉 {clip(x['next'], 250)}")
        if x["link"]:
            block.append(link(x["link"]))
        out.append("\n".join(block))
    return out, len(items)


def fmt_trends(items):
    out = [f"📈 **تريندات جديدة ({len(items)})**"]
    for x in items[:MAX_ITEMS_PER_MSG]:
        meta = " · ".join(v for v in [x["platform"], x["stage"],
                                       f"فاشون {x['fashion']}/5" if x["fashion"] else ""] if v)
        block = [f"🔥 **{clip(x['trend'], 200)}**" + (f"\n{meta}" if meta else "")]
        if x["how"]:
            block.append(f"👉 {clip(x['how'], 300)}")
        if x["link"]:
            block.append(link(x["link"]))
        out.append("\n".join(block))
    return out, len(items)


def fmt_ideas(items):
    out = [f"💡 **أفكار محتوى جديدة ({len(items)})**"]
    for x in items[:MAX_ITEMS_PER_MSG]:
        block = [f"💡 **{clip(x['idea'], 200)}**" + (f"  ·  {x['format']}" if x["format"] else "")]
        if x["hook"]:
            block.append(f"🎬 الهوك: {clip(x['hook'], 200)}")
        if x["next"]:
            block.append(f"👉 {clip(x['next'], 200)}" + (f"  ({clip(x['priority'], 80)})" if x["priority"] else ""))
        out.append("\n".join(block))
    return out, len(items)


def fmt_moves(items):
    out = [f"👀 **حركة المنافسين ({len(items)})**"]
    for x in items[:MAX_ITEMS_PER_MSG]:
        block = [f"🏷️ **{x['brand']}**" + (f" — {x['move']}" if x["move"] else "")
                 + (f"  ·  {x['platform']}" if x["platform"] else "")]
        if x["details"]:
            block.append(f"> {clip(x['details'], 300)}")
        if x["lesson"]:
            block.append(f"📌 {clip(x['lesson'], 200)}")
        if x["next"]:
            block.append(f"👉 {clip(x['next'], 200)}")
        if x["link"]:
            block.append(link(x["link"]))
        out.append("\n".join(block))
    return out, len(items)


def fmt_weekly(items):
    out = []
    for x in items[:3]:
        block = [f"📊 **التقرير الأسبوعي — {x['week']}**"]
        if x["summary"]:
            block.append(clip_lines(x["summary"], 1200))
        if x["actions"]:
            block.append("✅ **الخطوات الجاية:**\n" + clip_lines(x["actions"], 1200))
        if x["link"]:
            block.append(link(x["link"]))
        out.append("\n\n".join(block))
    return out, len(items)


def app_id(tab, item):
    """نفس رقم العنصر اللي التطبيق بيحسبه (FNV-1a) عشان اللينك يفتح التقرير نفسه"""
    s = tab + "|" + "|".join(item.get(c, "") for c in KEY_COLS[tab])
    b = s.encode("utf-16-le")                    # زي charCodeAt في JavaScript
    h = 2166136261
    for i in range(0, len(b), 2):
        h = ((h ^ int.from_bytes(b[i:i + 2], "little")) * 16777619) & 0xFFFFFFFF
    digits, out = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while True:
        h, r = divmod(h, 36)
        out = digits[r] + out
        if not h:
            return out


DAILY_SECTIONS = [("design", "🎨 تريندات الديزاين والإعلانات"),
                  ("ideas", "💡 أفكار جاهزة للتصميم"), ("campaigns", "📣 الحملات والمنافسين"),
                  ("actions", "✅ الخطوات الجاية")]


def fmt_daily(items):
    out = []
    for x in items[-2:]:
        block = [f"📰 **التقرير اليومي — {x['date']}**" + (f"\n**{clip(x['headline'], 200)}**" if x["headline"] else "")]
        if x["summary"]:
            block.append(clip_lines(x["summary"], 700))
        for key, title in DAILY_SECTIONS:
            if x.get(key):
                block.append(f"**{title}**\n" + clip_lines(x[key], 900))
        url = app_url()
        if url:
            block.append(f"📖 اقرا التقرير كامل في التطبيق: {url}#daily/{app_id('daily', x)}")
        out.append("\n\n".join(block))
    return out, len(items)


FORMATTERS = {"alerts": fmt_alerts, "trends": fmt_trends, "ideas": fmt_ideas,
              "moves": fmt_moves, "weekly": fmt_weekly, "daily": fmt_daily}


def app_url():
    if os.environ.get("APP_URL"):
        return os.environ["APP_URL"]
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return ""


def build_message(blocks, total, shown):
    parts = list(blocks)
    if total > shown:
        parts.append(f"➕ و {total - shown} كمان في التطبيق")
    url = app_url()
    if url:
        parts.append(f"📱 التطبيق: {url}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- sending
def chunks(text, limit):
    pieces, cur = [], ""
    for para in text.split("\n\n"):
        while len(para) > limit:
            pieces.append(para[:limit])
            para = para[limit:]
        if len(cur) + len(para) + 2 > limit:
            pieces.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        pieces.append(cur)
    return [p for p in pieces if p.strip()]


def post_json(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "marketing-radar-relay"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:          # rate limit: استنى وجرب تاني
                time.sleep(3 + attempt * 3)
                continue
            raise SystemExit(f"❌ الإرسال فشل ({e.code}): {e.read()[:300]!r}")


def send_discord(text):
    hook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not hook:
        return False
    for part in chunks(text, 1900):
        post_json(hook, {"content": part, "flags": 4, "allowed_mentions": {"parse": []}})
        time.sleep(1)
    return True


def to_plain(text):
    text = text.replace("**", "")
    return re.sub(r"<(https?://[^>\s]+)>", r"\1", text)


def send_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat):
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for part in chunks(to_plain(text), 3900):
        post_json(url, {"chat_id": chat, "text": part, "disable_web_page_preview": True})
        time.sleep(1)
    return True


def deliver(text):
    if DRY_RUN:
        print("\n------ رسالة ------\n" + text)
        return
    sent = [n for n, f in (("Discord", send_discord), ("Telegram", send_telegram)) if f(text)]
    print("📨 اتبعتت على: " + (", ".join(sent) if sent else "ولا حاجة (مفيش webhook/token متظبط)"))


# ---------------------------------------------------------------- state & app data
def load_state():
    if not os.path.exists(STATE_FILE):
        return None
    with open(STATE_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_state(keys):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"keys": keys[-8000:]}, f, ensure_ascii=False, indent=0)


def encrypt_payload(payload):
    """تشفير AES-256-GCM بمفتاح مأخوذ من الباسورد (PBKDF2-SHA256) — التطبيق بيفكّه في المتصفح."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    salt, iv = os.urandom(16), os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", APP_PASSWORD.encode("utf-8"), salt, PBKDF2_ITER, 32)
    ct = AESGCM(key).encrypt(iv, raw, None)
    b64 = lambda b: base64.b64encode(b).decode("ascii")
    return {"v": 1, "enc": "AES-GCM", "kdf": "PBKDF2-SHA256", "iter": PBKDF2_ITER,
            "salt": b64(salt), "iv": b64(iv), "data": b64(ct)}


def write_app_data(data):
    if not APP_PASSWORD:
        print("⚠️ مفيش APP_PASSWORD في الـ Secrets — مش هكتب بيانات التطبيق عشان ما تبقاش مكشوفة")
        return
    payload = {k: (v[-KEEP_IN_APP:] if k != "competitors" else v) for k, v in data.items()}
    # بصمة للمحتوى (متربوطة بالباسورد) عشان ما نعملش commit لو مفيش جديد
    fp = hashlib.sha256((APP_PASSWORD + "|" + json.dumps(payload, ensure_ascii=False, sort_keys=True))
                        .encode("utf-8")).hexdigest()
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, encoding="utf-8") as f:
                if json.load(f).get("fp") == fp:
                    print("ℹ️ بيانات التطبيق ما اتغيرتش")
                    return
        except (json.JSONDecodeError, AttributeError, OSError):
            pass
    payload["updated"] = datetime.now(CAIRO).strftime("%Y-%m-%d %H:%M")
    out = encrypt_payload(payload)
    out["fp"] = fp
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print("✓ اتحدّث docs/data.json (متشفّر 🔒)")


# ---------------------------------------------------------------- main
def main():
    if "--test" in sys.argv:
        deliver("✅ **تجربة اتصال** — رادار الماركتينج واصل هنا تمام 👌")
        return
    if not SHEET_ID:
        print("⚠️ مفيش SHEET_ID في GitHub Secrets — ضيفه عشان البوت يشتغل. مفيش حاجة اتعملت.")
        return
    data = sanitize(read_all())
    state = load_state()
    all_keys = [row_key(t, x) for t in KEY_COLS for x in data.get(t, [])]

    if state is None:
        # أول تشغيل: نعتبر كل اللي في الشيت قديم عشان ما نغرقش القناة
        counts = " · ".join(f"{len(data[t])} {n}" for t, n in
                            [("alerts", "تنبيه"), ("trends", "تريند"), ("ideas", "فكرة"), ("moves", "حركة منافس")])
        msg = ("✅ **بوت رصد الماركتينج اشتغل!**\n\n"
               f"في الشيت دلوقتي: {counts}\n"
               "من دلوقتي أي حاجة جديدة هتوصلك هنا أول بأول 🔔")
        url = app_url()
        if url:
            msg += f"\n\n📱 افتح التطبيق وشوف كل التقارير: {url}"
        deliver(msg)
        if not DRY_RUN:
            save_state(all_keys)
        write_app_data(data)
        return

    kept = list(state.get("keys", []))
    seen = set(kept)
    sent_any = False
    for tab in NOTIFY_ORDER:
        new = [x for x in data.get(tab, []) if row_key(tab, x) not in seen]
        if not new:
            continue
        blocks, total = FORMATTERS[tab](new)
        if tab == "daily":
            deliver("\n\n".join(blocks))   # اللينك جوّه التقرير نفسه
        else:
            shown = min(total, MAX_ITEMS_PER_MSG if tab != "weekly" else 3)
            deliver(build_message(blocks, total, shown))
        sent_any = True
        if not DRY_RUN:                 # نسجّل بعد كل نوع عشان لو حصل فشل ما يتكررش اللي اتبعت
            for x in new:
                k = row_key(tab, x)
                if k not in seen:
                    seen.add(k)
                    kept.append(k)
            save_state(kept)
    if not sent_any:
        print("لا جديد")
    write_app_data(data)


if __name__ == "__main__":
    main()
