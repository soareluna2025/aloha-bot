// The bots of the new interface: their cards on the first tab, their money, stake and switch in the settings.
// Fed by app.js through "aloha:dashboard"; the only commands sent from here are about one bot:
// its switch, its stake and the money given to it or taken from it.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const show = (node, visible) => { if (node.hidden === visible) node.hidden = !visible; };
  const known = value => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));
  const two = value => Number(value).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const dollars = value => !known(value) ? "—" : (Number(value) <= -0.005 ? "−" : "") + two(Math.abs(Number(value))) + " $";
  const cents = value => known(value) ? Number(value).toLocaleString("ro-RO", { maximumFractionDigits: 1 }) + "¢" : "—";
  // What can be given or taken is never shown rounded up.
  const most = value => known(value) ? Math.max(0, Math.floor(Number(value) * 100 + 1e-6) / 100) : 0;
  const element = (tag, className, content) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  };
  const button = (className, content, press) => {
    const node = element("button", className, content);
    node.type = "button";
    node.addEventListener("click", press);
    return node;
  };

  let bots = [], split = {}, orders = [];
  const cards = new Map(), blocks = new Map(), rings = new Map(), sending = new Set();
  const fire = window.AlohaFire($("fire"), $("ring")), sold = window.AlohaSold;
  sold.share([]);

  let toastTimer = 0;
  function toast(message) {
    put($("toast"), message);
    $("toast").hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => { $("toast").hidden = true; }, 4200);
  }

  async function send(id, path, method, body, done) {
    if (sending.has(id)) return false;
    sending.add(id); draw();
    const control = new AbortController(), timer = window.setTimeout(() => control.abort(), 15000);
    try {
      const response = await fetch("/api/v1/bots/" + encodeURIComponent(id) + path, {
        method, credentials: "same-origin", cache: "no-store", signal: control.signal,
        headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(body),
      });
      const answer = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof answer.detail === "string" ? answer.detail : "Nu s-a putut salva.");
      if (Array.isArray(answer.bots)) bots = answer.bots;
      if (answer.split) split = answer.split;
      toast(done);
      return true;
    } catch (error) {
      toast(error && error.name === "AbortError" ? "Serverul nu a răspuns. Verifică suma înainte să încerci din nou." : error && error.name !== "TypeError" && error.message || "Fără conexiune.");
      return false;
    } finally {
      window.clearTimeout(timer);
      sending.delete(id); draw();
    }
  }

  function makeSwitch(id) {
    const node = button("sw", null, () => {
      const bot = bots.find(item => item.id === id);
      if (bot) send(id, "", "PUT", { enabled: !bot.enabled }, bot.name + (bot.enabled ? " este oprit." : " este pornit."));
    });
    node.setAttribute("role", "switch");
    node.append(element("i"));
    return node;
  }
  function drawSwitch(node, bot) {
    node.setAttribute("aria-checked", String(Boolean(bot.enabled)));
    node.setAttribute("aria-label", bot.name);
    node.disabled = sending.has(bot.id);
  }
  function head(id) {
    const root = element("div", "bot-head"), name = element("strong"), sum = element("span", "bot-sum"), power = makeSwitch(id);
    root.append(name, sum, power);
    return { root, name, sum, power };
  }

  // A team: its crest, or its first letters when there is none, as on the match cards.
  function team(side) {
    const label = side && typeof side === "object" ? side.name || "?" : String(side || "?");
    const box = element("div", "bot-team"), letters = element("i", "", label.trim().slice(0, 3).toUpperCase());
    box.append(letters, element("span", "", label));
    const logo = side && typeof side === "object" ? side.logo || side.logo_url : "";
    if (logo) {
      const crest = element("img");
      crest.alt = ""; crest.referrerPolicy = "no-referrer";
      crest.addEventListener("load", () => letters.replaceWith(crest), { once: true });
      crest.src = logo;
    }
    return box;
  }
  function minuteOf(match) {
    const short = String(match.status_short || "").toUpperCase();
    if (short === "HT" || short === "BT") return "Pauză";
    if (!known(match.elapsed_minute)) return "";
    return match.elapsed_minute + (Number(match.added_time) > 0 ? "+" + match.added_time : "") + "'";
  }

  // What is left of the program of a bot that is on: its won bets and its last hour.
  const planOf = bot => { const plan = bot.program || {}; return !bot.enabled ? ["", ""] : [known(plan.stop_wins) ? plan.wins + " din " + plan.stop_wins + " câștigate" : "", plan.to ? "până la " + plan.to : ""]; };

  function makeCard(id) {
    const card = element("article", "bot"), top = head(id), match = element("div", "bot-match"), prices = element("div", "bot-prices"), note = element("p", "bot-note");
    const price = [0, 1, 2].map(() => {
      const cell = element("span"), label = element("small"), value = element("b");
      cell.append(label, value); prices.append(cell);
      return { label, value };
    });
    card.append(top.root, match, prices, note);
    card.dataset.bot = id;
    return { card, top, match, prices, price, note };
  }
  function drawCard(view, bot) {
    const bet = bot.bet, match = bet && bet.match || {}, ordered = bot.state === "order";
    put(view.top.name, bot.name); put(view.top.sum, dollars(bot.balance_usdc)); drawSwitch(view.top.power, bot);
    const score = match.score && known(match.score.home) && known(match.score.away) ? match.score : null;
    const goal = Boolean(score) && Number(score.home) + Number(score.away) > 0;
    const look = "bot" + (bet ? ordered ? " is-order" : goal ? " is-bet is-goal" : " is-bet" : "") + (!bet && !bot.enabled ? " is-off" : "");
    if (view.card.className !== look) view.card.className = look;
    show(view.match, Boolean(bet)); show(view.prices, Boolean(bet));
    const stopped = !bot.enabled && !bet && bot.program && bot.program.stopped;
    put(view.note, [bot.note + (stopped ? ": " + stopped : ""), ...planOf(bot)].filter(Boolean).join(" · "));
    view.note.classList.toggle("is-problem", Boolean(bot.problem));
    if (!bet) return;
    const home = match.home || String(bet.name || "").split(" vs ")[0], away = match.away || String(bet.name || "").split(" vs ")[1];
    const key = JSON.stringify([bet.name, home, away].map(side => side && typeof side === "object" ? [side.name, side.logo || side.logo_url] : side));
    if (view.match.dataset.key !== key) {
      view.match.dataset.key = key;
      const center = element("div", "bot-score");
      center.append(element("b"), element("small"));
      view.match.replaceChildren(team(home), center, team(away));
    }
    put(view.match.querySelector("b"), score ? score.home + " – " + score.away : "–");
    put(view.match.querySelector("small"), minuteOf(match));
    const order = orders.find(item => item.bot === bot.name && String(item.side).toUpperCase() === "BUY" && known(item.price));
    const ask = match.market_quote && match.market_quote.quoted && known(match.market_quote.best_ask) ? Number(match.market_quote.best_ask) * 100 : null;
    [[ordered ? "Ordin la" : "Cumpărat la", ordered ? order ? Number(order.price) * 100 : null : bet.bought_cents],
      ["Preț acum", known(bet.now_cents) && !ordered ? bet.now_cents : ask], ["Vinde la", bet.sell_cents]].forEach(([label, value], index) => {
      put(view.price[index].label, label); put(view.price[index].value, cents(value));
    });
  }

  // The first tab of a phone: one ring per bot. A tap opens the sheet below and sends nothing.
  function makeRing(id) {
    const root = button("br", null, () => openSheet(id, root)), core = element("span", "br-core"), label = element("span", "br-label");
    const name = element("small"), value = element("b"), sub = element("span"), first = element("strong"), second = element("strong"), last = element("small");
    core.append(name, value, sub); label.append(first, second, last); root.append(core, label);
    root.setAttribute("aria-haspopup", "dialog");
    return { root, core, name, value, sub, first, second, last, look: "" };
  }
  const plain = side => side && typeof side === "object" ? side.name || "?" : String(side || "");
  function sidesOf(bot) {
    const match = bot.bet.match || {}, [home, away] = String(bot.bet.name || "").split(" vs ");
    return [plain(match.home) || home || "?", plain(match.away) || away || ""];
  }
  // What the ring says: look, minutes lit, the two lines inside, the three lines under it.
  function sayRing(bot) {
    const bet = bot.bet, over = bet ? null : sold.result(bot.id), stops = bet && !bot.enabled;
    if (bet && bot.state === "order") {
      const order = orders.find(item => item.bot === bot.name && String(item.side).toUpperCase() === "BUY" && known(item.price));
      return { look: "order", value: order ? cents(Number(order.price) * 100) : "…", sub: "ordin", lines: [...sidesOf(bot), stops ? "se anulează" : "așteaptă"] };
    }
    if (bet) {
      const match = bet.match || {}, score = match.score && known(match.score.home) && known(match.score.away) ? match.score : null;
      const result = score ? score.home + "–" + score.away : "", goal = Boolean(score) && Number(score.home) + Number(score.away) > 0;
      if (goal) return { look: "goal", part: 1, value: "GOL", sub: result, lines: [...sidesOf(bot), "se vinde"] };
      return { look: "bet", part: known(match.elapsed_minute) ? Number(match.elapsed_minute) / 90 : 0, value: minuteOf(match) || "…", sub: result || "pariu",
        lines: [...sidesOf(bot), stops ? "ultimul pariu" : dollars(bet.cost_usdc) + " în pariu"] };
    }
    if (over && known(over.profit) && Math.abs(over.profit) >= 0.005) {
      const won = over.profit > 0;
      return { look: won ? "goal" : "lost", part: 1, value: (won ? "+" : "") + dollars(over.profit), sub: won ? "câștigat" : "pierdut", lines: [won ? "A câștigat" : over.goals > 0 ? "A pierdut" : "Final 0–0", "", "are " + dollars(bot.balance_usdc)] };
    }
    const money = { value: dollars(bot.free_usdc), sub: "liberi" };
    if (bot.problem) return { look: "problem", ...money, lines: ["Nu poate cumpăra", "", ""] };
    if (!bot.enabled) return { look: "off", ...money, lines: ["Oprit", bot.program && bot.program.stopped || "", "atinge"] };
    return { look: "wait", ...money, note: bot.note, lines: ["", ...planOf(bot)] };
  }
  function drawRing(view, bot) {
    const told = sayRing(bot), before = view.look, lines = told.lines || ["", "", ""];
    put(view.name, bot.name); put(view.value, told.value); put(view.sub, told.sub);
    const long = told.value.length > 8 ? " is-longer" : told.value.length > 6 ? " is-long" : "";
    const look = "br is-" + told.look + long + (told.note ? " is-note" : "");
    if (view.root.className !== look) view.root.className = look;
    put(view.first, told.note || lines[0]); put(view.second, lines[1]); put(view.last, lines[2]);
    const spoken = [bot.name, told.value + " " + told.sub, [told.note, ...lines].filter(Boolean).join(", "), "Deschide detaliile"].join(". ");
    if (view.root.getAttribute("aria-label") !== spoken) view.root.setAttribute("aria-label", spoken);
    const open = view.open;
    view.look = told.look; view.part = told.part || 0; view.open = Boolean(bot.bet);
    if (!before) return;  // the first reading is not an event
    if (open && !bot.bet && told.look === "goal") fire.play(bot.id, "back");
    else if (before === told.look) return;
    else if (told.look === "bet" || (told.look === "wait" && before === "off")) fire.play(bot.id, "out");
    else if (told.look === "goal") fire.play(bot.id, "shine");
  }
  let drawn = "";
  function drawRings() {
    const list = bots.map(bot => { const view = rings.get(bot.id); return { id: bot.id, node: view.core, look: view.look, part: view.part, live: Number(bot.balance_usdc) >= 0.01 }; });
    const key = JSON.stringify(list.map(item => [item.id, item.look, Math.round(item.part * 45), item.live]));
    if (key !== drawn) { drawn = key; fire.show(list); }
    // The marks of the big ring: whose money it is. Nothing is lit until every number is known.
    const amounts = bots.map(bot => Number(bot.balance_usdc)), left = known(split.unallocated_usdc) ? Math.max(0, Number(split.unallocated_usdc)) + (Number(split.outside_usdc) || 0) : NaN;
    const all = amounts.reduce((sum, value) => sum + Math.max(0, value), left);
    sold.share(!(all > 0) ? [] : bots.map((bot, index) => ({ share: Math.max(0, amounts[index]) / all, rgb: rings.get(bot.id).look === "goal" ? "47,224,119" : ["255,210,26", "255,166,0", "255,232,150"][index % 3], alpha: bot.enabled || bot.bet ? 1 : 0.45 })));
  }
  // The full text of a problem is on the screen, once, with the bots it stops.
  function drawProblems() {
    const told = new Map();
    bots.filter(bot => bot.problem).forEach(bot => told.set(bot.note, (told.get(bot.note) || []).concat(bot.name)));
    const text = split.short ? "" : Array.from(told, ([note, names]) => names.join(", ") + ": " + note).join("\n");
    put($("botProblems"), text); show($("botProblems"), Boolean(text));
  }

  // The sheet of one bot: the same card as on a wide screen, with its switch, and its money.
  let opened = "", openedAt = 0, opener = null, sheet = null;
  let editor = null;
  function openSheet(id, from, edits) {
    opened = id; opener = from; openedAt = Date.now();
    sheet = edits ? null : makeCard(id); editor = edits === "plan" ? makePlanner(id) : edits ? makeEditor(id) : null;
    $("sheetCard").replaceChildren(...(sheet ? [sheet.card] : [])); $("sheetEdit").replaceChildren(...(editor ? [editor.root] : []));
    show($("sheetFacts"), !edits); show($("sheetMore"), !edits);
    show($("toast"), false);  // an older message would cover the sheet
    show($("botSheet"), true); drawSheet();
    // The panel, not the ×: iOS would draw the focus frame around a button nobody chose.
    $("sheetPanel").focus();
  }
  function closeSheet(back) {
    if (!opened) return;
    opened = ""; sheet = editor = null; show($("botSheet"), false);
    if (back && opener) opener.focus();
  }
  function drawSheet() {
    if (!opened) return;
    const bot = bots.find(item => item.id === opened);
    if (!bot) { closeSheet(false); return; }
    if (sheet) drawCard(sheet, bot); else editor.draw(bot);
    put($("sheetTitle"), bot.name + (editor && editor.plans ? " · program" : ""));
    put($("sheetFree"), dollars(bot.free_usdc)); put($("sheetIn"), dollars(bot.in_bet_usdc));
    put($("sheetStake"), bot.stake_mode === "fixed" ? "Fixă, " + bot.stake_amount_usdc + " $" : "Tot soldul lui");
  }
  $("sheetClose").addEventListener("click", () => closeSheet(true));
  $("sheetBack").addEventListener("click", () => { if (Date.now() - openedAt > 400) closeSheet(true); });
  $("sheetMore").addEventListener("click", () => closeSheet(false));
  window.addEventListener("hashchange", () => closeSheet(false));
  document.addEventListener("keydown", event => {
    if (!opened) return;
    if (event.key === "Escape") { closeSheet(true); return; }
    if (event.key !== "Tab") return;
    // The keyboard stays inside the sheet.
    const stops = Array.from($("botSheet").querySelectorAll("button:not(:disabled),input,a")).filter(node => node.offsetParent), end = event.shiftKey ? stops[0] : stops[stops.length - 1];
    if (document.activeElement === end || stops.indexOf(document.activeElement) < 0) { event.preventDefault(); (event.shiftKey ? stops[stops.length - 1] : stops[0]).focus(); }
  });
  // The second half of a double tap on a ring must not reach the switch that has just appeared under the finger.
  $("sheetPanel").addEventListener("click", event => { if (Date.now() - openedAt < 500) { event.preventDefault(); event.stopPropagation(); } }, true);

  // "1.234,50", "1234.50" and "20,5" are the same thing to the person who types; more than cents is refused.
  function amountIn(text) {
    let value = String(text).replace(/[\s$]/g, "");
    if (value.indexOf(",") >= 0) value = value.replace(/\./g, "").replace(",", ".");
    return /^\d+(\.\d{1,2})?$/.test(value) && Number(value) > 0 ? value : null;
  }

  // The settings: one column per bot. Its ring is moved up to give money and down to take it; nothing is sent
  // before "Confirmă". What is moved is the free money: a bet stays where it is.
  const pour = window.AlohaPupitru.mixer($("pour")), moves = new Map();  // bot id -> cents to give (+) or take (−)
  let confirming = false;
  const whole = value => known(value) ? Math.round(most(value) * 100) : 0;
  const moved = id => moves.get(id) || 0;
  const allMoved = except => bots.reduce((sum, bot) => sum + (bot.id === except ? 0 : moved(bot.id)), 0);
  // Free money can always be taken back, whatever is not known about the account: what can be given is in spare().
  const ready = () => bots.length > 0 && !confirming;
  // The least and the most that can be moved now, with what the other columns ask for.
  // With a fixed stake a bot holds its stake and nothing more.
  const holds = bot => bot.stake_mode === "fixed" ? Math.max(0, Number(bot.stake_amount_usdc) * 100 - whole(bot.free_usdc)) : Infinity;
  // Below zero while money is missing or kept aside: what is taken covers the gap first, only the rest can be given.
  // Nothing can be given before the account is read.
  const spare = () => known(split.spare_usdc) ? Math.floor(Number(split.spare_usdc) * 100 + 1e-6) : -Infinity;
  const room = bot => [-whole(bot.free_usdc), Math.max(spare() < 0 ? 0 : -whole(bot.free_usdc), Math.min(holds(bot), spare() - allMoved(bot.id)))];
  // Money that may belong to a bet not confirmed yet: how much and why, from the server.
  const held = () => Number(split.held_usdc) >= 0.01 ? dollars(split.held_usdc) + " reținuți: " + split.held_why : "";
  function move(bot, cents) {
    const [low, high] = room(bot), next = Math.min(high, Math.max(low, Math.round(cents)));
    if (next) moves.set(bot.id, next); else moves.delete(bot.id);
    draw();
  }
  // A few cents of rounding (bots.TOLERANCE on the server) are neither money to give nor money that is missing.
  const DUST = 0.05, tidy = value => Math.abs(value) < DUST ? 0 : value;
  // Nothing in the account to move: the rings rest at the bottom and the page says why.
  const nothing = () => known(split.unallocated_usdc) && !held() && total() < DUST;
  const total = () => bots.reduce((sum, bot) => sum + Math.max(0, Number(bot.balance_usdc) || 0), 0) + most(split.unallocated_usdc);
  const shortMoney = value => (Math.abs(value % 1) < 0.005 || Math.abs(value % 1) > 0.995 ? Math.round(value).toLocaleString("ro-RO") : two(value)) + " $";

  function makeColumn(id) {
    const column = element("div", "mix-one"), track = element("div", "mix-track"), ring = element("button", "knob mix-knob"), name = element("small"), value = element("b");
    const label = element("span", "mix-word", "miza"), stake = button("mix-stake", "", () => openSheet(id, stake, true)), note = element("p", "mix-note");
    const plan = button("mix-plan", null, () => openSheet(id, plan, "plan")), hours = element("span"), wins = element("small");
    plan.append(hours, wins);
    const current = () => bots.find(item => item.id === id);
    let from = 0, height = 1;
    ring.type = "button"; ring.setAttribute("role", "slider"); ring.setAttribute("aria-orientation", "vertical");
    ring.append(name, value); track.append(ring); column.append(track, label, stake, note, element("span", "mix-word", "program"), plan);
    // Whole dollars for an ordinary account, finer steps for a small one; the ends are always exact.
    const step = () => total() >= 20 ? 100 : total() >= 5 ? 50 : 1;
    const to = cents => {
      const bot = current(); if (!bot || !ready()) return;
      const [low, high] = room(bot), base = Math.round(Number(bot.balance_usdc) * 100);
      move(bot, cents <= low ? low : cents >= high ? high : Math.round((base + cents) / step()) * step() - base);
    };
    window.AlohaPupitru.handle(ring, {
      start() { from = moved(id); height = Math.max(1, track.clientHeight - ring.offsetHeight); },
      move(x, y) { to(from - y / height * total() * 100); },
      end() {},
      tap() { openSheet(id, ring, true); },
      key(by) { to(moved(id) + by * step()); },
    });
    return { column, track, ring, name, value, stake, note, plan, hours, wins };
  }
  function drawColumn(view, bot) {
    const now = Math.max(0, Number(bot.balance_usdc) || 0) + moved(bot.id) / 100, all = total(), part = all >= DUST ? Math.min(1, now / all) : 0;
    const place = "calc((100% - 62px) * " + part.toFixed(4) + ")";
    if (view.ring.style.bottom !== place) view.ring.style.bottom = place;
    put(view.name, bot.name); put(view.value, shortMoney(now)); view.ring.classList.toggle("is-small", view.value.textContent.length > 7);
    view.ring.classList.toggle("is-off", !bot.enabled && now < 0.005); view.ring.disabled = confirming;
    [["aria-label", "Banii pentru " + bot.name], ["aria-valuemin", "0"], ["aria-valuemax", all.toFixed(2)], ["aria-valuenow", now.toFixed(2)], ["aria-valuetext", dollars(now)]].forEach(([key, text]) => { if (view.ring.getAttribute(key) !== text) view.ring.setAttribute(key, text); });
    const fixed = bot.stake_mode === "fixed", free = most(bot.free_usdc) + moved(bot.id) / 100, times = Math.floor(free / Number(bot.stake_amount_usdc) + 1e-9);
    put(view.stake, fixed ? shortMoney(Number(bot.stake_amount_usdc)) : "Tot soldul");
    const note = !fixed ? "o pierdere ia tot" : now < 0.005 ? "nu are bani" : bot.bet && times < 1 ? "banii sunt în pariu" : times < 1 ? "nu ajunge pentru miză" : times === 1 ? "ajunge pentru un pariu" : "ajunge pentru " + times + (times >= 20 && times % 100 >= 20 ? " de" : "") + " pariuri";
    put(view.note, note);
    const bad = !fixed || (now >= 0.005 && !bot.bet && times < 1);
    view.stake.classList.toggle("is-bad", !fixed); view.note.classList.toggle("is-bad", bad);
    view.part = part; view.on = bot.enabled;
    const plan = bot.program || {}, limited = known(plan.stop_wins);
    put(view.hours, plan.from ? plan.from + " – " + plan.to : limited ? "" : "Fără program");
    put(view.wins, limited ? "stop la " + plan.stop_wins + (Number(plan.stop_wins) === 1 ? " câștigat" : " câștigate") : "");
    view.plan.classList.toggle("is-none", !plan.from && !limited);
    const spoken = "Programul pentru " + bot.name; if (view.plan.getAttribute("aria-label") !== spoken) view.plan.setAttribute("aria-label", spoken);
  }
  function drawMoney() {
    // A bet bought meanwhile, or money moved from another device, may leave less than what was asked for.
    if (!confirming) bots.forEach(bot => { if (moves.has(bot.id)) { const [low, high] = room(bot), next = Math.min(high, Math.max(low, moved(bot.id))); if (next) moves.set(bot.id, next); else moves.delete(bot.id); } });
    pour(bots.map(bot => { const view = blocks.get(bot.id); return { track: view.track, knob: view.ring, part: view.part, on: view.on }; }));
    const list = bots.filter(bot => moved(bot.id)), amount = bot => shortMoney(Math.abs(moved(bot.id)) / 100);
    show($("moneyBar"), confirming || list.length > 0);
    if (list.length) put($("moneyText"), list.map(bot => moved(bot.id) > 0 ? bot.name + " primește " + amount(bot) : "Iei " + amount(bot) + " de la " + bot.name).join(", "));
    $("moneySave").disabled = confirming || !ready() || !list.length; $("moneyUndo").disabled = confirming;
    put($("moneySave"), confirming ? "Se mută…" : "Confirmă");
    const left = split.unallocated_usdc, outside = Number(split.outside_usdc) || 0;
    show($("botSettingsSplit"), bots.length > 0);
    put($("botSettingsSplitValue"), known(left) ? dollars(tidy(Number(left) + outside - allMoved() / 100)) : "—");
    const empty = nothing() && bots.every(bot => !bot.bet);
    put($("moneyTip"), empty ? "Inelele nu se mișcă pentru că nu sunt bani în cont. După ce depui în Polymarket, tragi inelul în sus ca să dai bani fiecărui bot." :
      "Tragi inelul în sus ca să dai bani, în jos ca să iei. Îl atingi ca să scrii suma exact.");
    $("moneyTip").classList.toggle("is-told", empty);
    $("botSettingsSplitValue").classList.toggle("negative", known(left) && tidy(Number(left) + outside) <= -0.005);
    put($("botSettingsSplitNote"), !known(left) ? "se citește contul" : [outside >= 0.01 ? "neîmpărțiți, din care " + dollars(outside) + " în pariuri fără bot" : list.length ? "rămân neîmpărțiți" : "neîmpărțiți", held()].filter(Boolean).join(" · "));
  }
  // The door of this page in the settings: what each bot has.
  function drawDoor() {
    const key = JSON.stringify(bots.map(bot => [bot.name, bot.balance_usdc])), door = $("doorBots");
    if (door.dataset.key === key) return;
    door.dataset.key = key;
    door.replaceChildren(...bots.map(bot => { const fact = element("span"); fact.append(element("small", "", bot.name), element("b", "", shortMoney(Number(bot.balance_usdc) || 0))); return fact; }));
  }
  // What is taken goes first, so that it can be given to the others. The first refusal stops the rest.
  $("moneySave").addEventListener("click", async () => {
    if (confirming || !ready()) return;
    const list = bots.map(bot => [bot.id, bot.name, moved(bot.id)]).filter(item => item[2]).sort((a, b) => a[2] - b[2]);
    confirming = true; draw();
    for (const [id, name, cents] of list) {
      const amount = (Math.abs(cents) / 100).toFixed(2), give = cents > 0;
      if (await send(id, "/money", "POST", { direction: give ? "give" : "take", amount }, give ? name + " a primit " + dollars(amount) + "." : "Ai luat " + dollars(amount) + " de la " + name + ".")) { moves.delete(id); draw(); continue; }
      // Unknown or refused: nothing is asked again by itself.
      moves.clear(); break;
    }
    confirming = false; draw();
  });
  $("moneyUndo").addEventListener("click", () => { moves.clear(); draw(); });

  // The exact amount and the stake of one bot, in the same sheet from the bottom.
  function makeEditor(id) {
    const root = element("div", "edit"), current = () => bots.find(item => item.id === id), view = { root, draft: null, touched: false };
    const row = element("div", "line"), label = element("label", "", "Bani liberi"), limit = element("small"), box = element("span", "box wide-box"), input = element("input"), bad = element("p", "bad");
    input.type = "text"; input.inputMode = "decimal"; input.maxLength = 12; input.id = "botMoneyExact"; input.autocomplete = "off";
    label.htmlFor = input.id; label.append(limit); box.append(input, element("i", "", "$")); row.append(label, box);
    input.addEventListener("input", () => { view.touched = true; draw(); });
    view.use = button("btn btn-main save", "Pune suma", () => {
      const bot = current(), cents = centsIn(input.value);
      if (!bot || cents === null) return;
      move(bot, cents - whole(bot.free_usdc)); closeSheet(true);
    });
    const stake = element("div", "line"), seg = element("span", "seg"), fixed = element("div", "line"), fixedLabel = element("label", "", "Suma fixă"), fixedBox = element("span", "box wide-box"), sum = element("input"), stakeBad = element("p", "bad", "O sumă întreagă, între 1 și 5.000 $.");
    const warn = element("p", "bad", "Pune totul la fiecare pariu: o singură pierdere ia toți banii lui.");
    const keeps = element("p", "hint", "Botul ține doar suma asta. Tot ce câștigă peste ea trece singur în balanța mare și nu mai poate fi pariat.");
    const edit = change => { const bot = current(); if (!bot) return; view.draft = { mode: bot.stake_mode, amount: String(bot.stake_amount_usdc), ...view.draft, ...change }; draw(); };
    view.all = button("", "Tot soldul lui", () => edit({ mode: "unlimited" })); view.one = button("", "Fixă", () => edit({ mode: "fixed" }));
    seg.append(view.one, view.all); stake.append(element("label", "", "Miza"), seg);
    sum.type = "number"; sum.inputMode = "numeric"; sum.min = "1"; sum.max = "5000"; sum.step = "1"; sum.id = "botStakeExact";
    fixedLabel.htmlFor = sum.id; fixedBox.append(sum, element("i", "", "$")); fixed.append(fixedLabel, fixedBox);
    sum.addEventListener("input", () => edit({ amount: sum.value }));
    view.save = button("btn btn-main save", "Salvează miza", async () => {
      const draft = view.draft, bot = current();
      if (!draft || !bot) return;
      const body = draft.mode === "fixed" ? { stake_mode: "fixed", stake_amount_usdc: Number(draft.amount) } : { stake_mode: "unlimited", stake_amount_usdc: bot.stake_amount_usdc };
      if (await send(id, "", "PUT", body, "Miza pentru " + bot.name + " a fost salvată.") && view.draft === draft) { view.draft = null; if (editor === view) closeSheet(true); draw(); }
    });
    root.append(row, bad, view.use, stake, fixed, stakeBad, keeps, warn, view.save);
    return Object.assign(view, { limit, input, bad, fixed, sum, stakeBad, keeps, warn, draw: bot => drawEditor(view, bot) });
  }

  // The program of one bot: its hours, and after how many won bets it stops. Each part has its own switch.
  function makePlanner(id) {
    const root = element("div", "edit"), view = { root, plans: true, draft: null }, current = () => bots.find(item => item.id === id);
    const saved = bot => { const plan = bot.program || {}, limited = known(plan.stop_wins); return { hours: Boolean(plan.from), from: plan.from || "16:00", to: plan.to || "19:00", count: limited, wins: limited ? String(plan.stop_wins) : "3" }; };
    const edit = change => { const bot = current(); if (!bot) return; view.draft = { ...saved(bot), ...view.draft, ...change }; draw(); };
    const now = () => view.draft || saved(current());
    const part = (title, under, key) => {
      const box = element("div", "plan-part"), line = element("div", "line"), label = element("label", "", title), power = button("sw", null, () => edit({ [key]: !now()[key] })), body = element("div");
      label.append(element("small", "", under)); power.setAttribute("role", "switch"); power.setAttribute("aria-label", title); power.append(element("i"));
      line.append(label, power); box.append(line, body); root.append(box);
      return { power, body };
    };
    const hours = part("Merge între ore", "ora Suediei", "hours"), count = part("Se oprește după câștiguri", "numărate de la pornire", "count");
    const row = element("div", "plan-hours"), time = (title, key) => {
      // Two lists, not a time field: that one follows the phone and may show AM and PM.
      const box = element("div", "plan-time"), line = element("span");
      const list = (count, name) => {
        const node = element("select");
        for (let value = 0; value < count; value += 1) node.append(element("option", "", String(value).padStart(2, "0")));
        node.setAttribute("aria-label", title + ", " + name);
        node.addEventListener("change", () => edit({ [key]: hour.value + ":" + minute.value }));
        return node;
      };
      const hour = list(24, "ora"), minute = list(60, "minutul");
      line.append(hour, element("b", "", ":"), minute); box.append(element("small", "", title), line); row.append(box);
      return value => [hour, minute].forEach((node, index) => { const part = value.split(":")[index]; if (node.value !== part && document.activeElement !== node) node.value = part; });
    };
    const from = time("Pornește la", "from"), to = time("Se oprește la", "to"), night = element("p", "hint"), hoursBad = element("p", "bad", "Pune două ore diferite.");
    hours.body.append(row, night, hoursBad);
    const wins = element("div", "plan-wins"), label = element("label"), input = element("input"), winsBad = element("p", "bad", "Un număr între 1 și 100.");
    const by = step => edit({ wins: String(Math.min(100, Math.max(1, (Number(now().wins) || 0) + step))) });
    const less = button("", "−", () => by(-1)), more = button("", "+", () => by(1));
    less.setAttribute("aria-label", "Mai puține câștiguri"); more.setAttribute("aria-label", "Mai multe câștiguri");
    input.type = "number"; input.inputMode = "numeric"; input.min = "1"; input.max = "100"; input.step = "1";
    input.addEventListener("input", () => edit({ wins: input.value }));
    label.append(input, element("span", "", "pariuri câștigate")); wins.append(less, label, more); count.body.append(wins, winsBad);
    const hint = element("p", "hint");
    const save = async start => {
      const plan = now(), draft = view.draft;
      const body = { from: plan.hours ? plan.from : null, to: plan.hours ? plan.to : null, stop_wins: plan.count ? Number(plan.wins) : null, start };
      if (!await send(id, "/program", "PUT", body, "Programul a fost salvat.")) return;
      if (view.draft === draft) view.draft = null;
      const bot = current();
      if (bot && start) toast(bot.name + " este pornit. " + bot.note);
      if (editor === view) closeSheet(true);
      draw();
    };
    const main = button("btn btn-main save", "", () => { const bot = current(); if (bot) save(!bot.enabled); }), only = button("plan-only", "Doar salvează", () => save(false));
    root.append(hint, main, only);
    const text = plan => {
      const stops = [plan.count ? plan.wins + (Number(plan.wins) === 1 ? " câștig" : " câștiguri") : "", plan.hours ? "ora " + plan.to : ""].filter(Boolean);
      return !stops.length ? "Merge non-stop, până îl oprești tu." : "Se oprește la " + stops.join(" sau ") + (stops.length > 1 ? ", ce vine primul" : "") + ". Apoi pornește din nou doar când îl pornești tu.";
    };
    view.draw = bot => {
      const plan = view.draft || saved(bot), before = saved(bot), busy = sending.has(id);
      hours.power.setAttribute("aria-checked", String(plan.hours)); count.power.setAttribute("aria-checked", String(plan.count));
      show(hours.body, plan.hours); show(count.body, plan.count);
      from(plan.from); to(plan.to);
      if (input.value !== plan.wins && document.activeElement !== input) input.value = plan.wins;
      const goodHours = !plan.hours || plan.from !== plan.to, goodWins = !plan.count || (/^\d+$/.test(plan.wins) && Number(plan.wins) >= 1 && Number(plan.wins) <= 100);
      show(hoursBad, !goodHours); show(winsBad, !goodWins);
      show(night, goodHours && plan.to < plan.from); put(night, "Ora " + plan.to + " este a doua zi.");
      show(hint, goodHours && goodWins); put(hint, text(plan));
      const same = plan.hours === before.hours && plan.count === before.count && (!plan.hours || (plan.from === before.from && plan.to === before.to)) && (!plan.count || Number(plan.wins) === Number(before.wins));
      put(main, bot.enabled ? "Salvează programul" : same ? "Pornește " + bot.name : "Salvează și pornește");
      main.disabled = busy || !goodHours || !goodWins || (bot.enabled && same);
      only.disabled = busy || !goodHours || !goodWins || bot.enabled || same;
    };
    return view;
  }
  // Zero is an amount here: the bot is left with nothing.
  const centsIn = text => /^\s*0+([.,]0{1,2})?\s*\$?\s*$/.test(text) ? 0 : amountIn(text) === null ? null : Math.round(Number(amountIn(text)) * 100);
  function drawEditor(view, bot) {
    const [, high] = room(bot), top = whole(bot.free_usdc) + high, cents = centsIn(view.input.value);
    put(view.limit, "cel mult " + dollars(top / 100) + (known(split.spare_usdc) ? "" : " · se citește contul"));
    if (!view.touched) { const text = two((whole(bot.free_usdc) + moved(bot.id)) / 100); if (view.input.value !== text && document.activeElement !== view.input) view.input.value = text; }
    const wrong = !view.touched ? "" : cents === null ? "O sumă cu cel mult două zecimale." : cents > top ? "Sunt cel mult " + dollars(top / 100) + "." : "";
    put(view.bad, wrong); show(view.bad, Boolean(wrong));
    view.use.disabled = !ready() || !view.touched || Boolean(wrong);
    const draft = view.draft || { mode: bot.stake_mode, amount: String(bot.stake_amount_usdc) }, isFixed = draft.mode === "fixed";
    view.all.setAttribute("aria-pressed", String(!isFixed)); view.one.setAttribute("aria-pressed", String(isFixed));
    show(view.fixed, isFixed); show(view.keeps, isFixed); show(view.warn, !isFixed);
    if (view.sum.value !== draft.amount && document.activeElement !== view.sum) view.sum.value = draft.amount;
    const right = /^\d+$/.test(draft.amount) && Number(draft.amount) >= 1 && Number(draft.amount) <= 5000;
    show(view.stakeBad, isFixed && !right);
    const other = draft.mode !== bot.stake_mode || (isFixed && Number(draft.amount) !== Number(bot.stake_amount_usdc));
    view.save.disabled = sending.has(bot.id) || !other || (isFixed && !right);
  }

  function drawSplit(prefix) {
    const left = split.unallocated_usdc, outside = Number(split.outside_usdc) || 0;
    show($(prefix), bots.length > 0);
    put($(prefix + "Value"), known(left) ? dollars(tidy(Number(left) + outside)) : "—");
    $(prefix + "Value").classList.toggle("negative", known(left) && tidy(Number(left) + outside) <= -0.005);
    put($(prefix + "Note"), !known(left) ? "se citește contul" : [outside >= 0.01 ? "din care " + dollars(outside) + " în pariuri fără bot" : "", held()].filter(Boolean).join(" · "));
  }

  function draw() {
    [[rings, $("botRings"), makeRing, drawRing, "root"], [cards, $("botCards"), makeCard, drawCard, "card"], [blocks, $("botSettings"), makeColumn, drawColumn, "column"]].forEach(([views, root, make, paint, part]) => {
      bots.forEach((bot, index) => {
        if (!views.has(bot.id)) views.set(bot.id, make(bot.id));
        const view = views.get(bot.id);
        if (root.children[index] !== view[part]) root.insertBefore(view[part], root.children[index] || null);
        paint(view, bot);
      });
      while (root.children.length > bots.length) root.lastElementChild.remove();
    });
    if (bots.length) drawRings();
    drawProblems(); drawSheet();
    drawSplit("botSplit");
    if (bots.length) { drawMoney(); drawDoor(); }
    show($("botAlert"), Boolean(split.short));
    put($("botAlert"), split.short ? "Contul nu mai acoperă banii boților: lipsesc " + dollars(-Number(split.unallocated_usdc)) + ". Niciun bot nu cumpără. Ia din banii boților la Setări sau depune diferența." : "");
  }

  document.addEventListener("aloha:dashboard", event => {
    const data = event.detail || {};
    if (!Array.isArray(data.bots)) return;
    bots = data.bots; split = data.split || {}; orders = Array.isArray(data.pending_orders) ? data.pending_orders : [];
    draw();
  });
})();
