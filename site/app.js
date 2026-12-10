/* propedge static site: reads data/props.json and data/players/*.json written by `python -m propedge export`. */
(() => {
  "use strict";
  const FEE = { kalshi: 0.07, polymarket: 0.05 };
  const P_MIN = 0.01, P_MAX = 0.99;
  const PAGE = 100;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  const state = {
    rows: [], meta: null, shown: PAGE, sortKey: "edge", sortDir: -1,
    f: { league: "all", venue: "all", stat: "", date: "", player: "", minEdge: 3, hideFlagged: true, twoSided: true },
    player: null, pstat: null, pdate: null, prow: null,
  };

  // ---------------------------------------------------------------- formatting
  const fmtN = (x) => (x == null ? "–" : Math.abs(x - Math.round(x)) < 1e-9 ? String(Math.round(x)) : x.toFixed(1));
  const moveTxt = (m) => (m == null || Math.abs(m) < 0.005 ? '<span class="muted">–</span>'
    : `<span class="${m > 0 ? "up" : "down"}">${m > 0 ? "▲" : "▼"}${Math.round(Math.abs(m) * 100)}¢</span>`);
  const pct = (x) => (x == null ? "–" : `${Math.round(100 * x)}%`);
  const cents = (x) => (x == null ? "–" : `${Math.round(100 * x)}¢`);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const american = (p) => (p <= 0 || p >= 1 ? "n/a" : p >= 0.5 ? `${Math.round(-100 * p / (1 - p))}` : `+${Math.round(100 * (1 - p) / p)}`);
  const label = (lg, k) => (state.meta?.labels?.[lg]?.[k]) || k;
  const dshort = (d) => (d ? d.slice(5).replace("-", "/") : "");
  function ago(iso) {
    const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
    if (m < 1) return "just now";
    if (m < 60) return `${m} min ago`;
    const h = Math.round(m / 60);
    return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
  }

  // ---------------------------------------------------------------- theme
  const savedTheme = localStorage.getItem("propedge-theme");
  if (savedTheme) document.documentElement.dataset.theme = savedTheme;
  $("#theme-btn").addEventListener("click", () => {
    const dark = getComputedStyle(document.documentElement).colorScheme.includes("dark");
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("propedge-theme", next);
  });
  $("#about-btn").addEventListener("click", () => $("#about").showModal());

  // ---------------------------------------------------------------- load
  fetch("data/props.json", { cache: "no-cache" })
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then((d) => {
      state.rows = d.rows; state.meta = d.meta;
      if (typeof d.meta.trust === "number") TRUST = d.meta.trust;
      $("#updated").textContent = `Updated ${ago(d.meta.generated_at)} · ${d.meta.markets.toLocaleString()} markets`;
      $("#updated").title = new Date(d.meta.generated_at).toLocaleString();
      fillSelects(); render(); renderMM(); startLive();
      const h = location.hash.slice(1);
      if (["mm", "parlay", "picks", "parlays", "check"].includes(h)) showTab(h); else readHash();
    })
    .catch((e) => {
      $("#updated").textContent = "No data yet";
      $("#count").textContent = `Couldn't load data/props.json (${e.message}). Run the GitHub Action, or "python -m propedge export" locally.`;
    });

  function fillSelects() {
    const stats = new Map();
    const dates = new Set();
    for (const r of state.rows) { stats.set(r.stat, label(r.league, r.stat)); if (r.date) dates.add(r.date); }
    const ss = $("#f-stat");
    [...stats.entries()].sort((a, b) => a[1].localeCompare(b[1])).forEach(([k, v]) => ss.add(new Option(v, k)));
    const ds = $("#f-date");
    [...dates].sort().forEach((d) => ds.add(new Option(new Date(d + "T12:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }), d)));
  }

  // ---------------------------------------------------------------- filters
  function bindSeg(id, key) {
    $(id).addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      $$("button", $(id)).forEach((x) => x.classList.toggle("on", x === b));
      state.f[key] = b.dataset.v; state.shown = PAGE; render();
    });
  }
  bindSeg("#f-league", "league");
  bindSeg("#f-venue", "venue");
  const on = (id, ev, fn) => $(id).addEventListener(ev, () => { fn(); state.shown = PAGE; render(); });
  on("#f-stat", "change", () => (state.f.stat = $("#f-stat").value));
  on("#f-date", "change", () => (state.f.date = $("#f-date").value));
  on("#f-player", "input", () => (state.f.player = $("#f-player").value.trim().toLowerCase()));
  on("#f-edge", "input", () => (state.f.minEdge = parseFloat($("#f-edge").value)));
  on("#f-hide-flagged", "change", () => (state.f.hideFlagged = $("#f-hide-flagged").checked));
  on("#f-two-sided", "change", () => (state.f.twoSided = $("#f-two-sided").checked));
  $("#more").addEventListener("click", () => { state.shown += PAGE; render(); });

  $$("#props th[data-k]").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.k;
    if (state.sortKey === k) state.sortDir *= -1; else { state.sortKey = k; state.sortDir = ["player", "stat", "venue"].includes(k) ? 1 : -1; }
    $$("#props th").forEach((x) => x.classList.remove("sorted", "asc", "desc"));
    th.classList.add("sorted", state.sortDir > 0 ? "asc" : "desc");
    render();
  }));

  function filtered() {
    const f = state.f;
    const min = isNaN(f.minEdge) ? -Infinity : f.minEdge / 100;
    return state.rows.filter((r) =>
      (f.league === "all" || r.league === f.league) &&
      (f.venue === "all" || r.venue === f.venue) &&
      (!f.stat || r.stat === f.stat) &&
      (!f.date || r.date === f.date) &&
      (!f.player || r.player.toLowerCase().includes(f.player)) &&
      r.edge >= min &&
      (!f.hideFlagged || !r.flags) &&
      (!f.twoSided || (r.yes_bid != null && r.yes_ask != null && r.yes_ask - r.yes_bid <= 0.15)));
  }

  function render() {
    const k = state.sortKey, dir = state.sortDir;
    const rows = filtered().sort((a, b) => {
      const x = a[k], y = b[k];
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
    });
    $("#count").textContent = `${rows.length.toLocaleString()} of ${state.rows.length.toLocaleString()} markets match. Click a row for the simulation.`;
    const tb = $("#props tbody");
    tb.innerHTML = rows.slice(0, state.shown).map((r, i) => {
      const flags = (r.flags || "").split(" ").filter(Boolean).map((f) => `<span class="flag">${esc(f)}</span>`).join(" ");
      const scale = r.team_scale == null ? "–" : `×${r.team_scale.toFixed(2)}`;
      return `<tr tabindex="0" data-i="${state.rows.indexOf(r)}">
        <td class="pl"><b>${esc(r.player)}</b><span>${r.league.toUpperCase()} · ${dshort(r.date)} · ${esc(r.team && r.opp ? `${r.team} vs ${r.opp}` : r.game)}</span></td>
        <td class="mk"><b>${esc(label(r.league, r.stat))}</b><span>over ${fmtN(r.line)}</span></td>
        <td>${r.venue === "kalshi" ? "Kalshi" : "Polymarket"}</td>
        <td class="num">${r.live ? '<i class="live-dot" title="Live price"></i>' : ""}${cents(r.yes_bid)} / ${cents(r.yes_ask)}</td>
        <td class="num">${moveTxt(r.move_6h)}</td>
        <td class="num">${pct(r.p_over)}</td>
        <td class="num">${r.proj == null ? "–" : r.proj.toFixed(1)} <span class="muted">/ ${r.avg.toFixed(1)}</span></td>
        <td class="num">${pct(r.hit_l10)}</td>
        <td class="num">${scale}</td>
        <td class="num"><span class="side">${r.side}</span> ${cents(r.cost)}</td>
        <td class="num ${r.edge > 0 ? "pos" : "neg"}">${r.edge > 0 ? "+" : ""}${(100 * r.edge).toFixed(1)}¢</td>
        <td class="num">${(100 * r.kelly / 4).toFixed(1)}%</td>
        <td>${flags}</td></tr>`;
    }).join("");
    $("#more").hidden = rows.length <= state.shown;
  }

  const openRow = (tr) => { if (tr) openPlayer(state.rows[+tr.dataset.i]); };
  $("#props tbody").addEventListener("click", (e) => openRow(e.target.closest("tr")));
  $("#props tbody").addEventListener("keydown", (e) => { if (e.key === "Enter") openRow(e.target.closest("tr")); });

  // ---------------------------------------------------------------- hash (shareable player links)
  function readHash() {
    const m = location.hash.match(/^#p=(\w+)-(\d+)(?:&s=(\w+))?/);
    if (!m) return;
    const r = state.rows.find((x) => x.league === m[1] && String(x.player_id) === m[2] && (!m[3] || x.stat === m[3]))
      || state.rows.find((x) => x.league === m[1] && String(x.player_id) === m[2]);
    if (r) openPlayer(r);
  }

  // ---------------------------------------------------------------- player drawer
  const drawer = $("#drawer");
  function closeDrawer() { drawer.hidden = true; history.replaceState(null, "", location.pathname + location.search); }
  drawer.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) closeDrawer(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !drawer.hidden) closeDrawer(); });

  async function openPlayer(row) {
    state.prow = row; state.pstat = row.stat; state.pdate = row.date;
    drawer.hidden = false;
    $("#d-name").textContent = row.player;
    $("#d-context").textContent = "Loading simulation…";
    $("#d-out").innerHTML = ""; $("#c1").innerHTML = ""; $("#c2").innerHTML = "";
    $("#d-line").value = row.line;
    $("#d-price").value = row.yes_ask ?? row.yes_bid ?? "";
    $("#d-fee").value = String(FEE[row.venue] ?? 0);
    history.replaceState(null, "", `#p=${row.league}-${row.player_id}&s=${row.stat}`);
    try {
      const r = await fetch(`data/players/${row.league}-${row.player_id}.json`, { cache: "no-cache" });
      state.player = r.ok ? await r.json() : null;
    } catch { state.player = null; }
    drawPlayer();
    $(".drawer-panel").scrollTop = 0;
    $(".drawer-panel .close").focus();
  }

  function simFor(p) {
    if (!p || !p.sims) return null;
    return p.sims[state.pdate] || Object.values(p.sims)[0] || null;
  }

  function drawPlayer() {
    const p = state.player, row = state.prow;
    const sim = simFor(p);
    const c = sim?.context;
    let ctx = `${row.league.toUpperCase()} · ${row.game}`;
    if (c) {
      const where = c.home == null ? "" : c.home ? "vs " : "@ ";
      ctx = `${row.league.toUpperCase()} · ${dshort(c.date)} ${where}${c.opponent}`;
      ctx += c.has_line
        ? ` · ${c.details} · implied team total ${c.team_total.toFixed(1)} (×${c.scale.toFixed(2)} vs usual)`
        : " · no betting line yet (neutral game context)";
    }
    $("#d-context").textContent = ctx;
    const notes = row.notes || "";
    $("#d-notes").hidden = !notes;
    $("#d-notes").textContent = notes ? `Adjusted for: ${notes}` : "";

    const statsAvail = p ? Object.keys(p.labels) : [row.stat];
    const marketStats = new Set(state.rows.filter((r) => r.league === row.league && r.player_id === row.player_id).map((r) => r.stat));
    $("#d-stats").innerHTML = statsAvail.map((k) =>
      `<button type="button" role="tab" data-k="${k}" class="${k === state.pstat ? "on" : ""}" aria-selected="${k === state.pstat}">${esc(p ? p.labels[k] : label(row.league, k))}${marketStats.has(k) ? " •" : ""}</button>`).join("");
    drawStat();
    drawMarkets();
  }

  $("#d-stats").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    state.pstat = b.dataset.k;
    $$("#d-stats button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); });
    // default the line to this stat's market line if there is one, else near the season average
    const m = state.rows.find((r) => r.league === state.prow.league && r.player_id === state.prow.player_id && r.stat === state.pstat);
    if (m) { $("#d-line").value = m.line; $("#d-price").value = m.yes_ask ?? m.yes_bid ?? ""; $("#d-fee").value = String(FEE[m.venue] ?? 0); }
    else {
      const avg = state.player?.season_avg?.[state.pstat] ?? 0;
      $("#d-line").value = Math.max(0.5, Math.round(avg) - 0.5);
      $("#d-price").value = "";
    }
    drawStat();
  });
  ["#d-line", "#d-price", "#d-fee"].forEach((id) => $(id).addEventListener("input", drawStat));

  function probOver(dist, line) {
    let tot = 0, over = 0;
    dist.v.forEach((v, i) => { tot += dist.c[i]; if (v > line) over += dist.c[i]; });
    return tot ? Math.min(Math.max(over / tot, P_MIN), P_MAX) : null;
  }

  function drawStat() {
    const p = state.player, k = state.pstat;
    const line = parseFloat($("#d-line").value);
    const price = parseFloat($("#d-price").value);
    const rate = parseFloat($("#d-fee").value) || 0;
    const sim = simFor(p);
    const dist = sim?.dist?.[k];
    const lab = p ? p.labels[k] : label(state.prow.league, k);
    let pOver = null, mean = null;
    if (dist && !isNaN(line)) {
      pOver = probOver(dist, line);
      let tot = 0, s = 0; dist.v.forEach((v, i) => { tot += dist.c[i]; s += v * dist.c[i]; }); mean = s / tot;
    } else if (state.prow.stat === k && state.prow.line === line) {
      pOver = state.prow.p_over;
    }
    const tiles = [];
    const season = p?.season_avg?.[k];
    tiles.push(tile("Simulated mean", mean == null ? "–" : mean.toFixed(1), season == null ? "" : `season avg ${season.toFixed(1)}`));
    if (pOver != null) {
      tiles.push(tile(`P(over ${fmtN(line)})`, pct(pOver), `fair ${pOver.toFixed(2)} · ${american(pOver)}`));
      tiles.push(tile("P(at or under)", pct(1 - pOver), `fair ${(1 - pOver).toFixed(2)} · ${american(1 - pOver)}`));
      if (!isNaN(price) && price > 0 && price < 1) {
        const fee = (c) => rate * c * (1 - c);
        const eYes = pOver - (price + fee(price)), eNo = (1 - pOver) - ((1 - price) + fee(1 - price));
        const best = eYes >= eNo ? ["YES", eYes] : ["NO", eNo];
        tiles.push(tile(`Edge at ${Math.round(price * 100)}¢`, `<span class="${best[1] > 0 ? "pos" : "neg"}">${best[1] > 0 ? "+" : ""}${(100 * best[1]).toFixed(1)}¢</span>`,
          `buy ${best[0]} · NO price taken as 1 − YES`));
      }
    } else {
      tiles.push(tile("P(over)", "–", "no simulation for this stat"));
    }
    $("#d-out").innerHTML = tiles.join("");

    W = Math.max(300, Math.min(900, Math.round($("#c1").clientWidth || 640)));
    $("#c1-title").textContent = dist ? `Simulated ${lab.toLowerCase()} — ${sim.n.toLocaleString()} games` : "Simulated outcomes (not available for this stat)";
    $("#c1").innerHTML = dist ? histogram(dist, line, lab) : "";
    const games = (p?.games || []).filter((g) => g.s[k] != null);
    $("#c2-title").textContent = `${lab}, this season game by game (${games.length})`;
    $("#c2").innerHTML = games.length ? gameBars(games, k, line) : "";
    bindTips();
    $("#d-log").innerHTML = games.length
      ? `<thead><tr><th>Date</th><th>Opp</th><th>Result</th><th class="num">${esc(lab)}</th><th>vs line</th></tr></thead><tbody>${
        games.slice().reverse().map((g) => `<tr><td>${dshort(g.d)}</td><td>${g.home ? "vs" : "@"} ${esc(g.opp)}</td><td>${esc(g.res)}</td><td class="num">${fmtN(g.s[k])}</td><td>${g.s[k] > line ? "over" : "at/under"}</td></tr>`).join("")}</tbody>`
      : "";
  }

  const tile = (k, v, s) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`;

  function drawMarkets() {
    const row = state.prow;
    const ms = state.rows.filter((r) => r.league === row.league && r.player_id === row.player_id)
      .sort((a, b) => a.stat.localeCompare(b.stat) || a.line - b.line);
    $("#d-markets").innerHTML = `<thead><tr><th>Market</th><th>Venue</th><th class="num">Bid/ask</th><th class="num">6h move</th><th class="num">Model</th><th class="num">Edge</th><th></th></tr></thead><tbody>${
      ms.map((r) => `<tr><td>${esc(label(r.league, r.stat))} over ${fmtN(r.line)}</td><td>${r.venue === "kalshi" ? "Kalshi" : "Polymarket"}</td>
        <td class="num">${cents(r.yes_bid)} / ${cents(r.yes_ask)}</td><td class="num">${moveTxt(r.move_6h)}</td><td class="num">${pct(r.p_over)}</td>
        <td class="num ${r.edge > 0 ? "pos" : "neg"}">${r.edge > 0 ? "+" : ""}${(100 * r.edge).toFixed(1)}¢ ${r.side}</td>
        <td><a href="${esc(r.url)}" target="_blank" rel="noopener">open ↗</a></td></tr>`).join("")}</tbody>`;
  }

  // ---------------------------------------------------------------- charts (hand-drawn SVG)
  let W = 640;
  const H = 236, M = { t: 30, r: 12, b: 28, l: 40 };

  function niceTicks(max, n = 4) {
    if (max <= 0) return [0];
    const raw = max / n, mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
    const out = []; for (let v = 0; v < max + step - 1e-9; v += step) out.push(+v.toFixed(6));
    if (out[out.length - 1] < max) out.push(+(out[out.length - 1] + step).toFixed(6));
    return out;
  }

  function bar(x, y, w, h, cls, tipText) {
    // Rounded data-end (top), square at the baseline; transparent hit target spans the full column height.
    const r = Math.min(4, w / 2, h);
    const d = h <= 0 ? "" : `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
    return `<g class="col" data-tip="${esc(tipText)}"><rect class="hit" x="${x - 1}" y="${M.t}" width="${w + 2}" height="${H - M.t - M.b}"></rect>${d ? `<path class="bar ${cls}" d="${d}"></path>` : ""}</g>`;
  }

  function histogram(dist, line, lab) {
    // Trim to the 0.5–99.5 percentile so one freak sim doesn't squash the chart.
    const tot = dist.c.reduce((a, b) => a + b, 0);
    let acc = 0, lo = dist.v[0], hi = dist.v[dist.v.length - 1];
    for (let i = 0; i < dist.v.length; i++) { acc += dist.c[i]; if (acc / tot >= 0.005) { lo = dist.v[i]; break; } }
    acc = 0;
    for (let i = dist.v.length - 1; i >= 0; i--) { acc += dist.c[i]; if (acc / tot >= 0.005) { hi = dist.v[i]; break; } }
    // Bin wide ranges (yards) so bars stay readable.
    const span = hi - lo + 1, bw = span > 60 ? Math.ceil(span / 40) : 1;
    const bins = new Map();
    dist.v.forEach((v, i) => {
      const vv = Math.min(Math.max(v, lo), hi);
      const b = lo + Math.floor((vv - lo) / bw) * bw;
      bins.set(b, (bins.get(b) || 0) + dist.c[i]);
    });
    const keys = []; for (let b = lo; b <= hi; b += bw) keys.push(b);
    const maxP = Math.max(...keys.map((b) => (bins.get(b) || 0) / tot));
    const iw = W - M.l - M.r, ih = H - M.t - M.b;
    const step = iw / keys.length, gap = Math.min(2, step * 0.2), w = Math.max(step - gap, 1);
    const yT = niceTicks(maxP * 100);
    const yMax = yT[yT.length - 1] / 100 || maxP;
    const y = (p) => M.t + ih - (p / yMax) * ih;
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Histogram of simulated ${esc(lab)}">`;
    yT.forEach((t) => { s += `<line class="grid" x1="${M.l}" x2="${W - M.r}" y1="${y(t / 100)}" y2="${y(t / 100)}"/><text x="${M.l - 6}" y="${y(t / 100) + 4}" text-anchor="end">${t}%</text>`; });
    keys.forEach((b, i) => {
      const p = (bins.get(b) || 0) / tot;
      const x = M.l + i * step + gap / 2;
      const top = b + bw - 1;
      const over = b > line;
      const rangeLab = bw === 1 ? `${b}` : `${b}–${top}`;
      s += bar(x, y(p), w, M.t + ih - y(p), over ? "over" : "under", `${rangeLab} ${lab.toLowerCase()}: ${(100 * p).toFixed(1)}% of sims (${over ? "over" : "at/under"} ${fmtN(line)})`);
    });
    s += `<line class="base" x1="${M.l}" x2="${W - M.r}" y1="${M.t + ih}" y2="${M.t + ih}"/>`;
    const xTicks = Math.min(keys.length, W < 500 ? 5 : 8), every = Math.ceil(keys.length / xTicks);
    keys.forEach((b, i) => { if (i % every === 0) s += `<text x="${M.l + i * step + step / 2}" y="${H - 8}" text-anchor="middle">${b}</text>`; });
    if (!isNaN(line) && line >= lo - bw && line <= hi + bw) {
      const lx = M.l + ((line + 0.5 - lo) / bw) * step;
      const anchor = lx > W - 90 ? "end" : "start";
      s += `<line class="line" x1="${lx}" x2="${lx}" y1="${M.t - 8}" y2="${M.t + ih}"/><text class="line-label" x="${lx + (anchor === "start" ? 4 : -4)}" y="${M.t - 12}" text-anchor="${anchor}">line ${fmtN(line)}</text>`;
    }
    return s + "</svg>";
  }

  function gameBars(games, k, line) {
    const vals = games.map((g) => g.s[k]);
    const vMax = Math.max(...vals, isNaN(line) ? 0 : line, 1);
    const vMin = Math.min(0, ...vals);
    const iw = W - M.l - M.r, ih = H - M.t - M.b;
    const yT = niceTicks(vMax);
    const top = yT[yT.length - 1];
    const y = (v) => M.t + ih - ((v - vMin) / (top - vMin)) * ih;
    const step = iw / games.length, gap = Math.min(2, step * 0.2), w = Math.max(step - gap, 1);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(k)} by game this season">`;
    yT.forEach((t) => { s += `<line class="grid" x1="${M.l}" x2="${W - M.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${M.l - 6}" y="${y(t) + 4}" text-anchor="end">${t}</text>`; });
    games.forEach((g, i) => {
      const v = g.s[k], x = M.l + i * step + gap / 2;
      const y0 = y(Math.max(v, 0)), h = Math.abs(y(0) - y(v));
      s += bar(x, y0, w, h, v > line ? "over" : "under", `${dshort(g.d)} ${g.home ? "vs" : "@"} ${g.opp} (${g.res || "–"}): ${fmtN(v)}`);
    });
    s += `<line class="base" x1="${M.l}" x2="${W - M.r}" y1="${y(0)}" y2="${y(0)}"/>`;
    const every = Math.ceil(games.length / (W < 500 ? 4 : 6));
    games.forEach((g, i) => { if (i % every === 0 || i === games.length - 1) s += `<text x="${M.l + i * step + step / 2}" y="${H - 8}" text-anchor="middle">${dshort(g.d)}</text>`; });
    if (!isNaN(line)) {
      s += `<line class="line" x1="${M.l}" x2="${W - M.r}" y1="${y(line)}" y2="${y(line)}"/><text class="line-label" x="${M.l + 4}" y="${M.t - 12}">dashed = line ${fmtN(line)}</text>`;
    }
    return s + "</svg>";
  }

  let rz;
  addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => { if (!drawer.hidden && state.player) drawStat(); }, 150); });


  // ---------------------------------------------------------------- tabs
  function showTab(t) {
    $$(".tabs button").forEach((b) => { const on = b.dataset.tab === t; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); });
    $$(".tabpanel").forEach((p) => (p.hidden = p.id !== `tab-${t}`));
    if (t === "picks" || t === "parlays" || t === "check") loadHistory();
    if (!location.hash.startsWith("#p=")) history.replaceState(null, "", t === "all" ? location.pathname : `#${t}`);
  }
  $(".tabs").addEventListener("click", (e) => { const b = e.target.closest("button[data-tab]"); if (b) showTab(b.dataset.tab); });

  // ---------------------------------------------------------------- picks math (mirrors propedge/picks.py)
  let TRUST = 0.5; const MAX_DISAGREE = 0.15;   // TRUST comes from the data's fitted value (meta.trust)
  const sideProb = (r, k = "p_over") => (r[k] == null ? null : r.side === "YES" ? r[k] : 1 - r[k]);
  const sideMid = (r) => {
    if (r.yes_bid == null || r.yes_ask == null) return null;
    const m = (r.yes_bid + r.yes_ask) / 2; return r.side === "YES" ? m : 1 - m;
  };
  const modelProb = (r) => Math.min(...[sideProb(r), sideProb(r, "p_stat_model")].filter((x) => x != null));
  const adjProb = (r) => { const m = sideMid(r); return m == null ? null : m + TRUST * (modelProb(r) - m); };
  const consEdge = (r) => { const p = adjProb(r); return p == null ? -1 : p - r.cost; };
  const disagree = (r) => { const m = sideMid(r); return m == null ? 1 : Math.abs(modelProb(r) - m); };
  const pickText = (r) => `${r.side === "YES" ? "OVER" : "UNDER"} ${fmtN(r.line)} ${label(r.league, r.stat)}`;
  const venueName = (v) => (v === "kalshi" ? "Kalshi" : "Polymarket");

  // ---------------------------------------------------------------- MONEY MAKERS
  function renderMM() {
    const mm = state.meta?.money_makers || [];
    const box = $("#mm-cards");
    if (!mm.length) {
      box.innerHTML = `<div class="empty">Nothing clears the bar right now. That's normal: the list only shows picks that pass every
        filter below, and it never pads with weaker ones. Check back after the next update.</div>`;
      return;
    }
    box.innerHTML = mm.map((r, i) => {
      const kelly = Math.max(0, (r.p_adj - r.cost) / (1 - r.cost)) / 4;
      return `<article class="card">
        <div class="rank">#${i + 1} · ${r.league.toUpperCase()} · ${dshort(r.date)} · ${esc(r.game)}</div>
        <h3>${esc(r.player)}</h3>
        <div class="pick"><b>${esc(pickText(r))}</b></div>
        <div class="meta">Buy ${r.side} on ${venueName(r.venue)} at ${cents(r.cost)} incl. fee · market says ${pct(r.p_mkt)}</div>
        <div class="nums">
          <div><div class="k">Win chance</div><div class="v">${pct(r.p_adj)}</div></div>
          <div><div class="k">Edge / $1</div><div class="v pos">+${(100 * r.cons_edge).toFixed(1)}¢</div></div>
          <div><div class="k">¼ Kelly</div><div class="v">${(100 * kelly).toFixed(1)}%</div></div>
        </div>
        <div class="meta">Simulation ${pct(sideProb(r))} · stat model ${pct(sideProb(r, "p_stat_model"))} · last 10: ${pct(r.side === "YES" ? r.hit_l10 : 1 - r.hit_l10)}</div>
        <div class="acts"><button type="button" data-mm="${i}">See simulation</button>
          <a href="${esc(r.url)}" target="_blank" rel="noopener">Open on ${venueName(r.venue)} ↗</a></div>
      </article>`;
    }).join("") + (mm.length < 3 ? `<div class="empty">Only ${mm.length} pick${mm.length > 1 ? "s" : ""} qualif${mm.length > 1 ? "y" : "ies"} right now. The list isn't padded with weaker ones.</div>` : "");
  }
  $("#mm-cards").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-mm]"); if (!b) return;
    const m = state.meta.money_makers[+b.dataset.mm];
    const row = state.rows.find((r) => r.league === m.league && r.player_id === m.player_id && r.stat === m.stat && r.line === m.line && r.venue === m.venue) || m;
    openPlayer(row);
  });

  // ---------------------------------------------------------------- parlay builder (mirrors picks.build_parlays)
  let pbLeague = "all";
  const pbLocked = new Map();   // id -> row
  const pbExcluded = new Map(); // id -> row
  let pbResults = [];
  $("#pb-league").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    $$("button", $("#pb-league")).forEach((x) => x.classList.toggle("on", x === b)); pbLeague = b.dataset.v;
  });

  function parseTarget(s) {
    const t = String(s).trim().toLowerCase().replace(/x$/, "").trim();
    if (/^[+-]\d+$/.test(t) && Math.abs(+t) >= 100) { const o = +t; return o > 0 ? 1 + o / 100 : 1 + 100 / -o; }
    const v = parseFloat(t); return isFinite(v) ? v : NaN;
  }
  const legId = (r) => [r.league, r.player_id, r.stat, r.line, r.side, r.venue].join("|");
  const started = (r, now) => r.start_time && new Date(r.start_time).getTime() <= now;
  const usDate = (d) => d.toLocaleDateString("en-CA", { timeZone: "America/New_York" });
  function datesFor(when) {
    if (when === "all") return null;
    const n = when === "today" ? 1 : +when, out = [];
    for (let i = 0; i < n; i++) out.push(usDate(new Date(Date.now() + i * 86400000)));
    return out;
  }
  const toCand = (r) => {
    const p = adjProb(r);
    return { r, id: legId(r), p, w: -Math.log(r.cost), e: Math.log(p / r.cost),
      g: r.game_key || `${r.league}|${r.date}|${r.game}`, pl: `${r.league}|${r.player_id}` };
  };

  function parlayCandidates(o) {
    const now = Date.now(), best = new Map();
    for (const r of state.rows) {
      if (o.leagues && !o.leagues.includes(r.league)) continue;
      if (o.venues && !o.venues.includes(r.venue)) continue;
      if (o.dates && !o.dates.includes(r.date)) continue;
      if (r.flags || r.yes_bid == null || r.yes_ask == null || r.yes_ask - r.yes_bid > 0.10) continue;
      if (r.cost < 0.20 || r.cost > 0.92 || (r.games || 0) < 6) continue;
      if (sideProb(r) == null || disagree(r) > MAX_DISAGREE || consEdge(r) <= 0.005) continue;
      if (adjProb(r) < o.minWin || started(r, now)) continue;
      const c = toCand(r);
      if (o.excluded.has(c.id)) continue;
      const key = `${r.league}|${r.player_id}|${r.stat}|${r.side}`;
      if (!best.has(key) || c.e > best.get(key).e) best.set(key, c);
    }
    return [...best.values()].sort((a, b) => b.e - a.e);
  }

  function buildParlays(target, o) {
    // Mirrors picks.build_parlays (including same-game pairs); keep them in step.
    const now = Date.now();
    const pairs = state.meta?.pairs || {};
    const perGame = o.sameGame ? 2 : 1;
    const locks = [...o.locked.values()].filter((r) => !started(r, now)).map(toCand);
    const lg = new Set(locks.map((l) => l.g)), lp = new Set(locks.map((l) => l.pl)), lid = new Set(locks.map((l) => l.id));
    const cands = parlayCandidates(o).filter((c) => !lid.has(c.id) && (o.sameGame || !lg.has(c.g)) && !lp.has(c.pl)).slice(0, 400);
    const lt = Math.log(target), lo = Math.log(target * (1 - o.tol)), hi = Math.log(target * (1 + o.tol));
    const baseE = locks.reduce((a, l) => a + l.e, 0), baseW = locks.reduce((a, l) => a + l.w, 0);
    if (baseW > hi || locks.length > o.maxLegs) return { parlays: [], cands: cands.length, tooBig: baseW > hi };
    const legAt = (i) => (i < 0 ? locks[-i - 1] : cands[i]);
    const joint = (pa, pb, phi) => Math.min(Math.max(pa * pb + phi * Math.sqrt(Math.max(pa * (1 - pa) * pb * (1 - pb), 0)),
      Math.max(0, pa + pb - 1) + 1e-6), Math.min(pa, pb));
    // state.gl: [[game, legIndex], ...] (locked legs use negative indexes)
    function add(s, j) {
      const c = cands[j];
      if (s.ps.has(c.pl)) return null;
      const here = s.gl.filter(([g]) => g === c.g).map(([, i]) => i);
      if (here.length >= perGame) return null;
      const base = { idx: [...s.idx, j], gl: [...s.gl, [c.g, j]], ps: new Set(s.ps).add(c.pl) };
      if (!here.length) return { ...base, se: s.se + c.e, sw: s.sw + c.w };
      const a = legAt(here[0]);
      const phi = pairs[[a.id, c.id].sort().join("~")] || 0;
      const P = joint(a.p, c.p, phi), Pm = joint(sideMid(a.r), sideMid(c.r), phi);
      const dw = c.w + Math.log(sideMid(a.r) * sideMid(c.r) / Pm);
      return { ...base, se: s.se + Math.log(P / a.p) + dw, sw: s.sw + dw };
    }
    let states = [{ se: baseE, sw: baseW, idx: [], gl: locks.map((l, i) => [l.g, -i - 1]), ps: lp }];
    const finals = [];
    if (locks.length >= o.minLegs && baseW >= lo && baseW <= hi) finals.push(states[0]);
    const wMin = cands.length ? Math.min(...cands.map((c) => c.w)) : 0, wMax = cands.length ? Math.max(...cands.map((c) => c.w)) : 0;
    for (let depth = locks.length + 1; depth <= o.maxLegs; depth++) {
      const need = Math.max(o.minLegs - depth, 0), room = o.maxLegs - depth;
      const pace = depth < o.minLegs ? lt * depth / o.minLegs : lt;
      const nxt = [];
      for (const s of states) {
        const start = s.idx.length ? s.idx[s.idx.length - 1] + 1 : 0;
        for (let j = start; j < cands.length; j++) {
          if (s.sw + cands[j].w > hi + 0.5) continue;
          const st = add(s, j);
          if (!st) continue;
          const w = st.sw;
          if (w > hi || w + need * wMin > hi || w + room * wMax < lo) continue;   // can't land in the window any more
          nxt.push(st);
          if (depth >= o.minLegs && w >= lo && w <= hi) finals.push(st);
        }
      }
      nxt.sort((a, b) => (b.se - 0.02 * Math.abs(pace - b.sw)) - (a.se - 0.02 * Math.abs(pace - a.sw)));
      states = nxt.slice(0, o.maxLegs <= 6 ? 2500 : 1000);
      if (!states.length) break;
    }
    finals.sort((a, b) => b.se - a.se);
    const picked = [];
    for (const f of finals) {
      if (picked.some((p) => f.idx.filter((j) => p.idx.includes(j)).length > 1)) continue;
      const legs = [...locks, ...f.idx.map((j) => cands[j])];
      const payout = Math.exp(f.sw), pHit = Math.exp(f.se - f.sw);
      picked.push({ idx: f.idx, legs, payout, pHit, implied: 1 / payout, ev: pHit * payout - 1,
        kelly: Math.max(0, (pHit * payout - 1) / (payout - 1)), sameGame: new Set(legs.map((l) => l.g)).size < legs.length });
      if (picked.length >= 3) break;
    }
    return { parlays: picked, cands: cands.length };
  }

  function pbOptions() {
    const v = $("#pb-venue").value;
    let minLegs = +$("#pb-min").value, maxLegs = +$("#pb-legs").value;
    if (minLegs > maxLegs) [minLegs, maxLegs] = [maxLegs, minLegs];
    return { minLegs, maxLegs, tol: +$("#pb-tol").value, minWin: +$("#pb-minwin").value,
      leagues: pbLeague === "all" ? null : [pbLeague], venues: v === "all" ? null : [v],
      dates: datesFor($("#pb-when").value), locked: pbLocked, excluded: pbExcluded, sameGame: $("#pb-sgp").checked };
  }

  function renderLocks() {
    const box = $("#pb-locks");
    const chips = [...pbLocked.values()].map((r) => `<span class="chip">📌 ${esc(r.player)} ${esc(pickText(r))}<button type="button" data-unlock="${esc(legId(r))}" aria-label="Unlock">✕</button></span>`)
      .concat([...pbExcluded.values()].map((r) => `<span class="chip">🚫 ${esc(r.player)} ${esc(pickText(r))}<button type="button" data-unex="${esc(legId(r))}" aria-label="Allow again">↺</button></span>`));
    box.hidden = !chips.length;
    box.innerHTML = chips.length ? `<span>Your choices:</span> ${chips.join("")} <button type="button" class="legbtn" data-clear>Clear all</button>` : "";
  }
  $("#pb-locks").addEventListener("click", (e) => {
    const t = e.target.closest("button"); if (!t) return;
    if (t.dataset.unlock) pbLocked.delete(t.dataset.unlock);
    if (t.dataset.unex) pbExcluded.delete(t.dataset.unex);
    if ("clear" in t.dataset) { pbLocked.clear(); pbExcluded.clear(); }
    runBuilder();
  });

  const americanX = (m) => (m >= 2 ? `+${Math.round((m - 1) * 100)}` : `${Math.round(-100 / (m - 1))}`);
  const stakeVal = () => Math.max(1, +$("#pb-stake").value || 10);
  const matchup = (r) => (r.team && r.opp ? `${r.team} vs ${r.opp}` : r.game);

  function payoutBox(m, stake, label, extra = "") {
    return `<div class="k">${label}</div><div class="big">${m.toFixed(2)}x</div>
      <div class="row"><span>American odds</span><b>${americanX(m)}</b></div>
      <div class="row"><span>Break-even chance</span><b>${(100 / m).toFixed(1)}%</b></div>
      <div class="row"><span>$${stake.toFixed(0)} returns</span><b>$${(stake * m).toFixed(2)}</b></div>${extra}`;
  }

  function updateTargetBox() {
    const box = $("#pb-payout"), m = parseTarget($("#pb-target").value);
    const ok = m > 1.05 && m <= 1000;
    box.classList.toggle("bad", !ok);
    box.innerHTML = ok ? payoutBox(m, stakeVal(), "Target payout")
      : `<div class="k">Target payout</div><div class="big">Enter a payout</div><div class="row"><span>like 2.7x or +170</span></div>`;
  }
  ["#pb-target", "#pb-stake"].forEach((id) => $(id).addEventListener("input", () => {
    updateTargetBox();
    if (pbResults.length) renderResults(pbResults, pbMeta);   // keep the stake maths on results in step
  }));
  updateTargetBox();

  let pbMeta = {};
  function runBuilder() {
    renderLocks();
    const out = $("#pb-out");
    const target = parseTarget($("#pb-target").value);
    if (!(target > 1.05) || target > 1000) { out.innerHTML = `<div class="empty">Enter a payout above 1.05x, like 2.7x or +170.</div>`; pbResults = []; return; }
    const o = pbOptions();
    const t0 = performance.now();
    const { parlays: ps, cands, tooBig } = buildParlays(target, o);
    const ms = Math.round(performance.now() - t0);
    if (!ps.length) {
      pbResults = [];
      out.innerHTML = `<div class="empty">${tooBig ? `Your locked legs already pay more than ${target.toFixed(2)}x. Unlock one or raise the payout.`
        : !cands ? `No legs match these filters${o.dates ? ` (no qualifying games ${o.dates.length === 1 ? "today" : "in that window"}; "today" follows US Eastern time)` : ""}. Loosen the per-leg win chance, games, league or venue.`
        : `No ${o.minLegs === o.maxLegs ? o.minLegs : `${o.minLegs}–${o.maxLegs}`}-leg parlay from the ${cands} qualifying legs pays ${target.toFixed(2)}x (±${Math.round(o.tol * 100)}%).
          ${o.minLegs >= 8 ? "Many legs need a big payout: every leg adds at least ~1.1x. " : ""}Try a different payout or leg count, a looser accuracy, or both venues.`}</div>`;
      return;
    }
    pbResults = ps; pbMeta = { cands, ms };
    renderResults(ps, pbMeta);
  }

  function renderResults(ps, meta) {
    const stake = stakeVal();
    $("#pb-out").innerHTML = `<p class="muted small">Picked from ${meta.cands} qualifying legs in ${meta.ms} ms; games already under way are skipped.</p>` +
      ps.map((p, i) => `<article class="parlay">
        <div class="p-head">
          <div class="p-title"><div class="p-rank">${i === 0 ? "Best parlay" : `Option ${i + 1}`}</div>
            <h3>${p.legs.length} legs</h3>
            <div class="p-stats"><span><b>${(100 * p.pHit).toFixed(1)}%</b> win chance</span>
              <span><b>${(100 * p.implied).toFixed(1)}%</b> market</span>
              <span class="${p.ev > 0 ? "pos" : ""}"><b>${p.ev > 0 ? "+" : ""}${(100 * p.ev).toFixed(1)}%</b> expected value</span>
              <span><b>${(100 * p.kelly / 4).toFixed(1)}%</b> ¼ Kelly stake</span></div>
          </div>
          <div class="payout-box mini"><div class="k">Payout</div><div class="big">${p.payout.toFixed(2)}x</div>
            <div class="line"><b>${americanX(p.payout)}</b> · $${stake.toFixed(0)} returns <b>$${(stake * p.payout).toFixed(2)}</b></div></div>
        </div>
        ${p.legs.length > 6 ? `<p class="p-warn">Long parlay: each leg's model error multiplies, so treat the win chance as rough.</p>` : ""}
        ${p.sameGame ? `<p class="p-warn">Same-game legs: the win chance uses how these legs move together in the simulation, and the payout is
          an estimate of a correlation-aware combo price. Kalshi's actual combo quote may differ; check it before buying.</p>` : ""}
        <ol class="legs">${p.legs.map((l) => { const r = l.r, locked = pbLocked.has(l.id);
          return `<li class="leg ${locked ? "locked" : ""}">
            <div><div class="leg-name"><b>${esc(r.player)}</b> <span class="side">${r.side === "YES" ? "Over" : "Under"} ${fmtN(r.line)}</span> ${esc(label(r.league, r.stat))}</div>
              <div class="leg-meta">${r.league.toUpperCase()} · ${dshort(r.date)} · ${esc(matchup(r))} · ${venueName(r.venue)} ${r.side} ${cents(r.cost)}
                · sim ${pct(sideProb(r))}, stat ${pct(sideProb(r, "p_stat_model"))}, market ${pct(sideMid(r))}, last 10 ${pct(r.side === "YES" ? r.hit_l10 : 1 - r.hit_l10)}${r.notes ? `<br><span class="leg-note">${esc(r.notes)}</span>` : ""}</div></div>
            <div class="leg-win"><b>${pct(l.p)}</b><span>to win</span></div>
            <div class="leg-acts"><button type="button" class="legbtn ${locked ? "on" : ""}" data-lock="${i}|${esc(l.id)}" title="${locked ? "Unlock" : "Keep this leg"}" aria-label="${locked ? "Unlock" : "Keep"} ${esc(r.player)}">📌</button>
              <button type="button" class="legbtn" data-ex="${i}|${esc(l.id)}" title="Swap this leg out" aria-label="Swap out ${esc(r.player)}">✕</button>
              <a href="${esc(r.url)}" target="_blank" rel="noopener" title="Open on ${venueName(r.venue)}">↗</a></div>
          </li>`; }).join("")}</ol>
        <div class="p-foot">${trackBtn(p, i)}<button type="button" class="legbtn" data-copy="${i}">Copy legs</button></div>
      </article>`).join("");
  }

  $("#pb-form").addEventListener("submit", (e) => { e.preventDefault(); runBuilder(); });
  $("#pb-out").addEventListener("click", (e) => {
    const t = e.target.closest("button"); if (!t) return;
    const find = (v) => { const [i, id] = v.split(/\|(.*)/s); return pbResults[+i]?.legs.find((l) => l.id === id); };
    if (t.dataset.lock) { const l = find(t.dataset.lock); if (l) { pbLocked.has(l.id) ? pbLocked.delete(l.id) : pbLocked.set(l.id, l.r); pbExcluded.delete(l.id); runBuilder(); } }
    if (t.dataset.ex) { const l = find(t.dataset.ex); if (l) { pbExcluded.set(l.id, l.r); pbLocked.delete(l.id); runBuilder(); } }
    if (t.dataset.track) {
      const p = pbResults[+t.dataset.track];
      if (isTracked(p)) untrack(parlayId(p.legs.map((l) => l.r))); else track(p, stakeVal());
      renderResults(pbResults, pbMeta);
      return;
    }
    if (t.dataset.copy) {
      const p = pbResults[+t.dataset.copy];
      const text = p.legs.map((l) => `${l.r.player} ${pickText(l.r)} (${l.r.side} @ ${Math.round(l.r.cost * 100)}¢, ${venueName(l.r.venue)})`).join("\n")
        + `\nPays ${p.payout.toFixed(2)}x · win chance ${(100 * p.pHit).toFixed(1)}%`;
      navigator.clipboard?.writeText(text).then(() => { t.textContent = "Copied ✓"; setTimeout(() => (t.textContent = "Copy legs"), 1500); },
        () => { t.textContent = "Copy failed"; });
    }
  });

  // ---------------------------------------------------------------- tracked parlays (saved in this browser)
  const TRACK_KEY = "propedge-tracked-parlays-v1";
  const loadTracked = () => { try { return JSON.parse(localStorage.getItem(TRACK_KEY)) || []; } catch { return []; } };
  const saveTracked = (arr) => localStorage.setItem(TRACK_KEY, JSON.stringify(arr));
  const parlayId = (rows) => rows.map(legId).sort().join("~");
  const isTracked = (p) => loadTracked().some((t) => t.id === parlayId(p.legs.map((l) => l.r)));
  function trackBtn(p, i) {
    const on = isTracked(p);
    return `<button type="button" class="btn track ${on ? "on" : ""}" data-track="${i}">${on ? "Tracking ✓" : "Track this parlay"}</button>
      ${on ? `<span class="note">Saved. Results show on <a href="#parlays" data-goto="parlays">Parlay history</a> after the games.</span>` : ""}`;
  }
  function track(p, stake) {
    const arr = loadTracked();
    arr.push({
      id: parlayId(p.legs.map((l) => l.r)), tracked_at: new Date().toISOString(), stake,
      payout: p.payout, p_hit: p.pHit, implied: p.implied, status: "pending", payout_settled: null,
      legs: p.legs.map((l) => ({ league: l.r.league, player: l.r.player, player_id: l.r.player_id, stat: l.r.stat,
        line: l.r.line, side: l.r.side, venue: l.r.venue, cost: l.r.cost, p_adj: l.p, date: l.r.date,
        start_time: l.r.start_time, game: l.r.game, team: l.r.team, opp: l.r.opp, url: l.r.url, status: "pending", actual: null })),
    });
    saveTracked(arr);
  }
  const untrack = (id) => saveTracked(loadTracked().filter((t) => t.id !== id));
  document.addEventListener("click", (e) => { const a = e.target.closest("[data-goto]"); if (a) { e.preventDefault(); showTab(a.dataset.goto); } });

  // Grade tracked parlays against the published results archive (mirrors propedge/history.py rules).
  function gradeTracked(results) {
    const arr = loadTracked();
    let changed = false;
    for (const p of arr) {
      if (p.status !== "pending") continue;
      for (const l of p.legs) {
        if (l.status !== "pending") continue;
        const e = results?.[`${l.league}|${l.player_id}|${l.date}`];
        if (!e || e.status === "pending") continue;
        if (e.status === "void" || !(l.stat in (e.s || {}))) l.status = "void";
        else { l.actual = e.s[l.stat]; l.status = (l.actual > l.line) === (l.side === "YES") ? "win" : "loss"; }
        changed = true;
      }
      const st = p.legs.map((l) => l.status);
      if (st.includes("loss")) p.status = "loss";
      else if (st.includes("pending")) continue;
      else if (st.every((x) => x === "void")) p.status = "void";
      else { p.status = "win"; p.payout_settled = p.legs.filter((l) => l.status === "win").reduce((a, l) => a / l.cost, 1); }
      p.graded_at = new Date().toISOString(); changed = true;
    }
    if (changed) saveTracked(arr);
    return arr;
  }

  const parlayProfit = (p) => (p.status === "win" ? p.stake * (p.payout_settled - 1) : p.status === "loss" ? -p.stake : p.status === "void" ? 0 : null);
  const BUCKETS = [[1, 2, "Under 2x"], [2, 3, "2x–3x"], [3, 5, "3x–5x"], [5, 10, "5x–10x"], [10, 25, "10x–25x"], [25, Infinity, "25x and up"]];
  function trackedSummary(list) {
    const done = list.filter((p) => p.status === "win" || p.status === "loss");
    const wins = done.filter((p) => p.status === "win").length;
    const staked = done.reduce((a, p) => a + p.stake, 0), profit = done.reduce((a, p) => a + parlayProfit(p), 0);
    return { n: list.length, graded: done.length, wins, losses: done.length - wins,
      voids: list.filter((p) => p.status === "void").length, pending: list.filter((p) => p.status === "pending").length,
      win_rate: done.length ? wins / done.length : null,
      expected_win_rate: done.length ? done.reduce((a, p) => a + p.p_hit, 0) / done.length : null,
      implied: done.length ? done.reduce((a, p) => a + p.implied, 0) / done.length : null,
      profit, roi: staked ? profit / staked : null };
  }

  function renderTracked(results) {
    const list = gradeTracked(results).slice().sort((a, b) => b.tracked_at.localeCompare(a.tracked_at));
    const s = trackedSummary(list);
    const has = list.length > 0;
    ["#pr-targets-h", "#pr-targets-wrap", "#pr-list-h"].forEach((id) => ($(id).hidden = !has));
    if (!has) {
      $("#pr-tiles").innerHTML = `<div class="empty">No tracked parlays yet. Build one in the <a href="#parlay" data-goto="parlay">Parlay builder</a> and press <b>Track this parlay</b>.</div>`;
      $("#pr-targets").innerHTML = ""; $("#pr-list").innerHTML = ""; return;
    }
    $("#pr-tiles").innerHTML = [
      tile("Record", `${s.wins}–${s.losses}${s.voids ? ` <span class="muted">(${s.voids} void)</span>` : ""}`, `${s.pending} pending · ${s.n} tracked`),
      tile("Win rate", s.win_rate == null ? "–" : pct(s.win_rate), s.expected_win_rate == null ? "after the first results" : `model expected ${pct(s.expected_win_rate)} · market ${pct(s.implied)}`),
      tile("Profit", `<span class="${s.profit > 0 ? "pos" : s.profit < 0 ? "neg" : ""}">${money(s.graded ? s.profit : null)}</span>`, s.graded ? `at your stakes, ${s.graded} graded` : "nothing graded yet"),
      tile("ROI", s.roi == null ? "–" : `<span class="${s.roi > 0 ? "pos" : "neg"}">${s.roi > 0 ? "+" : ""}${(100 * s.roi).toFixed(1)}%</span>`, "profit ÷ amount staked"),
    ].join("");
    const rows = BUCKETS.map(([lo, hi, name]) => [name, trackedSummary(list.filter((p) => p.payout >= lo && p.payout < hi))]).filter(([, b]) => b.n);
    $("#pr-targets").innerHTML = `<thead><tr><th>Payout</th><th class="num">Tracked</th><th class="num">Record</th><th class="num">Win rate</th><th class="num">Model expected</th><th class="num">Market implied</th><th class="num">Profit</th><th class="num">ROI</th></tr></thead><tbody>${
      rows.map(([name, b]) => `<tr><td><b>${name}</b></td><td class="num">${b.n}</td><td class="num">${b.wins}–${b.losses}${b.pending ? ` <span class="muted">(${b.pending} pending)</span>` : ""}</td>
        <td class="num">${b.win_rate == null ? "–" : pct(b.win_rate)}</td><td class="num">${b.expected_win_rate == null ? "–" : pct(b.expected_win_rate)}</td>
        <td class="num">${b.implied == null ? "–" : pct(b.implied)}</td>
        <td class="num ${b.profit > 0 ? "pos" : b.profit < 0 ? "neg" : ""}">${b.graded ? money(b.profit) : "–"}</td><td class="num">${b.roi == null ? "–" : `${b.roi > 0 ? "+" : ""}${(100 * b.roi).toFixed(1)}%`}</td></tr>`).join("")}</tbody>`;
    $("#pr-list").innerHTML = list.map((p) => {
      const prof = parlayProfit(p);
      const tracked = new Date(p.tracked_at).toLocaleDateString(undefined, { month: "numeric", day: "numeric" });
      return `<details class="prl"><summary>${stBadge(p.status)} <span>Tracked ${tracked}</span> <span><b>${(p.payout_settled || p.payout).toFixed(2)}x</b> · ${p.legs.length} legs · $${p.stake} stake</span>
        <span class="muted">win chance ${pct(p.p_hit)}</span> <span class="${prof > 0 ? "pos" : prof < 0 ? "neg" : ""}">${money(prof)}</span>
        <button type="button" class="legbtn rm" data-untrack="${esc(p.id)}" title="Stop tracking">Remove</button></summary>
        <div class="table-wrap"><table class="mini"><thead><tr><th>Leg</th><th>Game</th><th class="num">Price</th><th class="num">Result</th><th>Status</th></tr></thead><tbody>${
          p.legs.map((l) => `<tr><td>${legText(l)}</td><td>${l.league.toUpperCase()} ${dshort(l.date)} ${esc(l.team && l.opp ? `${l.team} vs ${l.opp}` : l.game || "")}</td><td class="num">${l.side} ${cents(l.cost)}</td>
            <td class="num">${l.actual == null ? "–" : fmtN(l.actual)}</td><td>${stBadge(l.status)}</td></tr>`).join("")}</tbody></table></div></details>`;
    }).join("");
  }
  $("#pr-list").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-untrack]"); if (!b) return;
    e.preventDefault();
    if (confirm("Stop tracking this parlay? It will be removed from your history.")) { untrack(b.dataset.untrack); renderTracked(state.results); }
  });

  // ---------------------------------------------------------------- history tabs
  const ST = { win: "✓ Won", loss: "✗ Lost", void: "– Void", pending: "… Pending" };
  const stBadge = (st) => `<span class="st ${st}"><i></i>${ST[st] || st}</span>`;
  const money = (x) => (x == null ? "–" : `${x < 0 ? "−" : x > 0 ? "+" : ""}$${Math.abs(x).toFixed(2)}`);
  const pickProfit = (p, stake) => (p.status === "win" ? stake * (1 - p.cost) / p.cost : p.status === "loss" ? -stake : p.status === "void" ? 0 : null);
  const legText = (l) => `${esc(l.player)} ${l.side === "YES" ? "OVER" : "UNDER"} ${fmtN(l.line)} ${esc(label(l.league, l.stat))}`;

  function sumTiles(s, what) {
    if (!s || !s.n) return "";
    const rec = `${s.wins}–${s.losses}${s.voids ? ` <span class="muted">(${s.voids} void)</span>` : ""}`;
    return [
      tile("Record", rec, `${s.pending} pending · ${s.n} ${what} logged`),
      tile("Win rate", s.win_rate == null ? "–" : pct(s.win_rate), s.expected_win_rate == null ? "after the first results" : `model expected ${pct(s.expected_win_rate)}`),
      tile(`Profit ($10 each)`, `<span class="${s.profit > 0 ? "pos" : s.profit < 0 ? "neg" : ""}">${money(s.profit)}</span>`, s.graded ? `on ${s.graded} graded` : "nothing graded yet"),
      tile("ROI", s.roi == null ? "–" : `<span class="${s.roi > 0 ? "pos" : "neg"}">${s.roi > 0 ? "+" : ""}${(100 * s.roi).toFixed(1)}%</span>`, "profit ÷ amount staked"),
    ].join("");
  }

  function renderHistory(h) {
    const stake = h.stake || 10;
    const started = new Date(h.started).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
    // ---- picks
    const ps = h.summary.picks;
    $("#ph-sub").textContent = `How every MONEY MAKERS pick did, at the price shown when it first appeared. Tracking since ${started}. Picks are graded from ESPN box scores a few hours after each game; a player who doesn't play voids the pick.`;
    $("#ph-tiles").innerHTML = sumTiles(ps, "picks") || `<div class="empty">No picks logged yet. They appear here the first time they show up on MONEY MAKERS.</div>`;
    const picks = h.picks.slice().sort((a, b) => (b.date || "").localeCompare(a.date || "") || (b.logged_at || "").localeCompare(a.logged_at || ""));
    $("#ph-table").innerHTML = picks.length ? `<thead><tr><th>Game date</th><th>Pick</th><th>Venue</th><th class="num">Price</th><th class="num">Win chance</th><th class="num">Result</th><th>Status</th><th class="num">P/L ($10)</th></tr></thead><tbody>${
      picks.map((p) => `<tr><td>${dshort(p.date)}</td><td>${legText(p)}<br><span class="muted">${p.league.toUpperCase()} · ${esc(p.game || "")}</span></td>
        <td>${venueName(p.venue)}</td><td class="num">${p.side} ${cents(p.cost)}</td><td class="num">${pct(p.p_adj)}</td>
        <td class="num">${p.actual == null ? "–" : fmtN(p.actual)}</td><td>${stBadge(p.status)}</td>
        <td class="num ${pickProfit(p, stake) > 0 ? "pos" : pickProfit(p, stake) < 0 ? "neg" : ""}">${money(pickProfit(p, stake))}</td></tr>`).join("")}</tbody>` : "";
    // cumulative profit chart (graded picks, in game-date order)
    const graded = h.picks.filter((p) => p.status === "win" || p.status === "loss")
      .sort((a, b) => (a.date || "").localeCompare(b.date || "") || (a.graded_at || "").localeCompare(b.graded_at || ""));
    $("#ph-chart-wrap").hidden = graded.length < 2;
    if (graded.length >= 2) { W = Math.max(300, Math.min(1200, Math.round($("#ph-chart").clientWidth || 640))); $("#ph-chart").innerHTML = profitChart(graded, stake); bindTips(); }

  }

  function profitChart(graded, stake) {
    let cum = 0;
    const pts = [{ x: 0, y: 0 }].concat(graded.map((p, i) => ({ x: i + 1, y: (cum += pickProfit(p, stake)), p })));
    const ys = pts.map((d) => d.y), lo = Math.min(0, ...ys), hi = Math.max(0, ...ys);
    const iw = W - M.l - M.r, ih = H - M.t - M.b;
    const span = hi - lo || 1;
    const t = niceTicks(span);
    const stepT = t[1] || span;
    const yLo = Math.floor(lo / stepT) * stepT, yHi = Math.ceil(hi / stepT) * stepT || stepT;
    const x = (i) => M.l + (i / (pts.length - 1)) * iw, y = (v) => M.t + ih - ((v - yLo) / (yHi - yLo)) * ih;
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Cumulative profit by pick">`;
    for (let v = yLo; v <= yHi + 1e-9; v += stepT) s += `<line class="grid" x1="${M.l}" x2="${W - M.r}" y1="${y(v)}" y2="${y(v)}"/><text x="${M.l - 6}" y="${y(v) + 4}" text-anchor="end">${v < 0 ? "−" : ""}$${Math.abs(v).toFixed(0)}</text>`;
    s += `<line class="zero" x1="${M.l}" x2="${W - M.r}" y1="${y(0)}" y2="${y(0)}"/>`;
    s += `<path class="pl-line" d="${pts.map((d, i) => `${i ? "L" : "M"}${x(d.x)},${y(d.y)}`).join(" ")}"/>`;
    const colW = iw / (pts.length - 1);
    pts.slice(1).forEach((d) => {
      const tip = `${dshort(d.p.date)} ${d.p.player} ${d.p.side === "YES" ? "over" : "under"} ${fmtN(d.p.line)}: ${ST[d.p.status]} · total ${money(d.y)}`;
      s += `<g class="col" data-tip="${esc(tip)}"><rect class="hit" x="${x(d.x) - colW / 2}" y="${M.t}" width="${colW}" height="${ih}"></rect>${pts.length <= 60 ? `<circle class="pl-dot bar" cx="${x(d.x)}" cy="${y(d.y)}" r="4"></circle>` : ""}</g>`;
    });
    const last = pts[pts.length - 1];
    s += `<text class="line-label" x="${x(last.x)}" y="${y(last.y) - 10}" text-anchor="end">${money(last.y)}</text>`;
    s += `<text x="${M.l}" y="${H - 8}">first pick</text><text x="${W - M.r}" y="${H - 8}" text-anchor="end">pick ${graded.length}</text>`;
    return s + "</svg>";
  }

  // ---------------------------------------------------------------- model check tab
  function renderCheck(c) {
    const box = $("#mc-body");
    if (!c || !c.n) {
      box.innerHTML = `<div class="empty">No graded markets yet. Markets are graded a few hours after their games end, so the first
        numbers appear after tonight's games. The check gets meaningful after a few thousand markets (about a week).</div>`;
      return;
    }
    const sc = c.scores, names = [["market", "Closing market price"], ["simulation", "Simulation"], ["stat_model", "Stat model"], ["blend_default", "Model pulled halfway to market"]];
    const best = Math.min(...names.map(([k]) => sc[k].log_loss));
    const eb = c.edge_bets;
    box.innerHTML = `<div class="out">
        ${tile("Graded markets", c.n.toLocaleString(), "with a two-sided closing price")}
        ${tile("Trust in the model", c.trust.toFixed(2), c.n >= 1000 ? `fitted from the data (best ${c.trust_fitted.toFixed(2)})` : `default until 1,000 markets are graded (best so far ${c.trust_fitted == null ? "–" : c.trust_fitted.toFixed(2)})`)}
        ${eb ? tile("Betting the 3¢+ edges", `<span class="${eb.roi > 0 ? "pos" : "neg"}">${eb.roi > 0 ? "+" : ""}${(100 * eb.roi).toFixed(1)}%</span>`, `ROI on ${eb.n.toLocaleString()} bets at the closing price · won ${pct(eb.win_rate)}`) : ""}
      </div>
      <h3 class="sec-h">Who predicted better? (lower is better)</h3>
      <div class="table-wrap"><table class="mini"><thead><tr><th>Forecaster</th><th class="num">Brier score</th><th class="num">Log loss</th></tr></thead><tbody>${
        names.map(([k, n]) => `<tr><td>${sc[k].log_loss === best ? "<b>" + n + "</b>" : n}</td><td class="num">${sc[k].brier.toFixed(4)}</td><td class="num">${sc[k].log_loss.toFixed(4)}</td></tr>`).join("")}</tbody></table></div>
      <p class="muted small">"Trust" is how far the site's win chances move from the market price toward the model: 0 means copy
        the market, 1 means use the model as is. It's re-fitted from these results on every update.</p>
      <h3 class="sec-h">Calibration: when the simulation said X%, how often did the over hit?</h3>
      <div class="table-wrap"><table class="mini"><thead><tr><th>Simulation said</th><th class="num">Avg simulation</th><th class="num">Avg market</th><th class="num">Actually hit</th><th class="num">Markets</th></tr></thead><tbody>${
        c.calibration.map(([b, s, m, y, n]) => `<tr><td>${Math.round((b - 0.05) * 100)}–${Math.round((b + 0.05) * 100)}%</td><td class="num">${pct(s)}</td><td class="num">${pct(m)}</td><td class="num">${pct(y)}</td><td class="num">${n.toLocaleString()}</td></tr>`).join("")}</tbody></table></div>
      <h3 class="sec-h">By league</h3>
      <div class="table-wrap"><table class="mini"><thead><tr><th>League</th><th class="num">Markets</th><th class="num">Market Brier</th><th class="num">Simulation Brier</th></tr></thead><tbody>${
        Object.entries(c.by_league).map(([lg, v]) => `<tr><td>${lg.toUpperCase()}</td><td class="num">${v.n.toLocaleString()}</td><td class="num">${v.market.brier.toFixed(4)}</td><td class="num ${v.simulation.brier <= v.market.brier ? "pos" : ""}">${v.simulation.brier.toFixed(4)}</td></tr>`).join("")}</tbody></table></div>`;
  }

  let historyLoaded = false;
  function loadHistory() {
    renderTracked(state.results);   // show tracked parlays right away; grade once results arrive
    if (historyLoaded) return; historyLoaded = true;
    fetch("data/history.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).then((h) => {
      if (!h) { $("#ph-tiles").innerHTML = `<div class="empty">No history yet. It starts with the next update.</div>`; return; }
      state.results = h.results || {};
      renderHistory(h);
      renderCheck(h.model_check);
      renderTracked(state.results);
    }).catch(() => { historyLoaded = false; });
  }

  // ---------------------------------------------------------------- live Polymarket prices
  // Polymarket's API allows browser requests, so its rows can be re-priced live; Kalshi's doesn't,
  // so Kalshi rows keep the prices from the last site update.
  let liveBusy = false, liveTimer = null;
  function repriceRow(r, bid, ask, rate) {
    r.yes_bid = bid > 0 ? bid : null;
    r.yes_ask = ask > 0 && ask < 1 ? ask : null;
    const fee = (c) => rate * c * (1 - c), p = r.p_over, opts = [];
    if (r.yes_ask != null) opts.push(["YES", r.yes_ask + fee(r.yes_ask), p]);
    if (r.yes_bid != null) opts.push(["NO", 1 - r.yes_bid + fee(1 - r.yes_bid), 1 - p]);
    if (!opts.length) { r.edge = -1; return; }
    const [side, cost, prob] = opts.reduce((a, b) => (b[2] - b[1] > a[2] - a[1] ? b : a));
    Object.assign(r, { side, cost, edge: prob - cost, kelly: cost < 1 ? Math.max(0, (prob - cost) / (1 - cost)) : 0 });
    // keep the "news?" flag in step with the new edge
    const fl = (r.flags || "").split(" ").filter((f) => f && f !== "news?");
    if (r.edge >= (state.meta?.news_edge ?? 0.15)) fl.push("news?");
    r.flags = fl.join(" ");
  }
  async function refreshLive() {
    if (liveBusy || document.hidden) return;
    const byId = new Map();
    for (const r of state.rows) if (r.venue === "polymarket" && r.market_id) (byId.get(r.market_id) || byId.set(r.market_id, []).get(r.market_id)).push(r);
    const ids = [...byId.keys()];
    if (!ids.length) return;
    liveBusy = true; $("#live-btn").disabled = true; $("#live-status").hidden = false; $("#live-status").textContent = "Refreshing Polymarket prices…";
    let n = 0;
    try {
      for (let i = 0; i < ids.length; i += 50) {
        const q = ids.slice(i, i + 50).map((id) => `id=${encodeURIComponent(id)}`).join("&");
        const res = await fetch(`https://gamma-api.polymarket.com/markets?${q}&limit=100`);
        if (!res.ok) continue;
        for (const m of await res.json()) {
          const rows = byId.get(String(m.id)); if (!rows) continue;
          const rate = m.feesEnabled === false ? 0 : (m.feeSchedule?.rate ?? 0.05);
          for (const r of rows) {
            if (m.closed || !m.active) { r.edge = -1; r.flags = ((r.flags || "") + " closed").trim(); continue; }
            repriceRow(r, +m.bestBid || 0, +m.bestAsk || 0, rate);
            r.live = true; n++;
          }
        }
      }
      $("#live-status").textContent = `Polymarket prices live as of ${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })} (${n.toLocaleString()} markets)`;
      render();
      if (!$("#tab-parlay").hidden && pbResults.length) runBuilder();
    } catch (e) {
      $("#live-status").textContent = "Couldn't reach Polymarket for live prices";
    } finally {
      liveBusy = false; $("#live-btn").disabled = false;
    }
  }
  $("#live-btn").addEventListener("click", refreshLive);
  function startLive() {
    if (!state.rows.some((r) => r.venue === "polymarket")) return;
    $("#live-btn").hidden = false;
    refreshLive();
    clearInterval(liveTimer);
    liveTimer = setInterval(refreshLive, 120000);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshLive(); });

  // ---------------------------------------------------------------- tooltips
  const tip = $("#tip");
  function bindTips() {
    $$(".plot .col").forEach((g) => {
      g.addEventListener("mousemove", (e) => {
        tip.textContent = g.dataset.tip; tip.hidden = false;
        const r = tip.getBoundingClientRect();
        let x = e.clientX + 12, yy = e.clientY - r.height - 10;
        if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 12;
        if (yy < 8) yy = e.clientY + 14;
        tip.style.left = `${x}px`; tip.style.top = `${yy}px`;
        $$(".bar", g).forEach((b) => b.classList.add("hl"));
      });
      g.addEventListener("mouseleave", () => { tip.hidden = true; $$(".bar", g).forEach((b) => b.classList.remove("hl")); });
      g.addEventListener("touchstart", (e) => {
        const t = e.touches[0]; tip.textContent = g.dataset.tip; tip.hidden = false;
        tip.style.left = `${Math.min(t.clientX, innerWidth - 220)}px`; tip.style.top = `${t.clientY - 44}px`;
      }, { passive: true });
    });
  }
})();
