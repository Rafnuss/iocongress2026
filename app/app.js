/* IOC 2026 planner — vanilla JS, no build step.
 * Data: ../data/programme.json (required), ../data/talk_abstracts.json and
 * ../data/my-picks.json (optional). State lives in localStorage.
 */
"use strict";

const APP_VERSION = new URL(document.currentScript?.src || location.href).searchParams.get("v") || "dev";
const TZ = "America/Merida";
const UTC_OFFSET_H = -6; // Mérida has no DST
const STORE_KEY = "ioc26-planner-v1";
const DAY_LABEL = { "2026-11-30": "Mon 30", "2026-12-01": "Tue 1", "2026-12-02": "Wed 2", "2026-12-03": "Thu 3", "2026-12-04": "Fri 4", "2026-12-05": "Sat 5" };
const DAY_LONG = { "2026-11-30": "Monday 30 Nov", "2026-12-01": "Tuesday 1 Dec", "2026-12-02": "Wednesday 2 Dec", "2026-12-03": "Thursday 3 Dec", "2026-12-04": "Friday 4 Dec", "2026-12-05": "Saturday 5 Dec" };
const TYPE_LABEL = { symposium: "Symposium", oral: "Oral session", round_table: "Round table", round_table_symposium: "Round table / symposium", other: "" };

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const toMin = (t) => { const [h, m] = t.split(":").map(Number); return h * 60 + m; };
const fmtMin = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
const roomVar = (r) => (/^(22-23|21A|21B|25A|25B|26A|26B|27A|25)$/.test(r) ? `var(--r-${r})` : "#64748b");
const STAR_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="m12 17.3 6.2 3.7-1.6-7 5.4-4.7-7.1-.6L12 2 9.1 8.7 2 9.3l5.4 4.7-1.6 7z"/></svg>';
const STAR_O_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="m22 9.2-7.2-.6L12 2 9.2 8.6 2 9.2l5.5 4.7L5.8 21 12 17.3l6.2 3.7-1.6-7.1L22 9.2ZM12 15.4l-3.8 2.3 1-4.3-3.3-2.9 4.4-.4L12 6.1l1.7 4 4.4.4-3.3 2.9 1 4.3-3.8-2.3Z"/></svg>';
const SEARCH_SVG = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path fill="currentColor" d="M10 2a8 8 0 1 0 4.9 14.3l5.4 5.4 1.4-1.4-5.4-5.4A8 8 0 0 0 10 2Zm0 2a6 6 0 1 1 0 12 6 6 0 0 1 0-12Z"/></svg>';

// ------------------------------------------------------------------ state
const S = {
  data: null, talks: [], byId: new Map(), events: [], posters: [], sessions: [], days: [],
  abstracts: {}, suggestions: {}, suggestMeta: null,
  tab: "now", day: null, layout: "time", query: "", onlyStarred: false, onlySuggested: false, posterSession: 1,
  stars: new Set(), chosen: {}, simTime: "", theme: "auto", seenWelcome: false,
};

function load() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
    S.stars = new Set(raw.stars || []);
    S.chosen = raw.chosen || {};
    S.layout = raw.layout || "time";
    S.simTime = raw.simTime || "";
    S.theme = raw.theme || "auto";
    S.seenWelcome = !!raw.seenWelcome;
    if (raw.suggestions) { S.suggestions = raw.suggestions; S.suggestMeta = raw.suggestMeta || null; }
  } catch (e) { /* private mode etc. */ }
}
function save() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify({
      stars: [...S.stars], chosen: S.chosen, layout: S.layout, simTime: S.simTime, theme: S.theme, seenWelcome: S.seenWelcome,
      suggestions: S.suggestMeta?.imported ? S.suggestions : undefined, suggestMeta: S.suggestMeta?.imported ? S.suggestMeta : undefined,
    }));
  } catch (e) { /* ignore */ }
}

// ------------------------------------------------------------------ time
function now() {
  if (S.simTime) {
    const [d, t] = S.simTime.split("T");
    return { date: d, min: toMin(t.slice(0, 5)), simulated: true };
  }
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {
    timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(new Date()).map((p) => [p.type, p.value]));
  return { date: `${parts.year}-${parts.month}-${parts.day}`, min: Number(parts.hour) * 60 + Number(parts.minute), simulated: false };
}
const isLive = (it, n = now()) => it.day === n.date && toMin(it.start) <= n.min && n.min < toMin(it.end);
const overlaps = (a, b) => a.day === b.day && toMin(a.start) < toMin(b.end) && toMin(b.start) < toMin(a.end);

// ------------------------------------------------------------------ data
async function init() {
  load();
  applyTheme();
  try {
    const res = await fetch("../data/programme.json", { cache: "no-cache" });
    S.data = await res.json();
  } catch (e) {
    $("#view").innerHTML = `<div class="empty">Could not load the programme.<br><span class="small">${esc(e.message)}</span></div>`;
    return;
  }
  const d = S.data;
  S.talks = d.talks;
  S.events = d.events;
  S.posters = d.posters;
  S.sessions = d.sessions;
  S.talks.forEach((t) => S.byId.set(t.id, t));
  S.posters.forEach((p) => S.byId.set(p.id, p));
  S.days = [...new Set([...d.events.map((e) => e.day), ...d.talks.map((t) => t.day)])].sort();
  const n = now();
  S.day = S.days.includes(n.date) ? n.date : S.days.find((x) => x > n.date) || S.days[1];
  // optional extras (silently skipped when missing)
  fetch("../data/talk_abstracts.json").then((r) => (r.ok ? r.json() : null)).then((j) => { if (j) { S.abstracts = j; } }).catch(() => {});
  if (!S.suggestMeta?.imported) {
    fetch("../data/my-picks.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).then((j) => { if (j) { setSuggestions(j, false); render(); } }).catch(() => {});
  }
  handleHashImport();
  bind();
  setTab(location.hash.startsWith("#tab=") ? location.hash.slice(5) : "now");
  tick();
  setInterval(tick, 30000);
  if ("serviceWorker" in navigator && location.protocol !== "file:") {
    navigator.serviceWorker.register(`sw.js?v=${APP_VERSION}`).catch(() => {});
  }
}

function setSuggestions(j, imported) {
  S.suggestions = {};
  (j.picks || []).forEach((p) => { if (S.byId.has(p.id)) S.suggestions[p.id] = { score: p.score ?? null, reason: p.reason || "" }; });
  S.suggestMeta = { profile: j.profile || null, generated: j.generated || null, count: Object.keys(S.suggestions).length, imported };
  save();
}

// ------------------------------------------------------------------ picks / conflicts
function toggleStar(id) {
  S.seenWelcome = true;
  if (S.stars.has(id)) { S.stars.delete(id); delete S.chosen[id]; }
  else S.stars.add(id);
  save();
  updateBadge();
}
function choose(id) { S.chosen[id] = Date.now(); save(); }

/** Starred talks of a day grouped into overlap clusters; each cluster has a primary. */
function planForDay(day) {
  const items = S.talks.filter((t) => t.day === day && S.stars.has(t.id)).sort((a, b) => toMin(a.start) - toMin(b.start) || toMin(a.end) - toMin(b.end));
  const groups = [];
  for (const t of items) {
    const g = groups[groups.length - 1];
    if (g && g.items.some((x) => overlaps(x, t))) g.items.push(t);
    else groups.push({ items: [t] });
  }
  for (const g of groups) {
    const ranked = [...g.items].sort((a, b) => (S.chosen[b.id] || 0) - (S.chosen[a.id] || 0));
    g.primary = S.chosen[ranked[0].id] ? ranked[0] : g.items[0];
    g.conflict = g.items.length > 1;
  }
  return groups;
}
function isPrimary(t) {
  if (!S.stars.has(t.id)) return false;
  const g = planForDay(t.day).find((x) => x.items.includes(t));
  return g && g.primary === t;
}
function updateBadge() {
  const n = S.talks.filter((t) => S.stars.has(t.id)).length + S.posters.filter((p) => S.stars.has(p.id)).length;
  $("#plan-count").textContent = n || "";
}

// ------------------------------------------------------------------ rendering helpers
const roomChip = (r, big = false) => ROOM_INFO[r]
  ? `<span class="room${big ? " big" : ""}" style="--rc:${roomVar(r)}" data-room="${esc(r)}" role="button" tabindex="0" aria-label="Room ${esc(r)}: show on map">${esc(r)}</span>`
  : `<span class="room${big ? " big" : ""}" style="--rc:${roomVar(r)}">${esc(r || "—")}</span>`;

// ------------------------------------------------------------------ venue map
// From the CIC Yucatán floor plans (yucatancenter.com, 2020) + on-site notes:
// north is to the right on the official plans; session rooms are on the upper
// floor ("Planta Alta"). A halves face the east-side foyer (escalators), B halves
// are the west/back half. Plenary = Salón 22+23 (south wing).
const ROOM_INFO = {
  "22-23": { wing: "South wing", where: "plenary hall, middle of the wing (Salón 22 + 23)", cells: ["22-23"] },
  "21A": { wing: "South wing", where: "south end, foyer side", cells: ["21A"] },
  "21B": { wing: "South wing", where: "south end, back half (behind 21A)", cells: ["21B"] },
  "25": { wing: "North wing", where: "first room north of the lifts", cells: ["25A", "25B"] },
  "25A": { wing: "North wing", where: "first room north of the lifts, foyer side", cells: ["25A"] },
  "25B": { wing: "North wing", where: "first room north of the lifts, back half", cells: ["25B"] },
  "26A": { wing: "North wing", where: "second room north of the lifts, foyer side", cells: ["26A"] },
  "26B": { wing: "North wing", where: "second room north of the lifts, back half", cells: ["26B"] },
  "27A": { wing: "North wing", where: "third room north of the lifts, foyer side", cells: ["27A"] },
};
const roomWhere = (r) => (ROOM_INFO[r] ? `Upper floor · ${ROOM_INFO[r].wing} · ${ROOM_INFO[r].where}` : "");

/** North-up schematic of the upper floor; `hl` = room code to highlight. */
function venueMap(hl) {
  const on = new Set(ROOM_INFO[hl]?.cells || []);
  const XB = 34, XA = 114, W = 80, XF = 194, FW = 50, RH = 36;
  const used = (id) => Object.values(ROOM_INFO).some((r) => r.cells.includes(id));
  const roomOf = (id) => Object.keys(ROOM_INFO).find((k) => ROOM_INFO[k].cells.length === 1 && ROOM_INFO[k].cells[0] === id) || (id.startsWith("25") ? "25" : id);
  const cell = (id, x, y, w, h, label) => {
    const lit = on.has(id);
    const isUsed = used(id);
    const code = roomOf(id);
    const fill = lit ? roomVar(hl) : isUsed ? "var(--surface)" : "var(--surface-2)";
    const tc = lit ? "#fff" : isUsed ? "var(--text)" : "var(--muted)";
    return `<g ${isUsed ? `data-room="${code}" style="cursor:pointer"` : ""}><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="3" fill="${fill}" stroke="${lit ? roomVar(hl) : "var(--line)"}" stroke-width="${lit ? 2.5 : 1}"${lit ? ' class="map-lit"' : ""}/>
      <text x="${x + w / 2}" y="${y + h / 2 + 4}" text-anchor="middle" font-size="${lit ? 13 : 11}" font-weight="${lit || isUsed ? 700 : 400}" fill="${tc}">${label}</text></g>`;
  };
  const row = (n, y, unusedB = false) => cell(`${n}B`, XB, y, W, RH, unusedB ? `${n}B` : `${n}B`) + cell(`${n}A`, XA, y, W, RH, `${n}A`);
  let g = "";
  // terraces
  g += `<rect x="${XB}" y="8" width="${2 * W}" height="24" rx="3" fill="none" stroke="var(--line)" stroke-dasharray="3 3"/><text x="${XB + W}" y="24" text-anchor="middle" font-size="10" fill="var(--muted)">Terraza 2</text>`;
  // north wing (north end at top): 28, 27, 26, 25
  g += cell("28", XB, 40, 2 * W, RH, "28");
  g += row(27, 76) + row(26, 112) + row(25, 148);
  // core
  g += `<rect x="${XB}" y="184" width="${2 * W}" height="72" rx="3" fill="var(--surface-2)" stroke="var(--line)"/><text x="${XB + W}" y="216" text-anchor="middle" font-size="10" fill="var(--muted)">CIC offices</text><text x="${XB + W}" y="230" text-anchor="middle" font-size="10" fill="var(--muted)">business centre</text>`;
  g += `<rect x="${XF - 16}" y="206" width="14" height="28" rx="2" fill="var(--muted)" opacity=".55"/><text x="${XF - 9}" y="246" text-anchor="middle" font-size="8" fill="var(--muted)">lifts</text>`;
  // south wing: 24, 22-23 (one room for the congress), 21
  g += cell("24", XB, 256, 2 * W, RH, "24");
  g += cell("22-23", XB, 292, 2 * W, 2 * RH, "22-23 · Plenary");
  g += row(21, 364);
  g += `<rect x="${XB}" y="408" width="${2 * W}" height="24" rx="3" fill="none" stroke="var(--line)" stroke-dasharray="3 3"/><text x="${XB + W}" y="424" text-anchor="middle" font-size="10" fill="var(--muted)">Terraza 1</text>`;
  // foyer (east) with registration (north of the lifts) and escalators
  g += `<rect x="${XF + 4}" y="40" width="${FW}" height="360" rx="4" fill="var(--accent-soft)" opacity=".6"/>`;
  g += `<rect x="${XF + 8}" y="96" width="${FW - 8}" height="96" rx="4" fill="var(--accent)" opacity=".9"/><text transform="translate(${XF + 4 + FW / 2 + 4} 144) rotate(-90)" text-anchor="middle" font-size="11" font-weight="700" fill="var(--accent-ink)">Registration</text>`;
  g += `<text transform="translate(${XF + 4 + FW / 2 + 4} 330) rotate(-90)" text-anchor="middle" font-size="11" fill="var(--muted)">Foyer</text>`;
  g += `<g opacity=".8">${[0, 1, 2, 3].map((i) => `<rect x="${XF + FW + 8}" y="${200 + i * 11}" width="16" height="8" rx="1.5" fill="none" stroke="var(--muted)"/>`).join("")}<text x="${XF + FW + 16}" y="252" text-anchor="middle" font-size="8" fill="var(--muted)">escal.</text></g>`;
  // wing labels + compass
  g += `<text transform="translate(16 112) rotate(-90)" text-anchor="middle" font-size="10" font-weight="600" fill="var(--muted)">NORTH WING</text>`;
  g += `<text transform="translate(16 328) rotate(-90)" text-anchor="middle" font-size="10" font-weight="600" fill="var(--muted)">SOUTH WING</text>`;
  g += `<g transform="translate(283 22)"><path d="M0 -12 L6 6 L0 2 L-6 6 Z" fill="var(--text)"/><text y="20" text-anchor="middle" font-size="10" font-weight="700" fill="var(--text)">N</text></g>`;
  g += `<text x="${XB + W / 2}" y="448" text-anchor="middle" font-size="9" fill="var(--muted)">B · back (west)</text><text x="${XA + W / 2}" y="448" text-anchor="middle" font-size="9" fill="var(--muted)">A · foyer side</text>`;
  return `<svg class="venue-map" viewBox="0 0 300 456" role="img" aria-label="Upper floor map${hl ? `, room ${esc(hl)} highlighted` : ""}">${g}</svg>`;
}

function openMap(room) {
  const rooms = Object.keys(ROOM_INFO).filter((r) => r !== "25");
  const info = ROOM_INFO[room];
  openSheet(`${room ? `<div class="small muted">Room</div><h2 style="display:flex;align-items:center;gap:8px">${roomChip(room, true)}</h2><div style="font-weight:600">${esc(roomWhere(room))}</div>` : `<h2>Venue map</h2><div class="muted">Upper floor · all session rooms</div>`}
    ${venueMap(room)}
    <div class="row" style="flex-wrap:wrap;gap:6px;margin:4px 0 10px">${rooms.map((r) => roomChip(r)).join("")}</div>
    <ul class="map-notes">
      <li>All talks are on the <b>upper floor</b>: take the escalators or lifts from the entrance.</li>
      <li><b>A</b> rooms open onto the foyer; <b>B</b> is the back half of the same room.</li>
      <li>Registration is in the foyer, north of the lifts. The plenary hall is <b>22-23</b>, south wing.</li>
      <li>Poster area: not confirmed yet, follow the signs.</li>
    </ul>
    <p class="small muted">Schematic, not to scale. Based on the <a href="https://www.yucatancenter.com/plantaalta" target="_blank" rel="noopener">official CIC floor plans</a>.</p>`);
}
function hl(text) {
  const q = S.query.trim();
  if (!q) return esc(text);
  const re = new RegExp(`(${q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "ig");
  return esc(text).replace(re, "<mark>$1</mark>");
}
function starBtn(id, label) {
  const on = S.stars.has(id);
  return `<button class="star-btn" data-star="${esc(id)}" aria-pressed="${on}" aria-label="${on ? "Remove" : "Add"} ${esc(label)} ${on ? "from" : "to"} my plan">${on ? STAR_SVG : STAR_O_SVG}</button>`;
}
function talkRow(t, opts = {}) {
  const st = S.stars.has(t.id);
  const sg = S.suggestions[t.id];
  const live = isLive(t);
  const cls = ["talk", st && "starred", sg && "suggested", st && isPrimary(t) && planForDay(t.day).some((g) => g.conflict && g.items.includes(t)) && "primary"].filter(Boolean).join(" ");
  const meta = [
    opts.showTime ? `<span class="pill">${DAY_LABEL[t.day]} · ${t.start}–${t.end}</span>` : "",
    live ? '<span class="pill" style="color:var(--now)">● now</span>' : "",
    sg ? `<span class="pill suggest" title="${esc(sg.reason)}">✦ suggested</span>` : "",
  ].join("");
  return `<div class="${cls}" data-id="${esc(t.id)}">
    ${roomChip(t.room)}
    <div class="main" data-open="${esc(t.id)}">
      <div class="ttl">${hl(t.title || "(untitled)")}</div>
      <div class="who">${hl(t.presenter || "")}</div>
      ${opts.hideSession ? "" : `<div class="ses">${esc(t.session_code)} · ${hl(t.session_title || TYPE_LABEL[t.session_type] || "")}</div>`}
      ${meta ? `<div class="meta">${meta}</div>` : ""}
    </div>
    ${starBtn(t.id, t.title)}
  </div>`;
}
function eventCard(e) {
  const live = isLive(e);
  return `<div class="card event ${esc(e.kind)}">
    <div class="time">${e.start}</div>
    <div class="spacer">
      <div class="title">${esc(e.title)}${live ? ' <span class="pill" style="color:var(--now)">● now</span>' : ""}</div>
      ${e.speaker ? `<div class="who" style="color:var(--accent);font-weight:600;font-size:14px">${esc(e.speaker)}</div>` : ""}
      <div class="small muted">${e.kind === "plenary" ? "Plenary · " : ""}${e.start}–${e.end}${e.room ? ` · ${/^\d/.test(e.room) ? "Room " : ""}${esc(e.room)}` : ""}</div>
    </div>
  </div>`;
}
function matches(t, q) {
  const s = `${t.title} ${t.presenter} ${t.coauthors || ""} ${t.session_title || ""} ${t.session_code || ""} ${t.room || ""} ${t.id}`.toLowerCase();
  return q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => s.includes(w));
}
function filtered(list) {
  return list.filter((t) => (!S.onlyStarred || S.stars.has(t.id)) && (!S.onlySuggested || S.suggestions[t.id]) && (!S.query.trim() || matches(t, S.query)));
}

// ------------------------------------------------------------------ views
function render() {
  updateBadge();
  const v = $("#view");
  $("#daybar").hidden = S.tab !== "programme" || !!S.query.trim();
  if (S.tab === "now") v.innerHTML = viewNow();
  else if (S.tab === "programme") v.innerHTML = viewProgramme();
  else if (S.tab === "plan") v.innerHTML = viewPlan();
  else if (S.tab === "posters") v.innerHTML = viewPosters();
  renderDaybar();
}

function renderDaybar() {
  const n = now();
  $("#daybar").innerHTML = S.days.map((d) => {
    const [wd, num] = DAY_LABEL[d].split(" ");
    return `<button class="day-chip" data-day="${d}" aria-pressed="${d === S.day}" aria-label="${DAY_LONG[d]}"><span class="wd">${wd}${d === n.date ? '<span class="dot" aria-label="today"></span>' : ""}</span><b>${num}</b></button>`;
  }).join("");
}

// ---------- NOW
function viewNow() {
  const n = now();
  const day = n.date;
  const first = S.days[0], last = S.days[S.days.length - 1];
  if (day < first || day > last) {
    const upcoming = day < first;
    return `<div class="card now-hero">
      <div class="label">${upcoming ? "Before the congress" : "Congress is over"}</div>
      <div class="big">${upcoming ? "IOC 2026 starts Monday 30 Nov" : "Thanks for coming to Mérida!"}</div>
      <div class="muted">${upcoming ? "Star talks in <b>Programme</b>; this screen turns into a live guide during the congress." : "Your plan is still in <b>My plan</b>."}</div>
      <div class="row" style="margin-top:10px"><button class="btn" data-tab-go="programme">Browse programme</button><button class="btn" data-action="settings">Preview a time</button></div>
    </div>`;
  }
  const talksToday = S.talks.filter((t) => t.day === day);
  const eventsToday = S.events.filter((e) => e.day === day);
  const liveTalks = talksToday.filter((t) => isLive(t, n));
  const liveEvents = eventsToday.filter((e) => isLive(e, n) && e.kind !== "poster_session");
  const livePosters = eventsToday.filter((e) => isLive(e, n) && e.kind === "poster_session");
  const nextStart = [...new Set(talksToday.map((t) => toMin(t.start)).filter((m) => m > n.min))].sort((a, b) => a - b)[0];
  const nextTalks = nextStart != null ? talksToday.filter((t) => toMin(t.start) === nextStart) : [];
  const nextEvent = eventsToday.filter((e) => toMin(e.start) > n.min && e.kind !== "break").sort((a, b) => toMin(a.start) - toMin(b.start))[0];
  const groups = planForDay(day);
  const primaries = groups.map((g) => g.primary);
  const livePick = primaries.find((t) => isLive(t, n));
  const nextPick = primaries.find((t) => toMin(t.start) > n.min);
  let h = welcomeCard();
  const eventFirst = nextEvent && (nextStart == null || toMin(nextEvent.start) < nextStart);
  const heroIsNext = !livePick && !liveEvents.length && !livePosters.length && !liveTalks.length && eventFirst;

  h += `<div class="card now-hero">
    <div class="label">${DAY_LONG[day]} · ${fmtMin(n.min)}${n.simulated ? " (simulated)" : ""}</div>`;
  if (livePick) {
    const pct = Math.round(((n.min - toMin(livePick.start)) / (toMin(livePick.end) - toMin(livePick.start))) * 100);
    h += `<div class="big">You should be in ${roomChip(livePick.room, true)}</div>
      <div class="small" style="margin:-2px 0 4px">${esc(roomWhere(livePick.room))}</div>
      <div class="muted small">until ${livePick.end}</div><div class="progress"><i style="width:${pct}%"></i></div>`;
  } else if (liveEvents.length) {
    const e = liveEvents[0];
    h += `<div class="big">${esc(e.kind === "plenary" ? "Plenary" : e.title)}${e.room ? ` · Room ${esc(e.room)}` : ""}</div><div class="muted small">${e.start}–${e.end}${e.kind === "plenary" ? ` · ${esc(e.speaker)}: ${esc(e.title)}` : ""}</div>`;
  } else if (livePosters.length) {
    h += `<div class="big">${esc(livePosters[0].title)}</div><div class="muted small">until ${livePosters[0].end} · <a href="#" data-tab-go="posters">see posters</a></div>`;
  } else if (liveTalks.length) {
    h += `<div class="big">${liveTalks.length} talks running</div><div class="muted small">Nothing starred right now — options below.</div>`;
  } else if (nextEvent && (nextStart == null || toMin(nextEvent.start) < nextStart)) {
    const e = nextEvent;
    h += `<div class="big">Next: ${esc(e.kind === "plenary" ? "Plenary" : e.title)} at ${e.start}</div>
      <div class="muted small">${e.kind === "plenary" ? `${esc(e.speaker)} — ${esc(e.title)}` : ""}${e.room ? ` · Room ${esc(e.room)}` : ""}</div>`;
  } else {
    h += `<div class="big">${nextStart != null ? `Next talks at ${fmtMin(nextStart)}` : "No more talks today"}</div>`;
  }
  h += `</div>`;

  // your current pick + next pick with room move
  if (livePick) h += `<h3>Now</h3>${pickCard(livePick, n)}`;
  if (nextPick) {
    const mins = toMin(nextPick.start) - n.min;
    h += `<h3>Next for you · in ${mins >= 60 ? `${Math.floor(mins / 60)} h ${mins % 60} min` : `${mins} min`}</h3>`;
    const from = livePick?.room;
    if (from && from !== nextPick.room) h += `<div class="move">↪ Move ${roomChip(from)} → ${roomChip(nextPick.room)} at ${livePick.end}</div>`;
    h += pickCard(nextPick, n);
    const g = groups.find((x) => x.primary === nextPick);
    if (g?.conflict) h += `<div class="small muted" style="margin:-2px 0 8px 4px">Backup: ${g.items.filter((x) => x !== nextPick).map((x) => `${roomChip(x.room)} ${esc(x.presenter)}`).join(", ")}</div>`;
  } else if (!livePick && !S.stars.size && S.seenWelcome) {
    h += `<div class="tip">☆ Star talks in <a href="#" data-tab-go="programme">Programme</a> and this screen will tell you which room to go to.</div>`;
  }

  // alternatives
  if (eventFirst && !heroIsNext) h += `<h3>Coming up</h3>${eventCard(nextEvent)}`;
  if (liveTalks.length) {
    h += `<h3>${livePick ? "Also on now" : "On now"}</h3><div class="card talks alt-list">${sortRooms(liveTalks).map((t) => talkRow(t)).join("")}</div>`;
  }
  if (nextTalks.length) {
    h += `<h3>Starting at ${fmtMin(nextStart)}</h3><div class="card talks alt-list">${sortRooms(nextTalks).map((t) => talkRow(t)).join("")}</div>`;
  }
  if (!eventFirst && nextEvent && (!nextTalks.length || toMin(nextEvent.start) < nextStart + 60)) h += `<h3>Coming up</h3>${eventCard(nextEvent)}`;
  const later = primaries.filter((t) => toMin(t.start) > n.min && t !== nextPick);
  if (later.length) h += `<h3>Later today in your plan</h3><div class="card talks">${later.map((t) => talkRow(t, { showTime: true })).join("")}</div>`;
  return h;
}
function welcomeCard() {
  if (S.seenWelcome) return "";
  return `<div class="card welcome">
    <div class="welcome-title">Welcome to the IOC 2026 planner</div>
    <ol>
      <li><b>Tap ☆</b> on the talks you'd like to see.</li>
      <li>During the congress, this screen tells you <b>which room to go to</b> and what else is on.</li>
      <li>Add it to your home screen: it works <b>offline</b>.</li>
    </ol>
    <div class="row"><button class="btn primary" data-action="welcome-browse">Browse the programme</button><button class="btn" data-action="welcome-dismiss">Got it</button></div>
  </div>`;
}
function pickCard(t, n) {
  return `<div class="card pick-card" style="--rc:${roomVar(t.room)}" data-open="${esc(t.id)}">
    <div class="when">${roomChip(t.room, true)}<span>${t.start}–${t.end}</span>${isLive(t, n) ? '<span style="color:var(--now);font-weight:700">● live</span>' : ""}</div>
    <div class="ttl">${esc(t.title)}</div>
    <div class="who">${esc(t.presenter)}</div>
    <div class="small muted">${esc(t.session_code)} · ${esc(t.session_title)}</div>
  </div>`;
}
function sortRooms(list) {
  const order = S.data.meta.rooms;
  return [...list].sort((a, b) => toMin(a.start) - toMin(b.start) || order.indexOf(a.room) - order.indexOf(b.room));
}

// ---------- PROGRAMME
function toolbar() {
  return `<div class="toolbar">
    <label class="search">${SEARCH_SVG}<input id="q" type="search" placeholder="Search talks or speakers" value="${esc(S.query)}" autocomplete="off" aria-label="Search talks or speakers"></label>
    ${Object.keys(S.suggestions).length ? `<button class="filter-chip" data-filter="suggested" aria-pressed="${S.onlySuggested}">✦ Suggested</button>` : ""}
  </div>`;
}
function viewProgramme() {
  let h = toolbar();
  if (S.query.trim()) {
    const res = filtered(S.talks);
    const pres = S.posters.filter((p) => matches({ ...p, session_title: "poster" }, S.query));
    h += `<div class="small muted" style="margin:4px 0 8px">${res.length} talks${pres.length ? ` · <a href="#" data-tab-go="posters">${pres.length} posters</a>` : ""}</div>`;
    for (const d of S.days) {
      const list = res.filter((t) => t.day === d);
      if (list.length) h += `<h3>${DAY_LONG[d]}</h3><div class="card talks">${sortRooms(list).map((t) => talkRow(t, { showTime: true })).join("")}</div>`;
    }
    return h + (res.length ? "" : `<div class="empty">No match.</div>`);
  }
  if (S.layout === "grid") return h + viewGrid(S.day);
  if (S.layout === "sessions") return h + viewSessions(S.day);
  return h + viewByTime(S.day);
}

function dayTimeline(day) {
  // chronological mix of events and talk "slots" (same start time)
  const talks = filtered(S.talks.filter((t) => t.day === day));
  const slots = new Map();
  talks.forEach((t) => { if (!slots.has(t.start)) slots.set(t.start, []); slots.get(t.start).push(t); });
  const items = [
    ...S.events.filter((e) => e.day === day && !(S.onlyStarred || S.onlySuggested) || (e.day === day && e.kind === "plenary")).map((e) => ({ kind: "event", start: e.start, e })),
    ...[...slots.entries()].map(([start, list]) => ({ kind: "slot", start, list: sortRooms(list) })),
  ];
  return items.sort((a, b) => toMin(a.start) - toMin(b.start) || (a.kind === "event" ? -1 : 1));
}
function viewByTime(day) {
  const items = dayTimeline(day);
  if (!items.length) return `<div class="empty">Nothing ${S.onlyStarred ? "starred " : ""}on ${DAY_LONG[day]}.</div>`;
  const n = now();
  let h = "", lastBlock = null;
  for (const it of items) {
    if (it.kind === "event") { h += eventCard(it.e); lastBlock = null; continue; }
    const types = [...new Set(it.list.map((t) => t.session_type))];
    const PLURAL = { symposium: "Symposia", oral: "Oral sessions", round_table: "Round tables", round_table_symposium: "Round table symposia" };
    const block = types.map((x) => PLURAL[x] || "Talks").join(" & ");
    if (block !== lastBlock && !S.onlyStarred) {
      // sessions running in this block
      const ses = S.sessions.filter((s) => s.day === day && toMin(s.start) <= toMin(it.start) && toMin(it.start) < toMin(s.end));
      h += `<div class="block-head"><span class="t">${it.start}</span><span class="k">${esc(block)}</span></div>`;
      if (ses.length > 1) h += `<details class="card ses-overview"><summary>${ses.length} sessions in parallel · which room is which</summary>${sortRooms(ses).map((s) => `<div class="row small" style="padding:3px 0">${roomChip(s.room)}<span>${esc(s.title)}</span></div>`).join("")}</details>`;
      lastBlock = block;
    }
    const end = it.list.reduce((m, t) => Math.max(m, toMin(t.end)), 0);
    const live = n.date === day && toMin(it.start) <= n.min && n.min < end;
    const nStar = it.list.filter((t) => S.stars.has(t.id)).length;
    h += `<div class="slot"${live ? ' id="live-slot"' : ""}><div class="slot-time"><b>${it.start}</b>–${fmtMin(end)}${live ? '<span class="now-tag">● now</span>' : ""}<span class="spacer"></span>${nStar > 1 ? `<a href="#" class="pill warn" data-tab-go="plan">${nStar} starred · choose in My plan</a>` : ""}</div>
      <div class="card talks">${it.list.map((t) => talkRow(t, { hideSession: false })).join("")}</div></div>`;
  }
  return h;
}

function viewGrid(day) {
  const talks = filtered(S.talks.filter((t) => t.day === day));
  const rooms = S.data.meta.rooms.filter((r) => S.talks.some((t) => t.day === day && t.room === r));
  if (!rooms.length) return viewByTime(day);
  const rows = dayTimeline(day);
  const talkTimes = [...new Set(talks.map((t) => t.start))].sort((a, b) => toMin(a) - toMin(b));
  let h = `<div class="grid-wrap"><div class="grid" style="--cols:${rooms.length}">`;
  h += `<div class="gh"></div>` + rooms.map((r) => `<div class="gh">${roomChip(r)}</div>`).join("");
  let r = 2;
  const rowOf = {};
  for (const it of rows) {
    if (it.kind === "event") {
      h += `<div class="gt" style="grid-row:${r}">${it.start}</div><div class="gfull ${esc(it.e.kind)}" style="grid-row:${r}"><b>${esc(it.e.kind === "plenary" ? it.e.speaker : it.e.title)}</b>${it.e.kind === "plenary" ? ` — ${esc(it.e.title)}` : ""}</div>`;
      r++;
    } else {
      rowOf[it.start] = r;
      h += `<div class="gt" style="grid-row:${r}">${it.start}</div>`;
      r++;
    }
  }
  for (const t of talks) {
    const r0 = rowOf[t.start];
    const span = Math.max(1, talkTimes.filter((x) => toMin(x) >= toMin(t.start) && toMin(x) < toMin(t.end)).length);
    const c = rooms.indexOf(t.room) + 2;
    const cls = ["gc", S.stars.has(t.id) && "starred", S.suggestions[t.id] && "suggested"].filter(Boolean).join(" ");
    h += `<div class="${cls}" style="grid-row:${r0} / span ${span};grid-column:${c};--rc:${roomVar(t.room)}" data-open="${esc(t.id)}">
      <div class="ttl">${S.stars.has(t.id) ? "★ " : ""}${esc(t.title)}</div><div class="who">${esc(t.presenter)}</div></div>`;
  }
  return h + `</div></div><p class="small muted">Scroll sideways for all rooms · tap a talk for details.</p>`;
}

function viewSessions(day) {
  const ses = S.sessions.filter((s) => s.day === day);
  const evs = S.events.filter((e) => e.day === day);
  const items = [...evs.map((e) => ({ k: "e", start: e.start, e })), ...ses.map((s) => ({ k: "s", start: s.start, s }))]
    .sort((a, b) => toMin(a.start) - toMin(b.start) || (a.k === "e" ? -1 : 1));
  let h = "";
  for (const it of items) {
    if (it.k === "e") { h += eventCard(it.e); continue; }
    const s = it.s;
    const talks = filtered(s.talk_ids.map((id) => S.byId.get(id)).filter(Boolean));
    if (!talks.length) continue;
    const nStar = s.talk_ids.filter((id) => S.stars.has(id)).length;
    h += `<details class="card session"${S.onlyStarred ? " open" : ""}>
      <summary>${roomChip(s.room)}<div><div class="stitle">${esc(s.title || TYPE_LABEL[s.type])}</div>
        <div class="scount">${esc(s.code)} · ${TYPE_LABEL[s.type] || ""} · ${s.start}–${s.end} · ${s.talk_ids.length} talks</div></div>
        ${nStar ? `<span class="pill star">★ ${nStar}</span>` : '<span class="pill">›</span>'}</summary>
      <div class="talks">${talks.map((t) => talkRow({ ...t }, { hideSession: true, showTime: true })).join("")}</div>
      <div style="padding:8px 12px;border-top:1px solid var(--line)"><button class="btn" data-star-session="${esc(s.id)}">${nStar === s.talk_ids.length ? "Unstar whole session" : "★ Star whole session"}</button></div>
    </details>`;
  }
  return h || `<div class="empty">Nothing on ${DAY_LONG[day]}.</div>`;
}

// ---------- PLAN
function viewPlan() {
  const nTalks = S.talks.filter((t) => S.stars.has(t.id)).length;
  const nPosters = S.posters.filter((p) => S.stars.has(p.id)).length;
  let h = "";
  const sugIds = Object.keys(S.suggestions);
  if (sugIds.length) {
    const unstarred = sugIds.filter((id) => !S.stars.has(id));
    h += `<div class="card" style="padding:12px 14px;margin-bottom:12px;border-left:4px solid var(--suggest)">
      <div class="row"><b>✦ ${sugIds.length} suggestions</b><span class="spacer"></span>${unstarred.length ? `<button class="btn" data-action="star-suggested">Star all ${unstarred.length}</button>` : '<span class="pill">all starred</span>'}</div>
      ${S.suggestMeta?.profile?.summary ? `<div class="small muted" style="margin-top:4px">Profile: ${esc(S.suggestMeta.profile.summary)}</div>` : ""}
      <div class="small" style="margin-top:6px"><a href="#" data-action="show-suggested">See them in the programme</a></div>
    </div>`;
  }
  if (!nTalks && !nPosters) return h + `<div class="empty-plan">
      <div class="big-star">☆</div>
      <b>Your plan is empty</b>
      <p class="muted">Tap ☆ next to any talk or poster. Your picks show up here, day by day, with clashes and room changes flagged.</p>
      <button class="btn primary" data-tab-go="programme">Browse the programme</button>
      <p class="small muted" style="margin-top:16px">Got a plan link from someone? <a href="#" data-action="import">Import it</a></p>
    </div>`;
  h += `<div class="small muted">${nTalks} talk${nTalks === 1 ? "" : "s"}${nPosters ? ` · ${nPosters} poster${nPosters === 1 ? "" : "s"}` : ""} in your plan</div>`;
  for (const day of S.days) {
    const groups = planForDay(day);
    const evs = S.events.filter((e) => e.day === day && e.kind === "plenary");
    const posters = S.posters.filter((p) => p.day === day && S.stars.has(p.id));
    if (!groups.length && !posters.length) continue;
    h += `<h2>${DAY_LONG[day]}</h2><div class="card">`;
    const rows = [...evs.map((e) => ({ k: "e", start: e.start, e })), ...groups.map((g) => ({ k: "g", start: g.items[0].start, g }))].sort((a, b) => toMin(a.start) - toMin(b.start));
    let prev = null;
    for (const r of rows) {
      if (r.k === "e") {
        h += `<div class="plan-item"><div class="tm">${r.e.start}<small>${r.e.end}</small></div><div><div class="small muted">Plenary · Room ${esc(r.e.room)}</div><b>${esc(r.e.title)}</b><div class="small" style="color:var(--accent);font-weight:600">${esc(r.e.speaker)}</div></div></div>`;
        continue;
      }
      const g = r.g, p = g.primary;
      if (prev) {
        const gap = toMin(p.start) - toMin(prev.end);
        if (prev.room !== p.room && gap < 45) h += `<div class="gap-note${gap <= 0 ? " warn" : ""}">↪ ${roomChip(prev.room)} → ${roomChip(p.room)} ${gap <= 0 ? "· no gap, leave on time" : `· ${gap} min`}</div>`;
        else if (gap >= 15) h += `<div class="gap-note">${gap} min free · <a href="#" data-gap="${day}|${prev.end}|${p.start}">see options</a></div>`;
      }
      if (g.conflict) {
        h += `<div class="conflict" style="border-radius:10px;margin:6px">
          <div class="conflict-head">⚠ ${g.items.length} starred at the same time — pick one</div>
          ${g.items.map((t) => `<label class="plan-item choice"><div class="tm">${t.start}<small>${t.end}</small></div>
            <div class="row" style="align-items:flex-start"><input type="radio" name="g-${esc(g.items[0].id)}" data-choose="${esc(t.id)}" ${t === p ? "checked" : ""}>
            <div data-open="${esc(t.id)}">${roomChip(t.room)} <b>${esc(t.title)}</b><div class="small" style="color:var(--accent);font-weight:600">${esc(t.presenter)}</div></div></div></label>`).join("")}
        </div>`;
      } else {
        h += `<div class="plan-item"><div class="tm">${p.start}<small>${p.end}</small></div><div data-open="${esc(p.id)}" style="cursor:pointer">${roomChip(p.room)} <b>${esc(p.title)}</b>
          <div class="small" style="color:var(--accent);font-weight:600">${esc(p.presenter)}</div><div class="small muted">${esc(p.session_code)} · ${esc(p.session_title)}</div></div></div>`;
      }
      prev = p;
    }
    if (posters.length) {
      h += `<div class="plan-item"><div class="tm">${posters[0].start}<small>posters</small></div><div>${posters.map((x) => `<div data-open="${esc(x.id)}" style="cursor:pointer;padding:2px 0"><span class="pill">${esc(x.id)}</span> ${esc(x.title)} <span class="small" style="color:var(--accent);font-weight:600">${esc(x.presenter)}</span></div>`).join("")}</div></div>`;
    }
    h += `</div>`;
  }
  h += `<div class="plan-actions" style="margin-top:20px">
    <button class="btn" data-action="share">Share my plan</button>
    <button class="btn" data-action="ics">Add to calendar</button>
    <button class="btn" data-action="import">Import</button>
    <button class="btn" data-action="clear" style="color:var(--warn)">Clear all</button>
  </div>`;
  return h;
}

// ---------- POSTERS
function viewPosters() {
  const sessions = [...new Set(S.posters.map((p) => p.session))].sort();
  const ev = S.events.find((e) => e.kind === "poster_session" && e.title.endsWith(String(S.posterSession)));
  let h = `<div class="toolbar">
    <label class="search">${SEARCH_SVG}<input id="q" type="search" placeholder="Search posters" aria-label="Search posters" value="${esc(S.query)}" autocomplete="off"></label>
    </div>
    <div class="toolbar"><div class="seg">${sessions.map((s) => { const e = S.events.find((x) => x.kind === "poster_session" && x.title.endsWith(String(s))); return `<button data-psession="${s}" aria-pressed="${s === S.posterSession}">${e ? DAY_LABEL[e.day].split(" ")[0] : "Session " + s} · P${s}</button>`; }).join("")}</div></div>`;
  if (ev) h += `<div class="small muted" style="margin:4px 0 8px">${DAY_LONG[ev.day]} · ${ev.start}–${ev.end}</div>`;
  const list = S.posters.filter((p) => (S.query.trim() ? true : p.session === S.posterSession) && (!S.onlyStarred || S.stars.has(p.id)) && (!S.query.trim() || matches({ ...p, session_title: "" }, S.query)));
  if (!list.length) return h + `<div class="empty">No posters match.</div>`;
  h += `<div class="card">${list.map((p) => `<div class="poster${S.stars.has(p.id) ? " starred" : ""}"><div class="pid">${esc(p.id)}</div>
    <div data-open="${esc(p.id)}" style="cursor:pointer"><div>${hl(p.title)}</div><div class="small" style="color:var(--accent);font-weight:600">${hl(p.presenter)}</div></div>${starBtn(p.id, p.title)}</div>`).join("")}</div>`;
  return h;
}

// ------------------------------------------------------------------ detail sheet
function openSheet(html) {
  const sh = $("#sheet");
  sh.innerHTML = `<div class="grab"></div><button class="icon-btn close" data-action="close" aria-label="Close">✕</button>${html}`;
  sh.hidden = false; $("#sheet-backdrop").hidden = false;
  sh.scrollTop = 0;
  document.body.style.overflow = "hidden";
}
function closeSheet() { $("#sheet").hidden = true; $("#sheet-backdrop").hidden = true; document.body.style.overflow = ""; }

function openTalk(id) {
  const t = S.byId.get(id);
  if (!t) return;
  const isPoster = /^P\d/.test(id);
  const ab = S.abstracts[id];
  const sg = S.suggestions[id];
  let h = `<div class="small muted">${isPoster ? `Poster ${esc(id)} · Poster session ${t.session}` : `${esc(t.session_code)} · ${esc(TYPE_LABEL[t.session_type] || "")}`}</div>
    <h2>${esc(t.title)}</h2>
    <div style="color:var(--accent);font-weight:700">${esc(t.presenter)}</div>
    ${ab?.affiliation ? `<div class="small muted">${esc(ab.affiliation)}</div>` : ""}
    ${t.coauthors ? `<div class="small muted" style="margin-top:2px">with ${esc(t.coauthors)}</div>` : ""}
    <dl class="kv"><dt>When</dt><dd>${DAY_LONG[t.day]} · ${t.start}–${t.end}</dd>
    ${isPoster ? "" : `<dt>Where</dt><dd>${roomChip(t.room)} Room ${esc(t.room)}${ROOM_INFO[t.room] ? `<div class="small muted">${esc(roomWhere(t.room))} · <a href="#" data-room="${esc(t.room)}">map</a></div>` : ""}</dd><dt>Session</dt><dd>${esc(t.session_title)}</dd>`}</dl>
    <div class="row" style="margin:8px 0 12px">
      <button class="btn ${S.stars.has(id) ? "" : "primary"}" data-star="${esc(id)}">${S.stars.has(id) ? "★ In my plan — remove" : "☆ Add to my plan"}</button>
    </div>`;
  if (sg) h += `<div class="card" style="padding:10px 12px;border-left:4px solid var(--suggest);margin-bottom:12px"><b style="color:var(--suggest)">✦ Suggested for you</b>${sg.score != null ? ` <span class="small muted">score ${esc(sg.score)}</span>` : ""}<div class="small">${esc(sg.reason)}</div></div>`;
  if (ab?.abstract) h += `<h3>Abstract</h3><div class="abstract">${esc(ab.abstract)}</div>`;
  if (!isPoster) {
    const same = sortRooms(S.talks.filter((x) => x.id !== id && overlaps(x, t)));
    if (same.length) h += `<h3>At the same time</h3><div class="card talks">${same.map((x) => talkRow(x)).join("")}</div>`;
    const ses = S.sessions.find((s) => s.id === t.session_id);
    if (ses) {
      const rest = ses.talk_ids.filter((x) => x !== id).map((x) => S.byId.get(x)).filter(Boolean);
      if (rest.length) h += `<h3>Rest of this session</h3><div class="card talks">${rest.map((x) => talkRow(x, { hideSession: true, showTime: true })).join("")}</div>`;
    }
  }
  openSheet(h);
}

function openGap(day, a, b) {
  const list = sortRooms(S.talks.filter((t) => t.day === day && toMin(t.start) >= toMin(a) && toMin(t.end) <= toMin(b)));
  openSheet(`<h2>Free ${a}–${b}</h2><div class="small muted">Talks that fit in this gap</div>
    ${list.length ? `<div class="card talks" style="margin-top:8px">${list.map((t) => talkRow(t, { showTime: true })).join("")}</div>` : '<div class="empty">Nothing fits — coffee time ☕</div>'}`);
}

function openSettings() {
  const n = now();
  openSheet(`<h2>Settings</h2>
    <div class="setting"><div><b>Install as app</b><div class="small muted">iPhone: Share → Add to Home Screen. Android: ⋮ → Install app. Works offline afterwards.</div></div>${S.installEvt ? '<button class="btn primary" data-action="install">Install</button>' : ""}</div>
    <div class="setting"><div><b>Theme</b></div><div class="seg">${[["auto", "Auto"], ["light", "Light"], ["dark", "Dark"]].map(([k, l]) => `<button data-theme-set="${k}" aria-pressed="${S.theme === k}">${l}</button>`).join("")}</div></div>
    <details class="advanced"><summary>More options</summary>
      <div class="setting"><div><b>Programme layout</b><div class="small muted">Grid and sessions views are experimental</div></div>
        <div class="seg">${[["time", "List"], ["grid", "Grid"], ["sessions", "Sessions"]].map(([k, l]) => `<button data-layout="${k}" aria-pressed="${S.layout === k}">${l}</button>`).join("")}</div></div>
      <div class="setting"><div><b>Preview a time</b><div class="small muted">See the Now screen as it will look at another moment (Mérida time)</div></div>
        <input type="datetime-local" id="sim" value="${esc(S.simTime)}" min="2026-11-30T08:00" max="2026-12-05T22:00"></div>
      ${S.simTime ? `<div class="setting"><div class="small muted">Previewing ${DAY_LONG[n.date] || n.date} ${fmtMin(n.min)}</div><button class="btn" data-action="realtime">Back to real time</button></div>` : ""}
    </details>
    <div class="setting"><div class="small muted">Unofficial app, built from ${esc(S.data.meta.source)} (${S.talks.length} talks, ${S.posters.length} posters). Check the official programme for last-minute changes. <a href="https://github.com/Rafnuss/iocongress2026" target="_blank" rel="noopener">Source</a></div></div>`);
}

// ------------------------------------------------------------------ share / import / ics
function tokenOf(id) {
  if (/^P\d/.test(id)) return id;
  const t = S.byId.get(id);
  return `${t.day.slice(8)}${t.start.replace(":", "")}${t.room.replace("-", "")}`;
}
function shareUrl() {
  const toks = [...S.stars].filter((id) => S.byId.has(id)).map(tokenOf);
  return `${location.origin}${location.pathname}#picks=${toks.join(".")}`;
}
function importTokens(str) {
  const map = new Map();
  S.byId.forEach((v, id) => map.set(tokenOf(id), id));
  let n = 0;
  str.split(".").forEach((tok) => { const id = map.get(tok); if (id && !S.stars.has(id)) { S.stars.add(id); n++; } });
  save();
  return n;
}
function handleHashImport() {
  const m = location.hash.match(/#picks=([^&]+)/);
  if (m) {
    const n = importTokens(decodeURIComponent(m[1]));
    history.replaceState(null, "", location.pathname);
    setTimeout(() => toast(`Imported ${n} picks`), 300);
  }
  // suggestions made locally with Claude (scripts/match_talks.py prints this link)
  const s = location.hash.match(/#suggest=([^&]+)/);
  if (s) {
    const map = new Map();
    S.byId.forEach((v, id) => map.set(tokenOf(id), id));
    const picks = decodeURIComponent(s[1]).split(".").map((t) => map.get(t)).filter(Boolean)
      .map((id) => ({ id, reason: "From your profile match" }));
    setSuggestions({ picks, profile: { summary: "imported from link" } }, true);
    history.replaceState(null, "", location.pathname);
    setTimeout(() => toast(`${picks.length} suggestions loaded — see My plan`), 300);
  }
}
async function doShare() {
  const url = shareUrl();
  try {
    if (navigator.share) { await navigator.share({ title: "My IOC 2026 plan", url }); return; }
    await navigator.clipboard.writeText(url);
    toast("Link copied");
  } catch (e) { prompt("Copy this link:", url); }
}
function doIcs() {
  const pad = (x) => String(x).padStart(2, "0");
  const utc = (day, t) => {
    const [y, mo, d] = day.split("-").map(Number); const [h, mi] = t.split(":").map(Number);
    const dt = new Date(Date.UTC(y, mo - 1, d, h - UTC_OFFSET_H, mi));
    return `${dt.getUTCFullYear()}${pad(dt.getUTCMonth() + 1)}${pad(dt.getUTCDate())}T${pad(dt.getUTCHours())}${pad(dt.getUTCMinutes())}00Z`;
  };
  const icsEsc = (s) => String(s || "").replace(/[\\,;]/g, (c) => "\\" + c).replace(/\n/g, "\\n");
  const items = [];
  S.days.forEach((d) => planForDay(d).forEach((g) => items.push(g.primary)));
  S.posters.filter((p) => S.stars.has(p.id)).forEach((p) => items.push({ ...p, room: "Poster area", session_title: `Poster ${p.id}` }));
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//IOC2026 planner//EN", "CALSCALE:GREGORIAN"];
  items.forEach((t) => lines.push("BEGIN:VEVENT", `UID:${t.id}@ioc2026-planner`, `DTSTAMP:${utc("2026-11-01", "00:00")}`,
    `DTSTART:${utc(t.day, t.start)}`, `DTEND:${utc(t.day, t.end)}`, `SUMMARY:${icsEsc(`${t.room ? `[${t.room}] ` : ""}${t.title}`)}`,
    `LOCATION:${icsEsc(`Room ${t.room}, CIC Mérida`)}`, `DESCRIPTION:${icsEsc(`${t.presenter}\n${t.session_title || ""}`)}`, "END:VEVENT"));
  lines.push("END:VCALENDAR");
  const blob = new Blob([lines.join("\r\n")], { type: "text/calendar" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = "ioc2026-my-plan.ics"; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
function openImport() {
  openSheet(`<h2>Import</h2>
    <p class="small muted">Paste a shared plan link, or load a <code>my-picks.json</code> file made with Claude (see the repo README).</p>
    <input id="imp-link" type="url" placeholder="https://…#picks=…" style="width:100%;padding:10px;border-radius:10px;border:1px solid var(--line);background:var(--surface-2)">
    <div class="row" style="margin:10px 0"><button class="btn primary" data-action="import-link">Import link</button></div>
    <h3>Suggestions file</h3>
    <input id="imp-file" type="file" accept="application/json,.json">
    ${Object.keys(S.suggestions).length ? `<div class="row" style="margin-top:12px"><button class="btn" data-action="clear-suggestions">Remove current suggestions</button></div>` : ""}`);
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 2200);
}
function applyTheme() {
  if (S.theme === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", S.theme);
}

// ------------------------------------------------------------------ events
function setTab(tab) {
  if (!["now", "programme", "plan", "posters"].includes(tab)) tab = "now";
  S.tab = tab;
  document.querySelectorAll(".tab").forEach((b) => b.setAttribute("aria-current", b.dataset.tab === tab ? "page" : "false"));
  render();
  window.scrollTo(0, 0);
  if (tab === "programme") scrollToLive();
}
function scrollToLive() {
  const el = document.getElementById("live-slot");
  if (el) setTimeout(() => window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - 150 }), 30);
}
function tick() {
  const n = now();
  $("#clock").textContent = `${DAY_LABEL[n.date] ? DAY_LABEL[n.date] + " Dec · " : ""}${fmtMin(n.min)} Mérida${n.simulated ? " (sim)" : ""}`.replace("Mon 30 Dec", "Mon 30 Nov");
  if (S.tab === "now" && $("#sheet").hidden) render();
}

function bind() {
  document.addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-room],[data-star],[data-open],[data-tab],[data-tab-go],[data-day],[data-layout],[data-filter],[data-action],[data-psession],[data-star-session],[data-gap],[data-theme-set],[data-choose]");
    if (!el) return;
    const d = el.dataset;
    if (d.room) { ev.preventDefault(); ev.stopPropagation(); openMap(d.room); return; }
    if (d.choose) { choose(d.choose); render(); return; }
    if (d.star) {
      ev.stopPropagation();
      toggleStar(d.star);
      toast(S.stars.has(d.star) ? "★ Added to My plan" : "Removed from My plan");
      if (!$("#sheet").hidden && el.classList.contains("btn")) openTalk(d.star);
      else if (!$("#sheet").hidden) { el.setAttribute("aria-pressed", S.stars.has(d.star)); el.innerHTML = S.stars.has(d.star) ? STAR_SVG : STAR_O_SVG; el.closest(".talk")?.classList.toggle("starred", S.stars.has(d.star)); }
      const y = window.scrollY; render(); window.scrollTo(0, y);
      return;
    }
    if (d.open) { ev.preventDefault(); openTalk(d.open); return; }
    if (d.tab) { setTab(d.tab); return; }
    if (d.tabGo) { ev.preventDefault(); closeSheet(); setTab(d.tabGo); return; }
    if (d.day) { S.day = d.day; render(); window.scrollTo(0, 0); scrollToLive(); return; }
    if (d.layout) { S.layout = d.layout; save(); render(); openSettings(); $("#sheet").querySelector("details.advanced").open = true; return; }
    if (d.psession) { S.posterSession = Number(d.psession); render(); return; }
    if (d.filter) { if (d.filter === "starred") S.onlyStarred = !S.onlyStarred; else S.onlySuggested = !S.onlySuggested; render(); return; }
    if (d.themeSet) { S.theme = d.themeSet; save(); applyTheme(); openSettings(); return; }
    if (d.gap) { ev.preventDefault(); const [day, a, b] = d.gap.split("|"); openGap(day, a, b); return; }
    if (d.starSession) {
      const s = S.sessions.find((x) => x.id === d.starSession);
      const all = s.talk_ids.every((id) => S.stars.has(id));
      s.talk_ids.forEach((id) => { if (all) { S.stars.delete(id); delete S.chosen[id]; } else S.stars.add(id); });
      save(); const y = window.scrollY; render(); window.scrollTo(0, y); return;
    }
    switch (d.action) {
      case "close": closeSheet(); break;
      case "welcome-browse": S.seenWelcome = true; save(); setTab("programme"); break;
      case "welcome-dismiss": S.seenWelcome = true; save(); render(); break;
      case "settings": openSettings(); break;
      case "realtime": S.simTime = ""; save(); tick(); openSettings(); render(); break;
      case "share": doShare(); break;
      case "ics": doIcs(); break;
      case "import": openImport(); break;
      case "import-link": { const v = $("#imp-link").value; const m = v.match(/picks=([^&]+)/); const n = m ? importTokens(decodeURIComponent(m[1])) : 0; toast(`Imported ${n} picks`); closeSheet(); render(); break; }
      case "clear-suggestions": S.suggestions = {}; S.suggestMeta = null; save(); closeSheet(); render(); break;
      case "star-suggested": Object.keys(S.suggestions).forEach((id) => S.stars.add(id)); save(); render(); toast("Suggestions starred"); break;
      case "show-suggested": ev.preventDefault(); S.onlySuggested = true; S.query = ""; setTab("programme"); break;
      case "clear": if (confirm("Remove all stars?")) { S.stars.clear(); S.chosen = {}; save(); render(); } break;
      case "install": S.installEvt?.prompt(); break;
    }
  });
  $("#btn-settings").addEventListener("click", openSettings);
  $("#btn-map").addEventListener("click", () => openMap(null));
  document.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target.dataset?.room) { e.preventDefault(); openMap(e.target.dataset.room); } });
  $("#sheet-backdrop").addEventListener("click", closeSheet);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });
  document.addEventListener("input", (e) => {
    if (e.target.id === "q") {
      S.query = e.target.value;
      const pos = e.target.selectionStart;
      clearTimeout(bind._q);
      bind._q = setTimeout(() => { render(); const q = $("#q"); if (q) { q.focus(); q.setSelectionRange(pos, pos); } }, 180);
    }
    if (e.target.id === "sim") { S.simTime = e.target.value; save(); tick(); render(); }
  });
  document.addEventListener("change", (e) => {
    if (e.target.id === "imp-file" && e.target.files[0]) {
      e.target.files[0].text().then((txt) => {
        try { const j = JSON.parse(txt); setSuggestions(j, true); toast(`${S.suggestMeta.count} suggestions loaded`); closeSheet(); render(); }
        catch (err) { toast("Not a valid picks file"); }
      });
    }
  });
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); S.installEvt = e; });
}

init();
