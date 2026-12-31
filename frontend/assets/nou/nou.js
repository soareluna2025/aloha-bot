// New interface: tabs and the summary on the first tab. Every command, saved setting and piece of
// data comes from app.js, shared with the main page; this file only rearranges what app.js shows.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const show = (node, visible) => { if (node.hidden === visible) node.hidden = !visible; };

  // On a phone only <main> scrolls (nou.css), on a wide screen the page does.
  const toTop = () => { document.querySelector("main").scrollTop = 0; window.scrollTo(0, 0); };

  // Tabs live in the address (#meciuri), so the back gesture works too.
  const pages = all("[data-page]");
  // On a wide screen (laptop.css) the first tab also shows the matches and the bets beside the summary.
  const wide = window.matchMedia("(min-width:1024px)");
  function openTab() {
    const wanted = location.hash.slice(1);
    const current = pages.some(page => page.dataset.page === wanted) ? wanted : "acasa";
    const together = wide.matches && current === "acasa";
    document.body.dataset.tabOpen = current;
    pages.forEach(page => show(page, page.dataset.page === current || (together && page.dataset.page !== "setari")));
    all("[data-tab]").forEach(tab => {
      if (tab.dataset.tab === current) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });
    toTop();
  }
  window.addEventListener("hashchange", openTab);
  wide.addEventListener("change", openTab);
  openTab();

  // These lists are always open here.
  ["nextMatchToggle", "historyToggle", "connectivityToggle", "withdrawalToggle"].forEach(id => $(id).click());

  // One setting is open at a time.
  function openSetting(name) {
    all(".setting").forEach(item => {
      const button = item.querySelector(".setting-toggle");
      const open = item.dataset.setting === name;
      button.setAttribute("aria-expanded", String(open));
      show($(button.getAttribute("aria-controls")), open);
    });
  }
  all(".setting").forEach(item => item.querySelector(".setting-toggle").addEventListener("click", event => {
    openSetting(event.currentTarget.getAttribute("aria-expanded") === "true" ? "" : item.dataset.setting);
  }));
  $("homeAlert").addEventListener("click", () => { location.hash = "setari"; openSetting("connections"); });

  // START and STOP share one place. A double tap must never stop the bot and start it again.
  const start = $("startButton"), stop = $("stopButton");
  let swappedAt = 0, slid = false, look = "", tipUntil = 0;
  const bar = window.AlohaButon($("powerCard"), () => { slid = true; start.click(); slid = false; }, () => header());
  document.addEventListener("click", event => {
    const button = event.target.closest && event.target.closest(".power");
    if (!button) return;
    const refused = Date.now() - swappedAt < 1500 ||
      // The slide is the confirmation. A simple tap never starts; the keyboard still asks.
      (button === start && !slid && (event.detail > 0 || !window.confirm("Pornești botul? Cumpără și vinde cu bani reali.")));
    if (refused) { event.preventDefault(); event.stopPropagation(); }
  }, true);

  // Each rule keeps its own save from app.js. The server reads and writes the settings as a whole,
  // so two saves at the same moment could undo each other: the second one waits.
  let savedAt = 0;
  document.addEventListener("click", event => {
    if (!event.target.closest || !event.target.closest(".save")) return;
    if (Date.now() - savedAt < 1500) { event.preventDefault(); event.stopPropagation(); return; }
    savedAt = Date.now();
  }, true);

  // − and + only edit the draft, exactly as typing does; nothing is sent before "Salvează".
  const RULES = {
    buy: { input: "maxBuyPriceInput", min: 60, max: 95, digits: 2, bad: "Între 60 și 95¢, cu cel mult două zecimale." },
    sell: { input: "minSellPriceInput", min: 80, max: 99.99, digits: 2, bad: "Între 80 și 99,99¢, cu cel mult două zecimale." },
    minute: { input: "minuteInput", min: 1, max: 90, digits: 0, bad: "Un minut întreg, până la 90, peste primul minut." },
    minMinute: { input: "minMinuteInput", min: 1, max: 60, digits: 0, bad: "Un minut întreg, până la 60, sub ultimul minut." },
  };
  const number = value => Number(String(value).trim().replace(",", "."));
  const type = (node, value) => { node.value = value; node.dispatchEvent(new Event("input", { bubbles: true })); };
  all(".step").forEach(button => button.addEventListener("click", () => {
    const rule = RULES[button.closest("[data-setting]").dataset.setting], input = $(rule.input);
    const now = number(input.value), step = Number(button.dataset.step);
    const next = Math.min(rule.max, Math.max(rule.min, (Number.isFinite(now) ? now : rule.min) + step));
    type(input, next.toFixed(rule.digits));
  }));
  $("stakeAll").addEventListener("click", () => type($("stakeSlider"), "5001"));
  $("stakeFixed").addEventListener("click", () => {
    if ($("stakeSlider").value !== "5001") return;
    // Starts from the whole-dollar balance, so the draft can only be lowered to something the bot can pay.
    const balance = Math.floor(amountOf($("polymarketBalanceAvailable").textContent));
    type($("stakeSlider"), String(Math.min(5000, Math.max(1, balance || 1))));
  });

  // "1.234,56 USDC" or "−0,48 $" as app.js writes them.
  const amountOf = value => Number(String(value).replace(/[^0-9,−-]/g, "").replace("−", "-").replace(",", "."));
  const dollars = value => (value > 0 ? "+" : value < 0 ? "−" : "") + Math.abs(value).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $";
  const tone = (node, value) => { node.classList.toggle("positive", value > 0); node.classList.toggle("negative", value < 0); };
  const element = (tag, className, content) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  };

  // Chance of a goal in the rest of the match when it is still 0-0, λ from 2.9 up. Measured in
  // AlohaScan (Istoric) on 25.12.2026; shown only as a guide, the bot does not use it.
  const STILL_00 = [[15, 94.8], [20, 93.8], [25, 93.0], [30, 91.6], [35, 90.0], [40, 88.5], [45, 84.5], [60, 74.6]];
  function chanceAt(minute) {
    const last = STILL_00[STILL_00.length - 1];
    if (!(minute >= STILL_00[0][0]) || minute > last[0]) return null;
    const i = STILL_00.findIndex(([m]) => m >= minute), [m1, p1] = STILL_00[i];
    if (m1 === minute) return p1;
    const [m0, p0] = STILL_00[i - 1];
    return p0 + (p1 - p0) * (minute - m0) / (m1 - m0);
  }

  const plain = value => String(value || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();
  const shortPrice = value => value.replace(/[.,]00(?=¢)/, "");
  const inProgress = card => {
    const data = card.querySelector(".match-countdown").dataset;
    return data.live === "true" || data.paused === "true";
  };
  const teamName = (card, side) => card.querySelector("." + side + " .match-team-name").textContent;

  // "Sydney – Macarthur: așteaptă să înceapă (verificate 23 meciuri)." -> the match, then the reason.
  function message() {
    const text = $("botNote").textContent.trim().replace(/\.$/, ""), cut = text.indexOf(": ");
    const why = (cut < 0 ? "" : text.slice(cut + 2)).replace(/ \(verificate (\d+) meciuri\)$/, " · $1 verificate");
    return { head: cut < 0 ? text : text.slice(0, cut), why };
  }

  function header() {
    const status = $("botControlStatus").textContent;
    const offline = $("headerDot").classList.contains("offline"), online = $("headerDot").classList.contains("online");
    const titles = { ACTIV: "Pornit", INACTIV: "Oprit", "SE PORNEȘTE": "Pornește…", "SE OPREȘTE": "Se oprește…" };
    put($("connText"), offline ? "Fără conexiune" : online ? "Conectat" : "Se conectează…");
    const looks = { ACTIV: "on", INACTIV: "off", "SE PORNEȘTE": "start", "SE OPREȘTE": "stop" };
    const next = looks[status] || "wait", note = message();
    // Right after a start the bar first says how to stop, then what the bot is doing.
    if (next === "on" && (look === "off" || look === "start")) { tipUntil = Date.now() + 4000; window.setTimeout(header, 4100); }
    look = next;
    bar.set(next, offline);
    const sent = bar.waiting() && status === "INACTIV";
    const title = sent ? titles["SE PORNEȘTE"] : titles[status] || "Se încarcă…";
    const told = next === "on" && !offline && Boolean(note.head) && Date.now() >= tipUntil;
    let hint = "";
    if (offline) hint = "fără conexiune";
    else if (told) hint = note.head.length > 27 ? note.why.replace(/ · \d+ verificate$/, "") : note.why;
    else if (sent) hint = "";
    else if (next === "start" || next === "stop") hint = note.why || note.head;
    else if (next === "on") hint = stop.disabled ? "" : "apasă ca să oprești";
    else if (next === "off") hint = note.head ? "nu pornește: " + (note.why || note.head) : start.disabled ? "" : "glisează ca să pornești";
    const card = $("powerCard");
    card.classList.toggle("has-note", told);
    card.classList.toggle("is-long", told && note.head.length > 27);
    // Two lines of reason need the room of the small line; the green button still says it runs.
    show($("botState"), told && hint.length <= 40 && note.head.length <= 27);
    put($("botState"), title);
    put($("botTitle"), told ? note.head : title);
    put($("botHint"), hint);
    const stopping = !stop.disabled || (status !== "INACTIV" && Boolean(titles[status]));
    if (stop.hidden === stopping) { swappedAt = Date.now(); show(stop, stopping); show(start, !stopping); }
  }

  const zone = { timeZone: "Europe/Stockholm" };
  const dayOf = time => new Date(time).toLocaleDateString("en-CA", zone);
  const DAYS = ["Du", "Lu", "Ma", "Mi", "Jo", "Vi", "Sâ"];
  let chosenDay = "";
  function dayLabel(day) {
    if (day === dayOf(Date.now())) return "Azi";
    if (day === dayOf(Date.now() + 864e5)) return "Mâine";
    const date = new Date(day + "T12:00:00Z");
    return Number.isNaN(date.getTime()) ? "Fără dată" : DAYS[date.getUTCDay()] + " " + date.getUTCDate();
  }
  function matches() {
    const every = all(".next-match", $("nextMatchDetails")), bet = every.find(card => card.classList.contains("is-bet")) || null;
    const cards = every.filter(card => card !== bet);
    if (bet) bet.classList.add("is-live");
    every.forEach(card => {
      const competition = card.querySelector(".match-competition"), parts = competition.textContent.split(" · ");
      const country = parts.length > 1 ? parts[0].toLowerCase().replace(/-/g, " ").replace(/(^|\s)\S/g, letter => letter.toUpperCase()) : "";
      const label = (parts.length > 1 ? parts.slice(1).join(" · ") : parts[0]) + (country ? " · " + country : "");
      if (competition.dataset.label !== label) competition.dataset.label = label;
    });
    const live = cards.filter(inProgress), next = cards.filter(card => !inProgress(card));
    const today = dayOf(Date.now()), limit = number($("maxBuyPriceInput").value), days = new Map();
    cards.forEach(card => {
      const kickoff = Number(card.querySelector(".match-countdown").dataset.kickoff);
      const isLive = live.includes(card), day = isLive ? today : kickoff ? dayOf(kickoff) : "-";
      days.set(day, (days.get(day) || 0) + 1);
      if (card.dataset.day !== day) card.dataset.day = day;
      card.classList.toggle("is-live", isLive);
      const lambda = number(card.querySelector(".match-lambda").textContent.replace("λ", ""));
      card.querySelector(".match-lambda").classList.toggle("is-low", lambda < 2.9);
      const price = card.querySelector(".match-price");
      price.classList.toggle("is-hit", amountOf(price.textContent) > 0 && amountOf(price.textContent) <= limit);
      // The bot tries up to one cent above BUY; beyond that the match waits for a lower price.
      price.classList.toggle("is-over", limit > 0 && amountOf(price.textContent) > limit + 1);
    });
    const order = Array.from(days.keys()).sort((a, b) => a === "-" ? 1 : b === "-" ? -1 : a < b ? -1 : 1);
    if (!days.has(chosenDay)) chosenDay = "";
    const shown = chosenDay || order[0] || "";
    cards.forEach(card => card.classList.toggle("is-away", card.dataset.day !== shown));
    const bar = $("matchDays"), key = shown + "|" + live.length + "|" + order.map(day => dayLabel(day) + days.get(day)).join("|");
    show(bar, order.length > 1);
    show($("bestHead"), cards.length > 0);
    put($("bestCount"), String(cards.length));
    if (bar.dataset.key !== key) {
      bar.dataset.key = key;
      const left = bar.scrollLeft;
      bar.replaceChildren(...order.map(day => {
        const chip = element("button", "", dayLabel(day));
        chip.type = "button";
        chip.setAttribute("aria-pressed", String(day === shown));
        if (day === today && live.length) chip.prepend(element("i", "chip-live"));
        chip.append(element("b", "", String(days.get(day))));
        chip.addEventListener("click", () => { chosenDay = day; matches(); toTop(); });
        return chip;
      }));
      bar.scrollLeft = left;
    }
    return { cards, live, next, bet };
  }

  // Makes "copy" identical to "source" and touches only what differs, so logos and the pulsing dot never restart.
  function mirror(source, copy) {
    if (source.nodeType !== 1) { if (copy.nodeValue !== source.nodeValue) copy.nodeValue = source.nodeValue; return; }
    Array.from(copy.attributes).forEach(({ name }) => { if (!source.hasAttribute(name)) copy.removeAttribute(name); });
    Array.from(source.attributes).forEach(({ name, value }) => {
      const wanted = name === "class" ? value.split(/\s+/).filter(item => item !== "is-away").join(" ") : value;
      if (copy.getAttribute(name) !== wanted) copy.setAttribute(name, wanted);
    });
    const from = Array.from(source.childNodes), to = Array.from(copy.childNodes);
    from.forEach((node, index) => {
      if (!to[index]) copy.append(node.cloneNode(true));
      else if (to[index].nodeName !== node.nodeName) to[index].replaceWith(node.cloneNode(true));
      else mirror(node, to[index]);
    });
    to.slice(from.length).forEach(node => node.remove());
  }

  // The first tab: the bet until its money is out; without one, the match the bot takes next (the green one).
  let homeSource = null;
  function homeMatch({ live, next, bet }) {
    const byKickoff = next.slice().sort((a, b) =>
      Number(a.querySelector(".match-countdown").dataset.kickoff || Infinity) - Number(b.querySelector(".match-countdown").dataset.kickoff || Infinity));
    const choice = live.find(item => item.classList.contains("is-choice"));
    const card = homeSource = bet || choice || live[0] || byKickoff[0] || null;
    const root = $("homeMatchCard"), copy = root.firstElementChild;
    const label = $("homeMatchLabel"), order = bet && bet.classList.contains("is-order");
    put(label, bet ? order ? "Ordin de cumpărare pus" : "Pariul botului" : choice ? "Urmează să parieze" : live[0] ? "Primul din clasament" : "Următorul meci");
    label.classList.toggle("is-bet", Boolean(bet));
    label.classList.toggle("is-choice", Boolean(choice) && !bet);
    // The bet card says everything the position card does.
    $("positionCard").classList.toggle("is-shown", Boolean(bet));
    show($("homeMatchNone"), !card);
    if (!card) { if (copy) copy.remove(); return; }
    if (copy && copy.dataset.matchId === card.dataset.matchId) { mirror(card, copy); return; }
    const fresh = card.cloneNode(true);
    fresh.classList.remove("is-away");
    root.replaceChildren(fresh);
  }
  // Logos on a hidden tab are not loaded, so a broken one is noticed here first; the original then shows the initials.
  $("homeMatchCard").addEventListener("error", event => {
    const side = event.target.closest(".match-side"), name = side && (side.classList.contains("home") ? "home" : "away");
    const logo = name && homeSource && homeSource.querySelector("." + name + " .match-team-logo");
    if (logo && !logo.hidden && logo.getAttribute("src") === event.target.getAttribute("src")) logo.dispatchEvent(new Event("error"));
  }, true);

  function position({ live }) {
    const root = $("polymarketOpenPosition");
    const title = root.querySelector(".account-position-title");
    $("positionCard").classList.toggle("is-open", Boolean(title));
    // Without a bet the ring says it all; the details come back with the next one.
    show($("positionCard"), root.childElementCount > 0);
    const wanted = title ? plain(title.textContent) : "";
    const card = wanted && live.find(item => ["home", "away"].every(side => wanted.includes(plain(teamName(item, side)))));
    const minute = card && card.querySelector(".min-val");
    put($("positionLive"), card ? [minute ? minute.textContent : "", card.querySelector(".match-score").textContent].filter(Boolean).join("  ") : "");
  }

  function withdrawal() {
    const [, reserve, hours, wallet] = $("withdrawalSummary").textContent.split(" · ");
    const enabled = Boolean(wallet);
    const every = !hours ? "" : hours === "1h" ? "la fiecare oră" : "la fiecare " + parseInt(hours, 10) + " ore";
    const count = $("withdrawalCountdown"), time = count.hidden ? "" : count.querySelector("strong").textContent;
    const running = count.querySelector("small").textContent === "ÎN CURS";
    put($("withdrawalTitle"), enabled ? "Retragere în " + wallet : "Retragere automată");
    put($("withdrawalInfo"), running ? "Transfer în curs" : enabled ? "Păstrează " + reserve + ", " + every : "Tot ce trece de soldul păstrat pleacă automat în portofelul ales.");
    put($("withdrawalRowValue"), !reserve ? "—" : !enabled ? "oprită" : running ? "în curs" : time === "SE VERIFICĂ" ? "se verifică" : time || "pornită");
    $("withdrawalRowValue").classList.toggle("on", enabled);
  }

  // The euro amount is only shown: the server reads the rate every 6 hours; without a rate there is no amount.
  let euro = null, euroAsked = 0;
  async function loadEuro() {
    if (!$("loginOverlay").hidden || Date.now() - euroAsked < 6e5) return;
    euroAsked = Date.now();
    try {
      const response = await fetch("/api/v1/fx", { credentials: "same-origin", cache: "no-store" });
      const rate = response.ok ? (await response.json()).rate : null;
      euro = rate > 0 ? rate : null;
      sold();
    } catch (_) { /* the last rate stays */ }
  }

  // The balance itself is drawn by sold-inel.js; here only its value in euro.
  function sold() {
    const wallet = $("polymarketBalanceTotal"), synced = /\d/.test(wallet.textContent) && euro != null;
    show($("soldEuro"), synced);
    put($("soldEuro"), synced ? ((amountOf(wallet.textContent) + Number(wallet.dataset.inPlay || 0)) * euro).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €" : "");
    loadEuro();
  }

  function settings() {
    all("[data-from]").forEach(node => {
      const rule = $(node.dataset.from).closest("[data-setting]"), value = $(node.dataset.from).textContent;
      const unsaved = !rule.querySelector(".save").disabled;
      put(node, unsaved ? "nesalvat" : value === "Nelimitat" ? "tot soldul" : shortPrice(value).replace(" MIN", "'"));
      node.classList.toggle("warn", unsaved);
    });
    Object.entries(RULES).forEach(([name, rule]) => {
      const note = document.querySelector('[data-setting="' + name + '"] .bad');
      // app.js writes "—" for a draft it refuses; before the first data the value is "—" too.
      const refused = document.querySelector('[data-setting="' + name + '"] strong').textContent === "—" && $("headerDot").classList.contains("online") && $("maxBuyPriceValue").dataset.seen === "1";
      put(note, refused ? rule.bad : "");
      show(note, refused);
    });
    if ($("maxBuyPriceValue").textContent !== "—" && !$("maxBuyPriceValue").dataset.seen) $("maxBuyPriceValue").dataset.seen = "1";
    const everything = $("stakeSlider").value === "5001";
    $("stakeAll").setAttribute("aria-pressed", String(everything));
    $("stakeFixed").setAttribute("aria-pressed", String(!everything));
    show($("stakeRow"), !everything);
    const stakeNote = document.querySelector('[data-setting="stake"] .bad'), stakeBad = !everything && $("stakeCurrentValue").textContent === "—" && $("maxBuyPriceValue").dataset.seen === "1";
    put(stakeNote, stakeBad ? "O sumă întreagă, între 1 și 5.000 USDC." : "");
    show(stakeNote, stakeBad);

    const minute = number($("minuteInput").value), buy = number($("maxBuyPriceInput").value), sell = number($("minSellPriceInput").value);
    const chance = chanceAt(minute), need = 100 * buy / sell, odds = $("minuteOdds");
    const visible = chance != null && need > 0 && need <= 100;
    show(odds, visible);
    if (visible) {
      put(odds, "Încă 0–0 la minutul " + minute + ": mai cade gol în " + Math.round(chance) + "% din meciuri (λ de la 2.9). La prețurile tale ai nevoie de " + Math.round(need) + "%.");
      odds.classList.toggle("is-good", chance > need);
    }

    const options = all(".telegram-option-input");
    const master = $("telegramMasterToggle");
    const on = options.filter(input => input.checked).length;
    const off = master.checked === false;
    put($("telegramRowValue"), master.disabled ? "—" : off ? "oprite" : on === options.length ? "toate" : on + " din " + options.length);
    $("telegramRowValue").classList.toggle("warn", off);

    const services = all("#connectivityContent .connection-status");
    const down = services.filter(node => !node.classList.contains("online"));
    // Right after a restart the services are only "not checked yet": that is not an alert.
    const names = down.filter(node => !["NEVERIFICAT", "UNKNOWN"].includes(node.textContent))
      .map(node => node.previousElementSibling.textContent);
    put($("connectionsRowValue"), !services.length ? "—" : (services.length - down.length) + " din " + services.length);
    $("connectionsRowValue").classList.toggle("warn", down.length > 0);
    $("connectionsRowValue").classList.toggle("on", services.length > 0 && !down.length);
    show($("homeAlert"), names.length > 0);
    put($("homeAlert"), names.length ? "Fără conexiune: " + names.join(", ") : "");
  }

  // One card per bet instead of one row per fill. app.js lists the last 20 operations, newest first.
  function history() {
    const rows = all(".history-row", $("historyList")), root = $("bets");
    const key = rows.map(row => row.textContent).join("|");
    if (root.dataset.key === key) return;
    root.dataset.key = key;
    const bets = new Map();
    rows.forEach(row => {
      const name = row.querySelector("strong").textContent, [kind, when = ""] = row.querySelector(".history-main span").textContent.split(" · ");
      const result = row.querySelector(".history-result").textContent;
      if (!bets.has(name)) bets.set(name, { name, day: when.split(",")[0], profit: null, lines: new Map() });
      const bet = bets.get(name), gain = result.endsWith("$") ? amountOf(result) : null;
      if (gain != null) bet.profit = (bet.profit || 0) + gain;
      const line = bet.lines.get(kind) || { kind, when, times: 0, amount: 0 };
      line.times += 1;
      if (gain == null && Number.isFinite(amountOf(result))) line.amount += amountOf(result);
      bet.lines.set(kind, line);
    });
    const list = Array.from(bets.values());
    // With a full list the oldest bet may have lost some of its operations: it is shown, not added up.
    if (rows.length >= 20 && list.length > 1) list[list.length - 1].partial = true;
    const closed = list.filter(bet => bet.profit != null && !bet.partial);
    const total = closed.reduce((sum, bet) => sum + bet.profit, 0), won = closed.filter(bet => bet.profit > 0).length;
    show($("betsHero"), closed.length > 0);
    put($("betsTotal"), dollars(total)); tone($("betsTotal"), total);
    put($("betsLabel"), closed.length === 1 ? "Ultimul pariu" : "Ultimele " + closed.length + " pariuri");
    put($("betsInfo"), won + " din " + closed.length + (won === 1 ? " câștigat" : " câștigate"));

    const short = time => new Date(time).toLocaleString("ro-RO", { ...zone, day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).split(",")[0];
    const today = short(Date.now()), yesterday = short(Date.now() - 864e5);
    const verbs = { "Cumpărare": "Cumpărat", "Vânzare": "Vândut", "Încasare": "Încasat", "Pierdut": "Pierdut" };
    root.replaceChildren();
    let day = null, group = null;
    list.forEach(bet => {
      if (bet.day !== day) {
        day = bet.day;
        root.append(element("h2", "group", day === today ? "Azi" : day === yesterday ? "Ieri" : day.replace(/\.$/, "")));
        group = element("div", "bet-group"); root.append(group);
      }
      const card = element("article", "bet"), head = element("div", "bet-head"), profit = element("b", "", bet.profit == null ? "deschis" : dollars(bet.profit));
      tone(profit, bet.profit || 0);
      head.append(element("strong", "", bet.name.replace(" vs ", " – ")), profit);
      card.append(head);
      Array.from(bet.lines.values()).reverse().forEach(line => {
        const text = element("p", "", (verbs[line.kind] || line.kind) + " ");
        const [date, hour = ""] = line.when.split(", ");
        text.append(element("b", "", (date === bet.day ? "" : date + " ") + hour));
        const extra = [line.amount ? line.amount.toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " USDC" : "", line.times > 1 ? "în " + line.times + " tranșe" : ""].filter(Boolean).join(" · ");
        if (extra) text.append(" · " + extra);
        card.append(text);
      });
      group.append(card);
    });
  }

  function sync() {
    header();
    const list = matches();
    homeMatch(list);
    position(list);
    withdrawal();
    sold();
    settings();
    history();
  }
  let queued = false;
  // Follows what app.js writes; put() and show() skip equal values, so this settles by itself.
  new MutationObserver(records => {
    // The running number and the ring change many times a second and nothing here depends on them.
    if (queued || records.every(({ target }) => $("soldCard").contains(target) && !target.id.startsWith("polymarket"))) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; sync(); });
  }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["class", "disabled", "hidden", "src"] });
  document.addEventListener("input", sync);
  sync();
})();
