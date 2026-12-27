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
  const plain = value => String(value || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();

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
    $("prices").classList.toggle("is-won", view.mode === "won");
    put("price", cents(view.price)); put("bought", cents(view.bought)); put("sellAt", cents(view.sellAt));
    if ($("soldSplit")) $("soldSplit").classList.toggle("is-off", !(view.inPlay >= 0.01));
    put("free", known(view.free) ? two(view.free) : "—"); put("inPlay", known(view.inPlay) ? two(view.inPlay) : "—");
    // While "GOL!" is on the screen the balance stays still behind it.
    if (holding) return;
    const won = known(view.profit) && view.profit > 0;
    put("under", won ? "+" + two(view.profit) + " $" : view.mode === "lost" ? "Final 0–0" : view.mode === "live" && known(view.minute) ? view.minute + "'" : "");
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

  // Real data. "real" remembers the open bet, to notice a goal, an attempt or the end of the bet.
  let real = null;
  const size = item => Number(item.current_size != null ? item.current_size : item.size || 0);
  const worth = item => [item.current_value, item.currentValue, item.value].find(known);
  const closed = item => item.redeemable === true || item.archived === true ||
    ["REDEEMABLE", "RESOLVED", "SETTLED", "CLOSED", "REDEEMED", "CANCELLED"].includes(String(item.status || "").trim().toUpperCase());
  const goals = match => match && match.score && known(match.score.home) && known(match.score.away) ? Number(match.score.home) + Number(match.score.away) : null;
  const crest = team => team && typeof team === "object" ? String(team.logo || team.logo_url || "") : "";
  const name = team => team && typeof team === "object" ? team.name || "" : String(team || "");

  function read(data) {
    const account = (data.polymarket_account || {}).account_data || {}, balance = account.balance || {}, positions = account.positions || {};
    const settings = data.bot_settings || {}, matches = Array.isArray(data.selected_matches) ? data.selected_matches : [];
    const items = (Array.isArray(positions.items) ? positions.items : []).filter(item => size(item) > 0);
    const open = items.find(item => !closed(item)), waiting = items.find(item => item.redeemable === true && Number(worth(item) || 0) > 0);
    const counted = items.filter(item => !closed(item) || item === waiting);
    const inPlay = counted.reduce((sum, item) => sum + Number(known(worth(item)) ? worth(item) : NaN), 0);
    const cash = balance.status === "synced" && known(balance.total) ? Number(balance.total) : null;
    const all = cash != null && positions.status === "synced" && Number.isFinite(inPlay) ? cash + inPlay : null;
    const base = { free: known(balance.available) ? balance.available : cash, inPlay: Number.isFinite(inPlay) ? inPlay : null, total: all };
    const sellAt = known(settings.min_sell_price_cents_x100) ? settings.min_sell_price_cents_x100 / 100 : null;

    if (open) {
      const title = String(open.eventTitle || open.event_title || open.title || open.market_title || "Pariu deschis"), wanted = plain(title);
      const match = matches.find(item => [item.home, item.away].every(team => name(team) && wanted.includes(plain(name(team)))));
      const now = goals(match), action = match && match.action || {};
      const invested = [open.total_cost_usdc, open.initialValue, open.initial_value, open.entry_cost_usdc, open.cost].find(known);
      if (!real || real.title !== title) real = { title, goals: now, shots: action.shots_on_target, corners: action.corners };
      if (cash != null && known(invested)) real.start = cash + Number(invested);
      const goal = real.goals === 0 && now > 0;
      if (known(action.shots_on_target) && known(real.shots) && action.shots_on_target > real.shots && !now) { ring.pulse(1); say("Șut pe poartă"); }
      else if (known(action.corners) && known(real.corners) && action.corners > real.corners && !now) { ring.pulse(0.6); say("Corner"); }
      if (now != null) real.goals = now;
      real.shots = action.shots_on_target; real.corners = action.corners;
      const shares = size(open), value = worth(open);
      if (match && known(match.elapsed_minute)) real.minute = Number(match.elapsed_minute);
      real.view = {
        ...base, held: true, mode: real.goals > 0 ? "won" : "live", minute: real.minute, sellAt,
        home: match ? name(match.home) : "", away: match ? name(match.away) : "", line: title,
        homeLogo: match ? crest(match.home) : "", awayLogo: match ? crest(match.away) : "",
        score: now != null ? match.score.home + " – " + match.score.away : "",
        price: shares > 0 && known(value) ? value / shares * 100 : null, bought: shares > 0 && known(invested) ? invested / shares * 100 : null,
      };
      view = real.view;
      if (goal) { say("Aștept vânzarea", true, true); explode(); }
      paint();
      return;
    }
    // The bet is gone from the account: only now, with the money back, is the gain shown.
    if (real && real.view && all != null) {
      const profit = known(real.start) ? all - real.start : null, lost = profit != null && profit < 0 && !(real.goals > 0);
      if (!real.closedAt) { real.closedAt = Date.now(); say(lost ? "" : "Pariu încheiat", true); }
      if (Date.now() - real.closedAt < 60000) {
        view = { ...real.view, ...base, held: false, mode: lost ? "lost" : "won", profit }; paint(true);
        return;
      }
      real = null;
    } else if (real && all == null) return;
    const state = String((data.bot || {}).state || "");
    view = { ...base, mode: "idle", minute: 0, line: ["running", "active", "started"].includes(state) ? "Caut meciul potrivit" : state === "stopped" ? "Botul este oprit" : "Fără pariu deschis" };
    paint();
  }

  document.addEventListener("aloha:dashboard", event => read(event.detail));
  return {
    read, say, ring,
    show(next, slow) { view = next; paint(slow); },
    goal(next) { view = next; explode(); paint(); },
    reset() { release(); ring.stop(); say(""); real = null; },
  };
})();
