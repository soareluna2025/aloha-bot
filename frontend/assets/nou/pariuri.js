// The bets: how the money went from one to the next, what the wins brought against what the losses took,
// and each bet with its two teams. It only shows the operations app.js has read; it asks for nothing and sends nothing.
window.AlohaBets = (() => {
  "use strict";
  const LISTED = 60;  // as many operations as the server sends (OPERATIONS_SHOWN)
  const $ = id => document.getElementById(id), { crest, setCrest, name } = window.AlohaTeam;
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const show = (node, visible) => { if (node.hidden === visible) node.hidden = !visible; };
  const element = (tag, className, content) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  };
  const zone = "Europe/Stockholm";
  const hour = time => new Date(time).toLocaleTimeString("ro-RO", { timeZone: zone, hour: "2-digit", minute: "2-digit" });
  const dayOf = time => new Date(time).toLocaleDateString("en-CA", { timeZone: zone });
  const plain = value => Math.abs(value).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $";
  const signed = value => (value >= 0.005 ? "+" : value <= -0.005 ? "−" : "") + plain(value);
  const count = (n, one, many) => n + " " + (n === 1 ? one : many);

  // One bet out of all its operations (newest first): several purchases and sales may belong to the same one.
  function betsOf(operations) {
    const bets = new Map();
    operations.forEach(item => {
      const key = item.bet || item.match_name || item.description || "Operațiune", at = item.timestamp_utc || "";
      if (!bets.has(key)) bets.set(key, { key, title: String(item.match_name || item.description || "Operațiune"), bot: item.bot || "", profit: null, cost: 0, fee: 0, sales: 0, end: "" });
      const bet = bets.get(key), gain = item.net_profit == null ? NaN : Number(item.net_profit);
      bet.fee += Number(item.fee) || 0;
      if (item.type === "BUY") { bet.cost += Number(item.amount) || 0; bet.bought = true; bet.at = at; } else if (!bet.bought) bet.at = at;
      if (Number.isFinite(gain)) {
        bet.profit = Math.round(((bet.profit || 0) + gain) * 100) / 100;
        bet.closedAt = bet.closedAt || at; bet.end = bet.end || item.type;
        if (item.type === "SELL") bet.sales += 1;
      }
    });
    return Array.from(bets.values()).sort((a, b) => a.at < b.at ? 1 : a.at > b.at ? -1 : 0);
  }

  const drawing = window.AlohaPupitru.flow($("flowCanvas"), $("flowLine"), $("flowScale"));
  const rows = new Map();
  let closed = [], line = [], openKey = "", drawn = "";

  function teamsOf(bet, teams) {
    const known = teams[bet.key];
    if (known) return [known.home, known.away];
    const [home, ...away] = bet.title.split(" vs ");
    return [{ name: home }, { name: away.join(" vs ") }];
  }
  function summary() {
    const total = closed.reduce((sum, bet) => sum + bet.profit, 0), won = closed.filter(bet => bet.profit > 0), lost = closed.filter(bet => bet.profit <= 0);
    const plus = won.reduce((sum, bet) => sum + bet.profit, 0), minus = -lost.reduce((sum, bet) => sum + bet.profit, 0);
    show($("betsHero"), closed.length > 0);
    put($("betsLabel"), closed.length === 1 ? "ultimul" : "ultimele " + closed.length);
    put($("betsTotal"), signed(total));
    $("betsTotal").classList.toggle("positive", total >= 0.005); $("betsTotal").classList.toggle("negative", total <= -0.005);
    put($("flowWon"), count(won.length, "câștigat", "câștigate")); put($("flowPlus"), signed(plus));
    put($("flowLost"), count(lost.length, "pierdut", "pierdute")); put($("flowMinus"), signed(-minus));
    line = closed.slice().sort((a, b) => a.closedAt < b.closedAt ? -1 : a.closedAt > b.closedAt ? 1 : 0);
    const start = drawing(line.map(bet => bet.profit), plus, minus);
    // The words stand on the side of the first line where the thread is not.
    const under = start < 0.86 && Boolean(line[0]) && line[0].profit > 0;
    $("flowStart").style.top = "calc(10px + (100% - 20px) * " + start.toFixed(3) + (under ? " + 8px)" : " - 24px)");
    $("flowStart").classList.toggle("is-right", start >= 0.86);
  }
  function row(bet, teams) {
    const [home, away] = teamsOf(bet, teams), open = openKey === bet.key, won = bet.profit > 0;
    const root = element("button", "bet " + (bet.profit == null ? "is-open" : won ? "is-won" : "is-lost")), duel = element("span", "duel"), left = element("span", "duel-side is-home"), right = element("span", "duel-side"), one = crest("is-mid"), two = crest("is-mid");
    root.type = "button"; root.setAttribute("aria-expanded", String(open));
    setCrest(one, home); setCrest(two, away);
    left.append(name(home), one);
    if (away.name) right.append(two, name(away));
    duel.append(left, element("b", "bet-sum", bet.profit == null ? "deschis" : signed(bet.profit)), right);
    root.append(duel, element("small", "", (bet.at ? hour(bet.at) : "—") + (bet.closedAt ? " → " + endOf(bet) : "")));
    const more = element("span", "bet-more");
    const end = bet.profit == null ? "Încă deschis" : bet.end === "LOST" ? "Final 0–0, pierdut tot" : bet.end === "REDEEM" && bet.profit < 0 ? "Meci anulat, plătit cu 50¢ pe acțiune" : bet.end === "REDEEM" ? "Încasat după final" : bet.sales > 1 ? "Vândut în " + bet.sales + " tranșe" : "Vândut";
    [[bet.cost ? "Cumpărat cu " + plain(bet.cost) : "", bet.fee > 0 ? "taxe " + (bet.fee < 0.01 ? "sub 0,01 $" : plain(bet.fee)) : ""].filter(Boolean).join(" · "), end, bet.bot || "înainte de cei trei boți"]
      .forEach(text => { if (text) more.append(element("span", "", text)); });
    more.hidden = !open; root.append(more);
    root.addEventListener("click", () => choose(openKey === bet.key ? "" : bet.key));
    return { root, more };
  }
  // An end on another day than the bet shows its date too.
  const endOf = bet => (bet.at && dayOf(bet.at) !== dayOf(bet.closedAt) ? new Date(bet.closedAt).toLocaleDateString("ro-RO", { timeZone: zone, day: "numeric", month: "short" }) + " " : "") + hour(bet.closedAt);
  function choose(key) {
    openKey = key;
    rows.forEach((view, id) => { view.root.setAttribute("aria-expanded", String(id === key)); view.more.hidden = id !== key; });
  }
  function list(bets, teams) {
    const root = $("bets"), today = dayOf(Date.now()), yesterday = dayOf(Date.now() - 864e5);
    root.replaceChildren(); rows.clear();
    let day = null, group = null;
    bets.forEach(bet => {
      const own = bet.at ? dayOf(bet.at) : "";
      if (own !== day) {
        day = own;
        const ended = bets.filter(other => other.profit != null && !other.partial && (other.at ? dayOf(other.at) : "") === own), title = element("h2", "group bet-day");
        title.append(element("span", "", own === today ? "Azi" : own === yesterday ? "Ieri" : own ? new Date(bet.at).toLocaleDateString("ro-RO", { timeZone: zone, day: "numeric", month: "long" }) : "Fără dată"));
        if (ended.length > 1) { const sum = ended.reduce((all, other) => all + other.profit, 0); title.append(element("b", sum >= 0.005 ? "positive" : sum <= -0.005 ? "negative" : "", signed(sum))); }
        group = element("div", "bet-group"); root.append(title, group);
      }
      const view = row(bet, teams); rows.set(bet.key, view); group.append(view.root);
    });
  }

  // A tap on the thread opens the nearest bet and brings it into view.
  $("flowLine").addEventListener("click", event => {
    if (!line.length) return;
    const box = $("flowLine").getBoundingClientRect(), index = Math.round((event.clientX - box.left - 10) / Math.max(1, box.width - 20) * line.length) - 1;
    const view = rows.get(line[Math.min(line.length - 1, Math.max(0, index))].key), main = document.querySelector("main");
    if (!view) return;
    choose(line[Math.min(line.length - 1, Math.max(0, index))].key);
    const at = view.root.getBoundingClientRect(), page = $("bets").closest(".page"), scroller = page.scrollHeight > page.clientHeight + 1 && getComputedStyle(page).overflowY === "auto" ? page : main;
    scroller.scrollTop += at.top + at.height / 2 - window.innerHeight / 2;
  });

  document.addEventListener("aloha:dashboard", event => {
    const data = event.detail || {}, operations = Array.isArray(data.operations) ? data.operations : [], teams = data.bet_teams || {};
    const key = JSON.stringify([dayOf(Date.now()), operations.map(item => [item.bet, item.match_name, item.type, item.amount, item.net_profit, item.fee, item.timestamp_utc, item.bot]), teams]);
    if (key === drawn) return;
    drawn = key;
    const bets = betsOf(operations);
    // With a full list the oldest bet may have lost some of its operations: it is shown, not added up.
    if (operations.length >= LISTED && bets.length > 1) bets[bets.length - 1].partial = true;
    closed = bets.filter(bet => bet.profit != null && !bet.partial);
    if (openKey && !bets.some(bet => bet.key === openKey)) openKey = "";
    summary(); list(bets, teams);
  });
  return { ended: () => closed };
})();
