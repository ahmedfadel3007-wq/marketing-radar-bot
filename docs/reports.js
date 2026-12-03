"use strict";
/* خانة "التقارير": بتقرا تاب "التقرير اليومي" من data.json المتشفّر.
   بتتحمّل بعد سكريبت index.html وبتستخدم T / esc / LS / $ / state / render منه. */
(() => {
  /* ---------- اللي ما يظهرش أبداً (نفس القواعد في relay.py) ---------- */
  const AR_L = "\\u0621-\\u0652";
  const EGYPT = new RegExp(
    `(?:^|[^${AR_L}])[وف]?(?:[بلك]?(?:ال)?|لل)مصر(?:ي|ية|يين|يات|يه|يا|ى)?(?![${AR_L}])` +
    "|القاهرة|[اإ]سكندرية|الجيزة|الساحل الشمالي|فرعون|فراعنة|egypt|\\bcairo\\b|\\bEGP\\b|\\.eg(?![a-z0-9-])", "i");
  const JOBS = /طلبات?\s+(?:ال)?شغل|خمسات|mostaql|khamsat|\bbayt\b|مستقل\s+و|وظايف|وظائف/i;
  const decoded = s => { try { return decodeURIComponent(s); } catch (e) { return s; } };
  const isEgypt = s => EGYPT.test(s) || EGYPT.test(decoded(s));
  /* رضوى: فاشون، أكل ومشروبات، تصميم وباكدجينج بس */
  const OUT = /عقار|سيارة|سيارات|عربيات|بيوتي|بنوك|فينتك|تيليكوم|دهانات/;
  const OUT_TAG = /عقار|سيارة|سيارات|عربيات|بيوتي|بنوك|فينتك|تيليكوم|دهانات|تعليم|ترفيه|حفلات|أبلكيشنز/;
  /* تقارير اتكتبت قبل 4 ديسمبر كانت لقارئ تاني: براندات برّه المجالات من غير ما يتقال مجالها */
  const OLD_UNTIL = "2026-12-04", OLD_DROP = /\b(?:Visa|Jotun|Parker|ORA)\b/;
  const OLD_EDITS = [["/MINI", ""], ["وMINI ", ""], ["Bath & Body Works و", ""], [" + إعلانات تفاعلية لاختيار اللون", ""]];
  const tags = s => s.split(/[،,\/]/).map(t => t.trim()).filter(Boolean);
  function inScope(key, line, date) {
    if (date < OLD_UNTIL) {
      for (const [a, b] of OLD_EDITS) line = line.split(a).join(b);
      if (OLD_DROP.test(line)) return "";
    }
    if (key === "design") {                       // • التريند — المجالات — اللينك
      const p = line.split(" — ");
      if (p.length >= 3) {
        if (OUT.test(p[0])) return "";
        const all = tags(p[1]), kept = all.filter(t => !OUT_TAG.test(t));
        if (!kept.length) return "";
        if (kept.length < all.length) p[1] = kept.join("، ");
        return p.join(" — ");
      }
    }
    if (key === "ideas") {                        // • المجال: الفكرة
      const m = line.match(/^(?:•\s*)?([^:]{1,30}):(.*)$/);
      if (m) return tags(m[1]).every(t => OUT_TAG.test(t)) || OUT.test(m[2]) ? "" : line;
    }
    return OUT.test(line) ? "" : line;
  }
  const lines = (v, key, date) => String(v || "").split("\n").map(l => l.trim())
    .filter(l => l && l !== "—" && !isEgypt(l) && !JOBS.test(l))
    .map(l => inScope(key, l, date)).filter(Boolean);

  /* عمود "طلبات الشغل" (jobs) مش في القايمة دي عن قصد */
  const SECTIONS = [["summary", "الملخص"], ["design", "🎨 تريندات الديزاين"], ["ideas", "💡 الأفكار"],
    ["campaigns", "📣 الحملات والمنافسين"], ["actions", "✅ الخطوات الجاية"]];

  Object.assign(EN, {
    "التقارير": "Reports", "التقرير الأسبوعي": "Weekly report",
    "التقرير اليومي": "Daily report", "الملخص": "Summary",
    "🎨 تريندات الديزاين": "🎨 Design trends", "💡 الأفكار": "💡 Ideas", "📣 الحملات والمنافسين": "📣 Campaigns & competitors",
    "✅ الخطوات الجاية": "✅ Next steps", "التقارير مقفولة": "Reports are locked",
    "اكتبي الباسورد مرة واحدة وهيفضل محفوظ على الجهاز ده.": "Enter the password once; it stays on this device.",
    "الباسورد غلط، جربي تاني": "Wrong password, try again", "الباسورد": "Password", "افتحي": "Open",
    "بيحمّل…": "Loading…", "مقدرتش أجيب التقارير. اتأكدي من النت وجربي تاني.": "Couldn't load reports. Check your connection and try again.",
    "جربي تاني": "Try again", "لسه مفيش تقارير.": "No reports yet.", "مفيش تقرير مطابق للبحث.": "No report matches your search.",
    "→ رجوع": "← Back", "⬇️ حفظ PDF": "⬇️ Save PDF", "من شاشة الطباعة اختاري «حفظ كـ PDF».": "In the print screen, choose “Save as PDF”.",
    "التقرير ده مش موجود لسه. ممكن ياخد شوية دقايق لحد ما يظهر.": "This report isn't here yet. It can take a few minutes to appear.",
    "محتويات الأسبوع": "This week", "تقرير": "Report", "الأسبوع لسه ما خلصش.": "The week isn't over yet.",
    "أيام من غير تقرير:": "Days without a report:", "اقفلي التقارير على الجهاز ده": "Lock reports on this device",
    "آخر تحديث للتقارير: ": "Reports updated: ", "من": "From", "ليوم": "to", "عدد التقارير:": "Reports:", "أسبوع": "Week"
  });

  let DAYS = null, UPDATED_AT = "", status = "idle", pushed = false;
  const opened = new Map();   // الأسابيع اللي المستخدمة فتحتها أو قفلتها

  /* ---------- تواريخ ---------- */
  const utc = d => new Date(d + "T00:00:00Z");
  const iso = d => d.toISOString().slice(0, 10);
  const addDays = (d, n) => { const x = utc(d); x.setUTCDate(x.getUTCDate() + n); return iso(x); };
  const weekStart = d => addDays(d, -utc(d).getUTCDay());            // الأحد → السبت
  const cairoToday = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo" }).format(new Date());
  const fmt = (d, opt) => new Intl.DateTimeFormat(LANG === "en" ? "en-GB" : "ar-EG-u-nu-latn",
    Object.assign({ timeZone: "UTC" }, opt)).format(utc(d));
  const longDay = d => fmt(d, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const range = s => {
    const e = addDays(s, 6), y = s.slice(0, 4) === e.slice(0, 4) ? {} : { year: "numeric" };
    return `${T("من")} ${fmt(s, Object.assign({ weekday: "long", day: "numeric", month: "long" }, y))} ${T("ليوم")} ${fmt(e, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}`;
  };

  /* ---------- البيانات ---------- */
  function clean(rows) {
    const byDate = new Map();
    for (const r of Array.isArray(rows) ? rows : []) {
      const date = String(r.date || "").trim();
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || isNaN(utc(date))) continue;
      const x = { date, headline: lines(r.headline, "headline", date)[0] || "" };
      for (const [k] of SECTIONS) x[k] = lines(r[k], k, date);
      if (x.headline || SECTIONS.some(([k]) => x[k].length)) byDate.set(date, x);
    }
    return [...byDate.values()].sort((a, b) => (a.date < b.date ? 1 : -1));   // الأحدث فوق
  }
  const b64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  async function decrypt(box, pw) {
    const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(pw), "PBKDF2", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey({ name: "PBKDF2", salt: b64(box.salt), iterations: box.iter, hash: "SHA-256" },
      base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(box.iv) }, key, b64(box.data));
    return JSON.parse(new TextDecoder().decode(plain));
  }
  let loading = null;
  function load() {
    if (loading) return loading;
    const pw = LS.get("pw", "");
    if (!pw) { if (status !== "wrong") status = "locked"; refresh(); return Promise.resolve(); }
    if (!DAYS) { status = "loading"; refresh(); }
    loading = (async () => {
      let box;
      try {
        const r = await fetch("data.json", { cache: "no-store" });
        if (!r.ok) throw new Error(r.status);
        box = await r.json();
        if (box.enc !== "AES-GCM") throw new Error("not encrypted");
      } catch (e) { if (!DAYS) status = "error"; return; }
      try {
        const data = await decrypt(box, pw);
        DAYS = clean(data.daily); UPDATED_AT = data.updated || ""; status = "ready";
      } catch (e) { LS.set("pw", ""); DAYS = null; status = "wrong"; }
    })().finally(() => { loading = null; refresh(); });
    return loading;
  }
  function refresh() {
    if (tab === "reports") render();
    syncReader();
  }

  /* ---------- القايمة ---------- */
  function lockForm() {
    return `<form id="repLock" class="empty rep-lock" autocomplete="on">
      <div class="rep-icon">🔒</div><b>${T("التقارير مقفولة")}</b>
      <span>${T("اكتبي الباسورد مرة واحدة وهيفضل محفوظ على الجهاز ده.")}</span>
      ${status === "wrong" ? `<span class="rep-err">${T("الباسورد غلط، جربي تاني")}</span>` : ""}
      <input id="repPw" type="password" autocomplete="current-password" aria-label="${T("الباسورد")}" placeholder="${T("الباسورد")}">
      <button type="submit" class="act primary">${T("افتحي")}</button></form>`;
  }
  function gate() {
    if (status === "locked" || status === "wrong") return lockForm();
    if (status === "error") return `<div class="empty">${T("مقدرتش أجيب التقارير. اتأكدي من النت وجربي تاني.")}<br><button class="small-btn" data-repretry>${T("جربي تاني")}</button></div>`;
    if (!DAYS) return `<div class="empty">${T("بيحمّل…")}</div>`;
    return "";
  }
  function found() {
    const q = state.q.trim().toLowerCase();
    return !q ? DAYS : DAYS.filter(x => [x.date, x.headline].concat(...SECTIONS.map(([k]) => x[k])).join(" ").toLowerCase().includes(q));
  }
  const row = (hash, small, text) => `<button class="rep-row" data-open="${hash}"><small>${esc(small)}</small><span>${esc(text)}</span></button>`;
  window.renderReports = function () {
    if (status === "idle") { setTimeout(load, 0); return `<div class="empty">${T("بيحمّل…")}</div>`; }
    const g = gate(); if (g) return g;
    const list = found();
    let body = "";
    if (!list.length) body = `<div class="empty">${T(DAYS.length ? "مفيش تقرير مطابق للبحث." : "لسه مفيش تقارير.")}</div>`;
    else body = [...new Set(list.map(x => weekStart(x.date)))].map((s, i) => {
      const days = list.filter(x => weekStart(x.date) === s);
      const open = state.q.trim() ? true : opened.has(s) ? opened.get(s) : i === 0;   // أحدث أسبوع مفتوح
      return `<details class="week" data-week="${s}" ${open ? "open" : ""}>
        <summary><b>${T("أسبوع")} ${range(s)}</b><small>${T("عدد التقارير:")} ${DAYS.filter(x => weekStart(x.date) === s).length}</small></summary>
        ${days.map(x => row("daily/" + x.date, longDay(x.date), x.headline || T("التقرير اليومي"))).join("")}
        <button class="small-btn week-pdf" data-open="weekly/${s}">📄 ${T("التقرير الأسبوعي")} (PDF)</button></details>`;
    }).join("");
    return `${body}
      <div class="status">${UPDATED_AT ? esc(T("آخر تحديث للتقارير: ") + UPDATED_AT) : ""}
        <button class="small-btn" data-replock>🔒 ${T("اقفلي التقارير على الجهاز ده")}</button></div>`;
  };

  /* ---------- الملف الكامل ---------- */
  function linkify(s) {
    return s.split(/(https?:\/\/[^\s<>"]+)/).map((part, i) => i % 2
      ? `<a href="${esc(part)}" target="_blank" rel="noopener"><bdi>🔗 ${esc(host(part) || part)}</bdi></a>`
      : esc(part)).join("");
  }
  function block(key, items) {
    const tag = key === "actions" ? "ol" : "ul";
    return `<${tag}>${items.map(l => `<li>${linkify(l.replace(/^(?:[•\-*]\s*|\d+[.)-]\s+)/, ""))}</li>`).join("")}</${tag}>`;
  }
  const sections = (x, h) => SECTIONS.filter(([k]) => x[k].length)
    .map(([k, l]) => `<section><${h}>${esc(T(l))}</${h}>${block(k, x[k])}</section>`).join("");
  const head = (title, sub) => `<div class="p-head"><img src="icons/icon-192.png" alt=""><div><b>${esc(title)}</b><span>${esc(sub)}</span></div></div>`;

  function dailyDoc(x) {
    return { file: `التقرير اليومي ${x.date}`, html: head(T("التقرير اليومي"), longDay(x.date))
      + (x.headline ? `<h1>${esc(x.headline)}</h1>` : "") + sections(x, "h2") };
  }
  function weeklyDoc(start) {
    const days = DAYS.filter(x => weekStart(x.date) === start).reverse();   // من الأحد للسبت
    if (!days.length) return null;
    const end = addDays(start, 6), today = cairoToday(), have = new Set(days.map(x => x.date));
    const missing = [0, 1, 2, 3, 4, 5, 6].map(n => addDays(start, n)).filter(d => d < today && !have.has(d));
    return { file: `التقرير الأسبوعي من ${start} إلى ${end}`, html: head(T("التقرير الأسبوعي"), range(start))
      + `<h2>${T("محتويات الأسبوع")}</h2><ul>${days.map(x => `<li><b>${esc(longDay(x.date))}</b>${x.headline ? " — " + esc(x.headline) : ""}</li>`).join("")}</ul>`
      + (missing.length ? `<p class="p-note">${T("أيام من غير تقرير:")} ${missing.map(d => esc(longDay(d))).join("، ")}</p>` : "")
      + (end >= today ? `<p class="p-note">${T("الأسبوع لسه ما خلصش.")}</p>` : "")
      + days.map(x => `<article class="p-day"><h1>${T("تقرير")} ${esc(longDay(x.date))}</h1>${x.headline ? `<h3 class="p-title">${esc(x.headline)}</h3>` : ""}${sections(x, "h2")}</article>`).join("") };
  }

  /* #daily/<تاريخ> أو #weekly/<أحد الأسبوع>. لينكات ديسكورد القديمة بتبعت رقم FNV بدل التاريخ */
  function fnv(s) { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return (h >>> 0).toString(36); }
  function route() {
    const [kind, id] = location.hash.slice(1).split("/");
    return { kind, id: id ? decoded(id) : "" };
  }
  function syncReader() {
    const { kind, id } = route();
    let el = $("#reader");
    if ((kind !== "daily" && kind !== "weekly") || !id) {
      if (el) { el.remove(); document.body.classList.remove("reading"); document.title = T("رادار الماركتينج"); }
      return;
    }
    if (!el) { el = document.createElement("div"); el.id = "reader"; document.body.appendChild(el); document.body.classList.add("reading"); }
    let doc = null;
    if (DAYS) {
      if (kind === "daily") { const x = DAYS.find(d => d.date === id || fnv("daily|" + d.date) === id); if (x) doc = dailyDoc(x); }
      else if (/^\d{4}-\d{2}-\d{2}$/.test(id) && !isNaN(utc(id))) doc = weeklyDoc(weekStart(id));
    }
    const html = `<div class="r-bar"><button class="small-btn" data-repback>${T("→ رجوع")}</button>
        ${doc ? `<button class="small-btn primary-btn" data-reppdf>${T("⬇️ حفظ PDF")}</button><span>${T("من شاشة الطباعة اختاري «حفظ كـ PDF».")}</span>` : ""}</div>
      ${doc ? `<div class="paper" dir="rtl">${doc.html}</div>`
            : gate() || `<div class="empty">${T("التقرير ده مش موجود لسه. ممكن ياخد شوية دقايق لحد ما يظهر.")}</div>`}`;
    if (el._html !== html) { el.innerHTML = html; el._html = html; }
    el.dataset.file = doc ? doc.file : "";
  }
  function follow() {
    const { kind } = route();
    if (kind === "daily" || kind === "weekly" || kind === "reports") {
      if (tab !== "reports") { tab = "reports"; render(); } else render();
      if (status === "idle" || status === "ready" || status === "error") load();
    }
    syncReader();
  }

  /* ---------- أحداث ---------- */
  document.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.open) { pushed = true; location.hash = b.dataset.open; }
    else if (b.dataset.tab === "reports") load();
    else if (b.hasAttribute("data-repback")) { if (pushed) { pushed = false; history.back(); } else location.hash = "reports"; }
    else if (b.hasAttribute("data-reppdf")) window.print();
    else if (b.hasAttribute("data-repretry")) { status = "loading"; render(); syncReader(); load(); }
    else if (b.hasAttribute("data-replock")) { LS.set("pw", ""); DAYS = null; status = "locked"; render(); }
    else if (b.id === "langBtn" && status !== "idle") refresh();
  });
  document.addEventListener("toggle", e => {
    if (e.target.dataset && e.target.dataset.week && !state.q.trim()) opened.set(e.target.dataset.week, e.target.open);
  }, true);
  document.addEventListener("submit", e => {
    if (e.target.id !== "repLock") return;
    e.preventDefault();
    const v = e.target.querySelector("input").value; if (!v) return;
    LS.set("pw", v); status = "loading"; refresh(); load();
  });
  /* اسم ملف الـPDF بييجي من عنوان الصفحة */
  window.addEventListener("beforeprint", () => { const f = $("#reader")?.dataset.file; if (f) document.title = f; });
  window.addEventListener("afterprint", () => { document.title = T("رادار الماركتينج"); });
  window.addEventListener("hashchange", follow);
  document.addEventListener("keydown", e => { if (e.key === "Escape" && $("#reader")) location.hash = "reports"; });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && DAYS) load(); });
  $("#radarBtn").addEventListener("click", () => { if (DAYS) load(); });

  follow();
  if (tab === "reports" && status === "idle") load();
})();
