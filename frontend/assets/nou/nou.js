// New interface: tabs and the summary on the first tab. Every command, saved setting and piece of
// data comes from app.js, shared with the main page (the bots: boti.js); this file only rearranges what app.js shows.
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
    type(input, String(Number(next.toFixed(rule.digits))).replace(".", input.type === "number" ? "." : ","));
  }));
  // "1.234,56 $" or "−0,48 $" as app.js writes them.
  const amountOf = value => Number(String(value).replace(/[^0-9,−-]/g, "").replace("−", "-").replace(",", "."));
  const amountText = value => value.toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $";
  const feeText = value => value >= 0.01 ? amountText(value) : value.toLocaleString("ro-RO", { maximumSignificantDigits: 1 }) + " $";
  const dollars = value => (value > 0 ? "+" : value < 0 ? "−" : "") + amountText(Math.abs(value));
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
    const cards = all(".next-match", $("nextMatchDetails"));
    cards.forEach(card => {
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
    return { cards, live, next };
  }

  // The first tab, under the bots: the match that is taken next (the green one), in one line.
  function homeMatch({ live, next }) {
    const byKickoff = next.slice().sort((a, b) =>
      Number(a.querySelector(".match-countdown").dataset.kickoff || Infinity) - Number(b.querySelector(".match-countdown").dataset.kickoff || Infinity));
    const choice = live.find(item => item.classList.contains("is-choice")), card = choice || live[0] || byKickoff[0] || null;
    const text = selector => { const node = card && card.querySelector(selector); return node ? node.textContent.trim() : ""; };
    put($("homeMatchLabel"), choice ? "Urmează să parieze" : live[0] ? "Primul din clasament" : "Următorul meci");
    $("homeMatchLabel").classList.toggle("is-choice", Boolean(choice));
    put($("homeMatchName"), card ? teamName(card, "home") + " – " + teamName(card, "away") : "Niciun meci live acum");
    const points = text(".match-average"), told = text(".min-val") || text(".match-countdown"), minute = /(\d+(?:\+\d+)?)'/.exec(told);
    const info = !card ? "" : !live.includes(card) ? [text(".match-date-day"), text(".match-date-time")].filter(Boolean).join(", ") :
      [minute ? "minutul " + minute[1] : told, /^\d+$/.test(points) ? points + (points === "1" ? " punct" : " puncte") + " în ultimele 10 minute" : ""].filter(Boolean).join(" · ");
    put($("homeMatchInfo"), info); show($("homeMatchInfo"), Boolean(info));
    const price = card && live.includes(card) ? card.querySelector(".match-price") : null;
    put($("homeMatchPrice"), price ? price.textContent.trim() : "");
    $("homeMatchPrice").classList.toggle("is-hit", Boolean(price) && price.classList.contains("is-hit"));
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
      put(node, unsaved ? "nesalvat" : value.replace(" MIN", "'"));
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

  // One bet out of its operations, given newest first. It stays on the day it was bought: that of its first
  // purchase, or of its oldest operation when the purchase is no longer in the list. The last bought is the first.
  function betsOf(operations) {
    const bets = new Map();
    operations.forEach(({ name, bot, kind, when, at, gain, amount, fee }) => {
      if (!bets.has(name)) bets.set(name, { name, bot, profit: null, lines: new Map() });
      const bet = bets.get(name), bought = kind === "Cumpărare";
      if (bought || !bet.bought) Object.assign(bet, { bought, at, day: when.split(",")[0] });
      if (gain != null) { bet.profit = (bet.profit || 0) + gain; bet.closedAt = bet.closedAt || at; }
      const line = bet.lines.get(kind) || { kind, when, times: 0, amount: 0, fee: 0 };
      line.times += 1; line.amount += amount; line.fee += fee;
      bet.lines.set(kind, line);
    });
    return Array.from(bets.values()).sort((a, b) => a.at < b.at ? 1 : a.at > b.at ? -1 : 0);
  }

  // First tab: the last bets that ended, the newest on the right, and what today brought, with the fees.
  let endedBets = [];
  function lastBets() {
    const byEnd = endedBets.slice().sort((a, b) => a.closedAt < b.closedAt ? -1 : a.closedAt > b.closedAt ? 1 : 0), shown = byEnd.slice(-8);
    const today = byEnd.filter(bet => dayOf(bet.closedAt) === dayOf(Date.now())).reduce((sum, bet) => sum + bet.profit, 0);
    const key = shown.map(bet => bet.profit > 0 ? "w" : bet.profit < 0 ? "l" : "z").join("");
    show($("lastBets"), shown.length > 0);
    if ($("lastDots").dataset.key !== key) {
      $("lastDots").dataset.key = key;
      $("lastDots").replaceChildren(...Array.from(key, one => element("i", "is-" + one)));
    }
    put($("lastToday"), dollars(today)); tone($("lastToday"), today);
    const won = key.split("w").length - 1, spoken = "Ultimele " + shown.length + " pariuri: " + won + " câștigate, " + (key.split("l").length - 1) + " pierdute. Azi " + dollars(today) + ".";
    if ($("lastBets").getAttribute("aria-label") !== spoken) $("lastBets").setAttribute("aria-label", spoken);
  }

  // One card per bet instead of one row per fill. app.js lists the last 60 operations, newest first.
  function history() {
    const rows = all(".history-row", $("historyList")), root = $("bets");
    const key = rows.map(row => row.textContent).join("|");
    if (root.dataset.key === key) return;
    root.dataset.key = key;
    const list = betsOf(rows.map(row => {
      const [, kind, when = ""] = row.querySelector(".history-main span").textContent.split(" · ");
      const value = amountOf(row.querySelector(".history-result").textContent), { bot, at, closed, fee = 0 } = row.dataset;
      return { name: row.querySelector("strong").textContent, bot, kind, when, at, fee: Number(fee), gain: closed ? value : null, amount: !closed && Number.isFinite(value) ? value : 0 };
    }));
    // With a full list the oldest bet may have lost some of its operations: it is shown, not added up.
    if (rows.length >= 60 && list.length > 1) list[list.length - 1].partial = true;
    const closed = list.filter(bet => bet.profit != null && !bet.partial);
    endedBets = closed;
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
        const text = element("p", "", (bet.bot ? bet.bot + " · " : "") + (verbs[line.kind] || line.kind) + " ");
        const [date, hour = ""] = line.when.split(", ");
        text.append(element("b", "", (date === bet.day ? "" : date + " ") + hour));
        const extra = [line.amount ? amountText(line.amount) : "", line.times > 1 ? "în " + line.times + " tranșe" : "", line.fee > 0 ? "taxă " + feeText(line.fee) : ""].filter(Boolean).join(" · ");
        if (extra) text.append(" · " + extra);
        card.append(text);
      });
      if (!bet.bot) card.append(element("p", "bet-before", "înainte de cei trei boți"));
      group.append(card);
    });
  }

  function sync() {
    header();
    const list = matches();
    homeMatch(list);
    withdrawal();
    sold();
    settings();
    history();
    lastBets();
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
