// The balance inside the ring: what the numbers say and when the goal explodes. Used by the first tab
// (index.html, fed by app.js through "aloha:dashboard") and by the test page (proba.js).
// It only shows; it sends nothing.
window.AlohaSold = (() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const ring = window.AlohaInel($("ring"), $("burst"));
  const put = (id, value) => { if ($(id).textContent !== value) $(id).textContent = value; };
  const known = value => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));
  const two = value => Number(value).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const cents = value => known(value) ? Number(value).toLocaleString("ro-RO", { maximumFractionDigits: 1 }) + "¢" : "—";

  // The number on the screen runs to the new balance instead of jumping.
  let shown = null, running = 0;
  function write(value) {
    shown = value;
    const label = value == null ? "—" : two(value);
    put("total", label);
    $("total").className = "ring-value" + (label.length > 9 ? " is-longer" : label.length > 6 ? " is-long" : "");
  }
  function total(value, slow) {
    window.cancelAnimationFrame(running);
    if (value == null || shown == null || Math.abs(value - shown) < 0.005) { write(value); return; }
    const from = shown, start = performance.now(), length = slow ? 1100 : 350;
    const move = time => {
      const part = Math.min(1, Math.max(0, (time - start) / length));
      write(from + (value - from) * (1 - Math.pow(1 - part, 3)));
      if (part < 1) running = window.requestAnimationFrame(move);
    };
    running = window.requestAnimationFrame(move);
  }

  let eventTimer = 0;
  function say(message, won, stays) {
    window.clearTimeout(eventTimer);
    put("event", message);
    $("event").className = "ring-event" + (won ? " is-won" : "");
    if (message && !stays) eventTimer = window.setTimeout(() => put("event", ""), 2500);
  }

  // A team: its crest, or its first letters when there is none, as on the match cards.
  function side(team, logo) {
    const box = document.createElement("span"), letters = document.createElement("i"), label = document.createElement("span");
    letters.textContent = team.trim().slice(0, 3).toUpperCase(); label.textContent = team;
    box.append(letters, label);
    if (logo) {
      const crest = document.createElement("img");
      crest.alt = ""; crest.referrerPolicy = "no-referrer";
      crest.addEventListener("load", () => letters.replaceWith(crest), { once: true });
      crest.src = logo;
    }
    return box;
  }

  // view: mode, held (shares in the account), home, homeLogo, away, score, line, minute, total, free, inPlay, bought, price, sellAt, profit
  let view = {}, holding = false, holdTimer = 0;
  function paint(slow) {
    const line = $("matchLine"), key = [view.home, view.away, view.homeLogo, view.awayLogo, view.line].join("|");
    if (line.dataset.key !== key) {
      line.dataset.key = key;
      if (view.home) line.replaceChildren(side(view.home, view.homeLogo), document.createElement("b"), side(view.away, view.awayLogo));
      else line.textContent = view.line || "";
    }
    if (view.home) { const score = line.querySelector("b"); if (score.textContent !== (view.score || "–")) score.textContent = view.score || "–"; }
    line.className = "ring-top" + (view.home ? " is-match" : "") + (view.mode === "won" ? " is-goal" : view.mode === "idle" ? " is-quiet" : "");
    $("prices").classList.toggle("is-away", view.mode === "idle");
    // On the first tab the match and the prices of each bet are on the card of its bot (boti.js).
    $("prices").classList.toggle("is-off", view.mode !== "idle" && !view.home);
    $("prices").classList.toggle("is-won", view.mode === "won");
    put("price", cents(view.price)); put("bought", cents(view.bought)); put("sellAt", cents(view.sellAt));
    if ($("soldSplit")) $("soldSplit").classList.toggle("is-off", !(view.inPlay >= 0.01));
    put("free", known(view.free) ? two(view.free) : "—"); put("inPlay", known(view.inPlay) ? two(view.inPlay) : "—");
    // While "GOL!" is on the screen the balance stays still behind it.
    if (holding) return;
    const won = known(view.profit) && view.profit > 0;
    put("under", won ? "+" + two(view.profit) + " $" : view.mode === "lost" ? "Final 0–0" : view.mode === "live" && view.minute > 0 && !view.several ? view.minute + "'" : "");
    $("under").className = "ring-under" + (won ? " is-won" : view.mode === "lost" ? " is-lost" : "");
    ring.set(view.mode, view.minute, view.held);
    total(view.total, slow);
  }
  function release() { window.clearTimeout(holdTimer); holding = false; $("core").classList.remove("is-away"); }
  function explode() {
    release();
    holding = true;
    ring.set("won", view.minute, view.held);
    const wait = ring.goal();
    window.setTimeout(() => { if (holding) $("core").classList.add("is-away"); }, 250);
    holdTimer = window.setTimeout(() => { release(); paint(true); }, wait);
  }

  // Real data. "followed" remembers the bet of each bot, to notice a goal, an attempt or the end of the bet;
  // "ended" keeps the finished ones for a minute.
  let followed = new Map(), ended = [], had = "";
  // On the first tab every bot has its own ring (boti.js) with the minute of its match: the big one shows
  // how the account is shared, and turns green only for a goal.
  let shared = false;
  const size = item => Number(item.current_size != null ? item.current_size : item.size || 0);
  const worth = item => [item.current_value, item.currentValue, item.value].find(known);
  const closed = item => item.redeemable === true || item.archived === true ||
    ["REDEEMABLE", "RESOLVED", "SETTLED", "CLOSED", "REDEEMED", "CANCELLED"].includes(String(item.status || "").trim().toUpperCase());
  const goals = match => match && match.score && known(match.score.home) && known(match.score.away) ? Number(match.score.home) + Number(match.score.away) : null;
  const together = names => names.length < 2 ? names.join("") : names.slice(0, -1).join(", ") + " și " + names[names.length - 1];

  // One bet, as it is now. Returns true when its goal has just come.
  function follow(bot) {
    const bet = bot.bet, match = bet.match || null, now = goals(match), action = match && match.action || {};
    let one = followed.get(bot.id);
    if (!one || one.title !== bet.name) {
      // What the bot had gained before this bet: the shares are counted at what they cost.
      one = { title: bet.name, goals: now, shots: action.shots_on_target, corners: action.corners, start: Number(bot.earned_usdc) - Number(bet.value_usdc) + Number(bet.cost_usdc) };
      followed.set(bot.id, one);
    }
    one.bot = bot.name;
    const goal = one.goals === 0 && now > 0;
    if (known(action.shots_on_target) && known(one.shots) && action.shots_on_target > one.shots && !now) { ring.pulse(1); say(bot.name + " · Șut pe poartă"); }
    else if (known(action.corners) && known(one.corners) && action.corners > one.corners && !now) { ring.pulse(0.6); say(bot.name + " · Corner"); }
    if (now != null) one.goals = now;
    one.shots = action.shots_on_target; one.corners = action.corners;
    if (match && known(match.elapsed_minute)) one.minute = Number(match.elapsed_minute);
    return goal;
  }

  function read(data) {
    const account = (data.polymarket_account || {}).account_data || {}, balance = account.balance || {}, positions = account.positions || {};
    const items = (Array.isArray(positions.items) ? positions.items : [])
      .filter(item => size(item) > 0 && (!closed(item) || (item.redeemable === true && Number(worth(item) || 0) > 0)));
    const inPlay = items.reduce((sum, item) => sum + Number(known(worth(item)) ? worth(item) : NaN), 0);
    const cash = balance.status === "synced" && known(balance.total) ? Number(balance.total) : null;
    const all = cash != null && positions.status === "synced" && Number.isFinite(inPlay) ? cash + inPlay : null;
    const base = { free: known(balance.available) ? balance.available : cash, inPlay: Number.isFinite(inPlay) ? inPlay : null, total: all };

    const bots = Array.isArray(data.bots) ? data.bots : [], open = bots.filter(bot => bot.bet && Number(bot.bet.shares) > 0);
    // A bet that is gone: only now, with the money back at its bot, is the gain shown.
    Array.from(followed).forEach(([id, one]) => {
      if (open.some(bot => bot.id === id && bot.bet.name === one.title)) return;
      const bot = bots.find(item => item.id === id), profit = bot && known(bot.earned_usdc) ? Number(bot.earned_usdc) - one.start : null;
      followed.delete(id);
      ended.push({ id, bot: one.bot, profit, minute: one.minute, goals: one.goals, at: Date.now() });
    });
    ended = ended.filter(one => Date.now() - one.at < 60000);
    const scored = open.filter(follow).map(bot => bot.name);
    const live = Array.from(followed.values()), waiting = live.filter(one => one.goals > 0).map(one => one.bot);
    const minute = Math.max(0, ...live.map(one => one.minute || 0));

    if (scored.length) {
      view = { ...base, held: true, mode: "won", minute, line: "" };
      say("Gol pentru " + together(scored) + ", aștept vânzarea", true, true);
      explode(); paint();
      return;
    }
    if (ended.length) {
      const gained = ended.filter(one => one.profit > 0), lost = ended.filter(one => one.profit < 0 && !(one.goals > 0));
      const sum = ended.reduce((total, one) => total + (one.profit || 0), 0), key = ended.map(one => one.bot + one.at).join("|");
      view = { ...base, held: shared ? waiting.length > 0 : live.length > 0, mode: lost.length && !gained.length ? live.length ? "live" : "lost" : "won", several: shared || live.length > 1, minute: minute || ended[ended.length - 1].minute, line: "", profit: sum };
      if (had !== key) {
        had = key;
        say([gained.length ? together(gained.map(one => one.bot)) + (gained.length > 1 ? " au câștigat" : " a câștigat") : "",
          lost.length ? together(lost.map(one => one.bot)) + (lost.length > 1 ? " au pierdut" : " a pierdut") : ""].filter(Boolean).join(", ") || "Pariu încheiat", gained.length > 0, true);
      }
      paint(true);
      return;
    }
    if (had) { had = ""; say(""); }
    if (live.length) {
      view = { ...base, held: !shared || waiting.length > 0, mode: waiting.length ? "won" : "live", minute, several: shared || live.length > 1, line: "" };
      if (waiting.length) say("Gol pentru " + together(waiting) + ", aștept vânzarea", true, true);
      paint();
      return;
    }
    const state = String((data.bot || {}).state || "");
    view = { ...base, mode: "idle", minute: 0, line: ["running", "active", "started"].includes(state) ? "Caut meciul potrivit" : state === "stopped" ? "Botul este oprit" : "Fără pariu deschis" };
    paint();
  }

  document.addEventListener("aloha:dashboard", event => read(event.detail));
  return {
    read, say, ring,
    share(parts) { shared = true; ring.split(parts); },
    // The bet of a bot that ended in the last minute: { profit, goals }.
    result(id) { return ended.filter(one => one.id === id).pop() || null; },
    show(next, slow) { view = next; paint(slow); },
    goal(next) { view = next; explode(); paint(); },
    reset() { release(); ring.stop(); say(""); followed = new Map(); ended = []; had = ""; },
  };
})();
