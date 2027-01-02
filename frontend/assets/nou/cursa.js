// "Cursa": the matches the bot compares, as a race. The highest lambda leads.
// Without live matches: the time until the next one and what follows, as AlohaScan sends it.
// It only shows what app.js has read; it asks for nothing and sends nothing.
(() => {
  "use strict";
  const $ = id => document.getElementById(id), DAY = 864e5, MINUTE = 6e4;
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const show = (node, visible) => { if (node.hidden === visible) node.hidden = !visible; };
  const known = value => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));
  const element = (tag, className, content) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  };
  const count = (n, one, many) => n + (n === 1 ? " " + one : (n === 0 || (n % 100 > 0 && n % 100 < 20) ? " " : " de ") + many);
  const cents = value => (Math.round(value * 10) / 10).toLocaleString("ro-RO", { maximumFractionDigits: 1 }) + "¢";
  const zone = "Europe/Stockholm";
  const hour = time => new Date(time).toLocaleTimeString("ro-RO", { timeZone: zone, hour: "2-digit", minute: "2-digit" });
  const dayOf = time => new Date(time).toLocaleDateString("en-CA", { timeZone: zone });
  const GOLD = "255,190,50", DIM = "120,104,62";
  const paint = window.AlohaPupitru.race($("raceCanvas"));
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

  // The crest of a team, or its first letter. The picture is changed only when its address changes.
  function crest(className) { const node = element("i", "crest " + className); node.setAttribute("aria-hidden", "true"); return node; }
  function setCrest(node, side) {
    const logo = String(side && (side.logo || side.logo_url) || ""), name = String(side && side.name || side || "?"), key = logo + "|" + name;
    if (node.dataset.key === key) return;
    node.dataset.key = key; node.textContent = name.trim().slice(0, node.classList.contains("is-big") ? 3 : 1).toUpperCase(); node.classList.remove("has-logo");
    if (!/^https?:\/\//.test(logo)) return;
    const image = element("img");
    image.alt = ""; image.referrerPolicy = "no-referrer";
    image.addEventListener("load", () => { if (node.dataset.key === key) { node.replaceChildren(image); node.classList.add("has-logo"); } });
    image.src = logo;
  }
  // A very long word is written smaller instead of being cut.
  const name = side => element("strong", nameOf(side).split(/[\s-]+/).some(word => word.length > 12) ? "is-long" : "", nameOf(side));
  const nameOf = side => String(side && typeof side === "object" ? side.name || "?" : side || "?");

  window.AlohaTeam = { crest, setCrest, name };  // for pariuri.js

  let rules = { first: 15, last: 75 }, everything = false, choice = "", live = [], next = null, crew = [], stopped = false, openId = "", drawn = "";
  const lanes = new Map();
  const RUNNING = ["1H", "HT", "2H", "LIVE", "ET", "BT", "P", "INT", "SUSP"];

  // What a match says in the race. The bot checks everything again before it buys; this is the same order (entry_choice.py).
  function read(match) {
    const action = match.action && typeof match.action === "object" ? match.action : null, short = String(match.status_short || "").toUpperCase();
    const minute = known(match.elapsed_minute) ? Number(match.elapsed_minute) : null, score = match.score || {}, red = match.red_cards || {};
    const quote = match.market_quote || {}, price = quote.quoted && quote.source !== "stale" && known(quote.best_ask) ? Number(quote.best_ask) * 100 : null;
    const lambda = Number(match.lambda_total) || 0, limit = window.AlohaTrepte.limit(lambda), goals = Number(score.home || 0) + Number(score.away || 0);
    const why = goals > 0 ? "are gol" : Number(red.home || 0) + Number(red.away || 0) > 0 ? "cartonaș roșu" : match.eligibility_state === "goal_pending" ? "se verifică un gol" :
      minute === null ? "fără minut" : minute < rules.first ? "înainte de " + rules.first + "'" : minute >= rules.last ? "după " + rules.last + "'" :
      !lambda ? "fără λ" : price === null ? "fără preț" : limit !== null && price > limit + 1e-6 ? "așteaptă " + cents(limit) : "";
    return { id: String(match.source_match_id), match, action, price, why, minute, lambda, shots: action && Number(action.shots_on_target) || 0,
      time: short === "HT" ? "pauză" : minute === null ? "…" : minute + "'", score: (score.home || 0) + "–" + (score.away || 0) };
  }
  const tenth = value => Math.round(value * 10 + 1e-9);
  const ahead = (a, b) => tenth(b.lambda) - tenth(a.lambda) || b.shots - a.shots || (a.minute === null ? 999 : a.minute) - (b.minute === null ? 999 : b.minute) || b.lambda - a.lambda || Number(a.id) - Number(b.id);
  const LANES = 8;  // the first ones; the others stay under a button

  function facts(item) {
    const action = item.action, parts = !action ? ["fără statistici live"] : [[action.shots_on_target, "șut pe poartă", "șuturi pe poartă"], [action.other_shots, "alt șut", "alte șuturi"], [action.corners, "cornier", "cornere"]].filter(([n]) => Number(n) > 0).map(([n, one, many]) => count(Number(n), one, many));
    return parts.join(" · ") || "încă niciun șut și niciun cornier";
  }
  const about = item => [item.lambda ? "λ " + item.lambda.toLocaleString("ro-RO", { minimumFractionDigits: 1, maximumFractionDigits: 2 }) : "", String(item.match.competition || "")].filter(Boolean).join(" · ");

  function makeLane(id) {
    const root = element("button", "lane"), minute = element("span", "lane-minute"), names = element("span", "lane-names"), home = element("span"), away = element("span");
    const homeCrest = crest(""), awayCrest = crest(""), price = element("b", "lane-price"), track = element("span", "lane-track"), knob = element("b", "lane-knob"), why = element("small", "lane-why"), more = element("span", "lane-more");
    root.type = "button"; names.append(homeCrest, home, element("i", "lane-dash", "–"), awayCrest, away); track.append(knob);
    root.append(minute, names, price, track, why, more);
    root.addEventListener("click", () => { openId = openId === id ? "" : id; draw(); });
    return { root, minute, home, away, homeCrest, awayCrest, price, knob, why, more };
  }
  function drawLane(view, item, next) {
    const { match } = item;
    view.root.classList.toggle("is-out", Boolean(item.why));
    put(view.minute, item.time); view.minute.classList.toggle("is-word", item.time.length > 3);
    put(view.home, nameOf(match.home)); put(view.away, nameOf(match.away)); setCrest(view.homeCrest, match.home); setCrest(view.awayCrest, match.away);
    put(view.price, item.price === null ? "—" : cents(item.price)); put(view.why, item.why || (next ? "urmează" : "")); view.why.classList.toggle("is-next", !item.why && next);
    put(view.knob, item.lambda ? item.lambda.toLocaleString("ro-RO", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : "–");
    const place = "calc(18px + (100% - 36px) * " + (item.lambda ? Math.min(1, Math.max(0.12, (item.lambda - 1) / 3.5)) : 0).toFixed(3) + ")";
    if (view.knob.style.left !== place) view.knob.style.left = place;
    const open = openId === item.id;
    view.root.setAttribute("aria-expanded", String(open)); show(view.more, open);
    if (open) put(view.more, facts(item) + "\n" + [item.score, about(item)].join(" · "));
  }

  function drawLive() {
    const items = live.map(read).sort(ahead), fit = items.filter(item => !item.why);
    // The next one to be bought is what the bot itself says, when it says it.
    const next = fit.some(item => item.id === choice) ? choice : fit.length ? fit[0].id : "";
    const lead = items[0], others = items.slice(1), rest = everything ? others : others.slice(0, LANES - 1);
    show($("raceMore"), others.length > rest.length || (everything && others.length >= LANES));
    put($("raceMore"), everything ? "arată mai puține" : "încă " + (others.length - rest.length));
    put($("raceCount"), items.length === 1 ? "un meci live" : count(items.length, "meci", "meciuri") + (fit.length === 0 ? ", niciunul de cumpărat" : fit.length === 1 ? ", unul poate fi cumpărat" : ", " + fit.length + " pot fi cumpărate"));
    setCrest($("leadHomeCrest"), lead.match.home); setCrest($("leadAwayCrest"), lead.match.away);
    put($("leadHome"), nameOf(lead.match.home)); put($("leadAway"), nameOf(lead.match.away));
    put($("leadMinute"), lead.time === "pauză" ? "pauză" : lead.minute === null ? "live" : "minutul " + lead.minute); put($("leadScore"), lead.score);
    put($("leadPrice"), lead.price === null ? "fără preț" : cents(lead.price) + " acum");
    $("raceLead").classList.toggle("is-out", Boolean(lead.why));
    put($("leadSays"), lead.why ? lead.why.charAt(0).toUpperCase() + lead.why.slice(1) : lead.id === next ? "Urmează să fie cumpărat" : "Poate fi cumpărat");
    put($("leadFacts"), facts(lead)); put($("leadAbout"), about(lead));

    const root = $("raceLanes"), before = new Map(Array.from(lanes, ([id, view]) => [id, view.root.isConnected ? view.root.offsetTop : null]));
    Array.from(lanes.keys()).forEach(id => { if (!rest.some(item => item.id === id)) { lanes.get(id).root.remove(); lanes.delete(id); } });
    rest.forEach((item, index) => {
      if (!lanes.has(item.id)) lanes.set(item.id, makeLane(item.id));
      const view = lanes.get(item.id); drawLane(view, item, item.id === next);
      if (root.children[index] !== view.root) root.insertBefore(view.root, root.children[index] || null);
    });
    show($("raceHint"), rest.length > 0);
    // A match that passes another slides to its new place.
    if (!calm.matches) rest.forEach(item => {
      const node = lanes.get(item.id).root, from = before.get(item.id), by = known(from) ? from - node.offsetTop : 0;
      if (!by) return;
      node.style.transition = "none"; node.style.transform = "translateY(" + by + "px)"; node.getBoundingClientRect();
      node.style.transition = ""; node.style.transform = "";
    });
    const key = JSON.stringify([items.map(item => [item.id, item.minute, item.lambda, item.why, item.price]), openId, everything, next, $("race").clientWidth]);
    const rgb = item => item.why ? DIM : GOLD;
    paint({
      rings: [{ node: $("leadRing"), part: (lead.minute || 0) / 90, rgb: rgb(lead), marks: 60, size: 13, key: 1 }].concat(...rest.map((item, i) => {
        const view = lanes.get(item.id);
        return [{ node: view.minute, part: (item.minute || 0) / 90, rgb: rgb(item), marks: 30, size: 5, key: 10 + i * 3 }, { node: view.knob, rgb: rgb(item), size: 6, key: 11 + i * 3 }];
      })),
      threads: rest.map((item, i) => { const view = lanes.get(item.id); return { from: view.minute, to: view.knob, lines: Math.round(2 + 4 * Math.min(5, item.lambda)), rgb: rgb(item), key: 100 + i * 40 }; }),
    }, key !== drawn && drawn ? 650 : 0);
    drawn = key;
  }

  function left(time) {
    const minutes = Math.max(1, Math.ceil(time / MINUTE)), hours = Math.floor(minutes / 60);
    return hours >= 24 ? count(Math.floor(hours / 24), "zi", "zile") + (hours % 24 ? " " + hours % 24 + " h" : "") : hours ? hours + " h " + String(minutes % 60).padStart(2, "0") : minutes + " min";
  }
  // What is known of a match before its start: lambda, the most the bot pays for it, the competition.
  const most = item => window.AlohaTrepte.limit(item.lambda_total);
  const lambdaOf = item => known(item.lambda_total) && Number(item.lambda_total) > 0 ? "λ " + Number(item.lambda_total).toLocaleString("ro-RO", { minimumFractionDigits: 1, maximumFractionDigits: 2 }) : "fără λ";
  const strongest = (a, b) => (Number(b.lambda_total) || 0) - (Number(a.lambda_total) || 0) || Number(a.id) - Number(b.id);
  function facts1(item, league) {
    const node = element("p", "duel-facts"), limit = most(item);
    node.append(element("b", "", lambdaOf(item)));
    if (limit !== null) node.append(" · cel mult ", element("em", "", cents(limit)));
    if (league && item.competition) node.append(" · " + item.competition);
    return node;
  }
  // Next to the clock: the match that begins first; of several at the same hour, the one with the highest lambda.
  let shownFirst = "", shownBots = "", shownHours = "";
  function drawFirst(list, item) {
    const same = item ? list.filter(other => other.kickoff_utc === item.kickoff_utc).sort(strongest) : [], best = same[0];
    show($("clockMatch"), Boolean(best)); $("clockBox").classList.toggle("is-alone", !best);
    const key = JSON.stringify(best ? [best.id, best.home, best.away, best.lambda_total, most(best), best.competition, same.length] : null);
    if (key === shownFirst) return;
    shownFirst = key;
    if (!best) { $("clockMatch").replaceChildren(); return; }
    const sides = [best.home, best.away].map(side => { const row = element("span", "clock-side"), sign = crest("is-mid"); setCrest(sign, side); row.append(sign, name(side)); return row; });
    $("clockMatch").replaceChildren(...sides, facts1(best, false), element("small", "", [best.competition, same.length > 1 ? "încă " + (same.length - 1) + " la aceeași oră" : ""].filter(Boolean).join(" · ")));
  }
  // When each bot begins. On STOP no program begins by itself, so the page says it.
  function drawBots() {
    const begins = bot => bot.bet ? "are pariu" : !bot.enabled ? "oprit" : bot.problem ? bot.note : bot.program && bot.program.from ? bot.program.from + "–" + (bot.program.to || "…") : stopped ? "pregătit" : "pornit";
    const key = JSON.stringify([stopped, crew.map(bot => [bot.name, begins(bot)])]);
    show($("waitBots"), crew.length > 0); show($("waitStop"), stopped && crew.some(bot => bot.enabled));
    if (key === shownBots) return;
    shownBots = key;
    $("waitBots").replaceChildren(...crew.map(bot => { const node = element("span", bot.enabled ? "" : "is-off"); node.append(element("small", "", bot.name), element("b", "", begins(bot))); return node; }));
  }
  // How many matches begin in each hour of the first day; a tap goes to that hour in the list.
  function drawHours(own) {
    const byHour = new Map();
    own.forEach(item => { const at = Number(hour(Date.parse(item.kickoff_utc)).slice(0, 2)); byHour.set(at, (byHour.get(at) || 0) + 1); });
    const hours = Array.from(byHour.keys()), from = Math.min(...hours), to = Math.max(...hours), top = Math.max(...byHour.values());
    show($("dayHours"), hours.length > 1); show($("daySays"), hours.length > 1);
    const key = JSON.stringify([...byHour]);
    if (key === shownHours) return;
    shownHours = key;
    const nodes = [];
    for (let at = from; hours.length > 1 && at <= to; at++) {
      const n = byHour.get(at) || 0, node = element("button", n ? "" : "is-empty"), bar = element("i");
      node.type = "button"; node.disabled = !n; node.setAttribute("aria-label", "ora " + at + ": " + count(n, "meci", "meciuri"));
      bar.style.height = (n ? 6 + Math.round(46 * n / top) : 2) + "px";
      node.append(element("b", "", n ? String(n) : ""), bar, element("span", "", String(at).padStart(2, "0")));
      node.addEventListener("click", () => {
        const slot = $("raceNext").querySelector('[data-hour="' + at + '"]');
        if (!slot) return;
        const main = document.querySelector("main"), own = main.scrollHeight > main.clientHeight + 1 && getComputedStyle(main).position === "fixed";
        const by = slot.getBoundingClientRect().top - (own ? main.getBoundingClientRect().top : 57) - 12, behavior = calm.matches ? "auto" : "smooth";
        (own ? main : window).scrollBy({ top: by, behavior });
      });
      nodes.push(node);
    }
    $("dayHours").replaceChildren(...nodes);
  }
  let shownNext = "";
  function drawNext(racing) {
    const now = Date.now(), list = (next || []).filter(item => Date.parse(item.kickoff_utc) > now - 30 * MINUTE), ahead1 = list.find(item => Date.parse(item.kickoff_utc) > now);
    const days = new Map();
    list.forEach(item => { const day = dayOf(Date.parse(item.kickoff_utc)); days.set(day, (days.get(day) || []).concat(item)); });
    const order = Array.from(days.keys()), today = dayOf(now), tomorrow = dayOf(now + DAY);
    const title = day => day === today ? "Azi" : day === tomorrow ? "Mâine" : new Date(day + "T12:00:00Z").toLocaleDateString("ro-RO", { weekday: "long", timeZone: "UTC" }).replace(/^./, letter => letter.toUpperCase());

    show($("raceClock"), !racing);
    if (!racing) {
      const began = !ahead1 && list[0], time = ahead1 ? Date.parse(ahead1.kickoff_utc) - now : 0;
      put($("raceCount"), "niciun meci live");
      put($("clockTop"), next === null ? "" : ahead1 ? "începe peste" : began ? "a început" : "");
      put($("clockTime"), next === null ? "Se citește" : ahead1 ? left(time) : began ? hour(Date.parse(began.kickoff_utc)) : "Liber");
      put($("clockUnder"), next === null ? "lista de la AlohaScan" : ahead1 ? (dayOf(Date.parse(ahead1.kickoff_utc)) === today ? "" : title(dayOf(Date.parse(ahead1.kickoff_utc))).toLowerCase() + " ") + "la " + hour(Date.parse(ahead1.kickoff_utc)) :
        began ? "intră în cursă la minutul " + rules.first : "niciun meci în Alese");
      drawFirst(list, ahead1 || began); drawBots(); drawHours(days.get(order[0]) || []);
      // The ring fills as the match comes closer, over the last 12 hours.
      paint({ rings: [{ node: $("clockRing"), part: ahead1 ? Math.max(0, 1 - time / (DAY / 2)) : began ? 1 : 0, rgb: list.length ? GOLD : DIM, marks: 60, size: 13, key: 5 }], threads: [] }, 0);
      drawn = "";
    }
    // While the race is on only the next three; otherwise every match of every day, with both teams.
    const first = order[0], shown = racing ? order.slice(0, 1) : order;
    const key = JSON.stringify([racing, rules, today, shown.map(day => days.get(day).map(item => [item.id, item.kickoff_utc, nameOf(item.home), nameOf(item.away), item.home.logo, item.away.logo, item.lambda_total, most(item), item.competition, Date.parse(item.kickoff_utc) <= now]))]);
    show($("raceNext"), list.length > 0);
    if (key === shownNext) return;
    shownNext = key;
    if (!list.length) { $("raceNext").replaceChildren(); return; }
    const nodes = [];
    shown.forEach(day => {
      const own = days.get(day);
      nodes.push(element("h3", "", racing ? "Urmează" + (first === today ? "" : " " + title(first).toLowerCase()) : title(day) + (own.length > 1 ? ": " + count(own.length, "meci", "meciuri") : "")));
      // One panel per hour; in it each team stands next to its own crest, home on the left, away on the right.
      const hours = new Map();
      (racing ? own.slice(0, 3) : own).forEach(item => { const at = Date.parse(item.kickoff_utc); hours.set(at, (hours.get(at) || []).concat(item)); });
      hours.forEach((group, at) => {
        group.sort(strongest);
        const panel = element("div", "slot"), top = element("div", "slot-top");
        top.append(element("b", "", hour(at)), element("span", "", at <= now ? "a început, intră la minutul " + rules.first : group.length > 1 ? count(group.length, "meci", "meciuri") : ""));
        if (day === first) panel.dataset.hour = String(Number(hour(at).slice(0, 2)));
        panel.append(top);
        group.forEach(item => {
          const row = element("div", "duel"), home = element("span", "duel-side is-home"), away = element("span", "duel-side"), homeCrest = crest("is-mid"), awayCrest = crest("is-mid");
          setCrest(homeCrest, item.home); setCrest(awayCrest, item.away);
          home.append(name(item.home), homeCrest); away.append(awayCrest, name(item.away));
          row.append(home, element("i", "", "–"), away, facts1(item, true)); panel.append(row);
        });
        nodes.push(panel);
      });
    });
    $("raceNext").replaceChildren(...nodes);
  }

  function draw() {
    const racing = live.length > 0;
    $("race").classList.toggle("is-racing", racing); $("race").parentNode.classList.toggle("has-live", racing);
    show($("raceLive"), racing);
    if (racing) { show($("raceClock"), false); drawNext(true); drawLive(); } else { lanes.forEach(view => view.root.remove()); lanes.clear(); openId = ""; drawNext(false); }
  }

  document.addEventListener("aloha:dashboard", event => {
    const data = event.detail || {}, settings = data.bot_settings || {}, all = Array.isArray(data.selected_matches) ? data.selected_matches : [];
    if (Number(settings.exclude_minute) > 0) rules = { first: Number(settings.min_minute) || 0, last: Number(settings.exclude_minute) || 90 };
    const runs = match => RUNNING.includes(String(match.status_short || "").toUpperCase());
    crew = Array.isArray(data.bots) ? data.bots : []; stopped = Boolean(data.bot) && data.bot.state !== "running";
    live = all.filter(runs); choice = String(data.next_choice || "");
    // A match sent to the bot before its start is still to come.
    const early = all.filter(match => !runs(match) && match.kickoff_utc).map(match => ({ id: String(match.source_match_id), home: match.home || {}, away: match.away || {}, kickoff_utc: match.kickoff_utc, lambda_total: match.lambda_total, competition: match.competition }));
    const sent = Array.isArray(data.upcoming) ? data.upcoming : null, ids = new Set(live.map(match => String(match.source_match_id)));
    next = sent === null && !early.length ? null : (sent || []).concat(early.filter(item => !(sent || []).some(other => other.id === item.id))).filter(item => !ids.has(item.id))
      .sort((a, b) => Date.parse(a.kickoff_utc) - Date.parse(b.kickoff_utc));
    draw();
  });
  $("raceMore").addEventListener("click", () => { everything = !everything; draw(); });
  window.setInterval(draw, 20000);
  window.addEventListener("resize", draw);
  window.addEventListener("hashchange", () => window.requestAnimationFrame(draw));
})();
