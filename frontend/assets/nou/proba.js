// Test page for the balance ring. Reads /api/v1/dashboard and /ws/dashboard; besides the login it sends
// nothing, so it cannot start, stop, buy or sell.
(() => {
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

  // view: mode, home, away, score, line, minute, total, free, inPlay, bought, price, sellAt, profit
  let view = {}, holding = false, holdTimer = 0;
  function paint(slow) {
    const line = $("matchLine"), key = [view.home, view.score, view.away, view.line].join("|");
    if (line.dataset.key !== key) {
      line.dataset.key = key;
      if (view.home) {
        const score = document.createElement("b"); score.textContent = view.score || "–";
        line.replaceChildren(view.home, score, view.away);
      } else line.textContent = view.line || "";
    }
    line.className = "ring-top" + (view.home ? view.mode === "won" ? " is-goal" : "" : " is-quiet");
    $("prices").classList.toggle("is-away", view.mode === "idle");
    $("prices").classList.toggle("is-won", view.mode === "won");
    put("price", cents(view.price)); put("bought", cents(view.bought)); put("sellAt", cents(view.sellAt));
    put("free", known(view.free) ? two(view.free) : "—"); put("inPlay", known(view.inPlay) ? two(view.inPlay) : "—");
    // While "GOL!" is on the screen the balance stays still behind it.
    if (holding) return;
    const won = known(view.profit) && view.profit > 0;
    put("under", won ? "+" + two(view.profit) + " $" : view.mode === "lost" ? "Final 0–0" : view.mode === "live" && known(view.minute) ? view.minute + "'" : "");
    $("under").className = "ring-under" + (won ? " is-won" : view.mode === "lost" ? " is-lost" : "");
    ring.set(view.mode, view.minute);
    total(view.total, slow);
  }
  function release() { window.clearTimeout(holdTimer); holding = false; $("core").classList.remove("is-away"); }
  function explode() {
    release();
    holding = true;
    ring.set("won", view.minute);
    const wait = ring.goal();
    window.setTimeout(() => { if (holding) $("core").classList.add("is-away"); }, 250);
    holdTimer = window.setTimeout(() => { release(); paint(true); }, wait);
  }

  // Example data, only after a button is pressed.
  let demo = false, storyTimers = [];
  const SHARES = 56.82, CASH = 0.12;
  const example = (mode, minute, price, extra) => ({
    mode, minute, price, home: mode === "idle" ? "" : "Echipa A", away: "Echipa B", score: "0 – 0", line: "Caut meciul potrivit",
    bought: 88, sellAt: 99, free: mode === "idle" ? 50.12 : CASH, inPlay: mode === "idle" ? 0 : SHARES * price / 100,
    total: mode === "idle" ? 50.12 : CASH + SHARES * price / 100, ...extra,
  });
  const DEMO = {
    idle() { view = example("idle", 0, 88); paint(); say(""); },
    bet() { view = example("live", 23, 88); paint(); say(""); },
    move(minute, price) { view = example("live", minute, price); paint(); },
    shot() { if (view.mode !== "live") DEMO.bet(); ring.pulse(1); say("Șut pe poartă"); },
    corner() { if (view.mode !== "live") DEMO.bet(); ring.pulse(0.6); say("Corner"); },
    goal() {
      if (view.mode !== "live") DEMO.bet();
      const end = CASH + SHARES * 0.99;
      view = example("won", view.minute, 99, { score: "1 – 0", free: end, inPlay: 0, total: end, profit: end - 50.12 });
      explode(); paint(); say("Vândut la 99¢", true, true);
    },
    nil() { view = example("lost", 90, 0, { free: CASH, total: CASH }); paint(true); say(""); },
  };
  function press(name) {
    storyTimers.forEach(window.clearTimeout); storyTimers = [];
    release(); ring.stop();
    demo = name !== "real";
    put("source", demo ? "Probă, sume de exemplu" : "Date reale");
    $("real").hidden = !demo;
    if (!demo) { say(""); real = null; if (snapshot) read(snapshot); else { view = { mode: "idle", line: "Aștept datele botului", total: null }; paint(); } return; }
    document.querySelector("main").scrollTop = 0; window.scrollTo(0, 0);
    if (name !== "story") { DEMO[name](); return; }
    DEMO.idle();
    [[1500, "bet"], [2300, "move", 31, 87], [3000, "move", 38, 86], [3000, "shot"], [3900, "move", 45, 84], [4300, "corner"], [5000, "move", 53, 82], [5600, "move", 61, 81], [5700, "shot"], [6900, "goal"]]
      .forEach(([after, action, ...values]) => storyTimers.push(window.setTimeout(() => DEMO[action](...values), after)));
  }
  document.querySelectorAll("[data-demo]").forEach(button => button.addEventListener("click", () => press(button.dataset.demo)));

  // Real data. "real" remembers the open bet, to notice a goal, an attempt or the end of the bet.
  let snapshot = null, real = null;
  const size = item => Number(item.current_size != null ? item.current_size : item.size || 0);
  const worth = item => [item.current_value, item.currentValue, item.value].find(known);
  const closed = item => item.redeemable === true || item.archived === true ||
    ["REDEEMABLE", "RESOLVED", "SETTLED", "CLOSED", "REDEEMED", "CANCELLED"].includes(String(item.status || "").trim().toUpperCase());
  const goals = match => match && match.score && known(match.score.home) && known(match.score.away) ? Number(match.score.home) + Number(match.score.away) : null;
  const name = team => team && typeof team === "object" ? team.name || "" : String(team || "");

  function read(data) {
    snapshot = data;
    if (demo) return;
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
        ...base, mode: real.goals > 0 ? "won" : "live", minute: real.minute, sellAt,
        home: match ? name(match.home) : "", away: match ? name(match.away) : "", line: title,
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
        view = { ...real.view, ...base, mode: lost ? "lost" : "won", profit }; paint(true);
        return;
      }
      real = null;
    } else if (real && all == null) return;
    const state = String((data.bot || {}).state || "");
    view = { ...base, mode: "idle", minute: 0, line: ["running", "active", "started"].includes(state) ? "Caut meciul potrivit" : state === "stopped" ? "Botul este oprit" : "Fără pariu deschis" };
    paint();
  }

  function link(online, label) {
    $("dot").className = "state-dot " + (online ? "online" : "offline");
    put("link", label);
  }
  let socket = null, retry = 1000;
  async function load() {
    try {
      const response = await fetch("/api/v1/dashboard", { credentials: "same-origin", cache: "no-store" });
      $("login").hidden = response.status !== 401;
      if (response.status === 401) { link(false, "Neconectat"); if (!snapshot && !demo) { view = { mode: "idle", line: "Apasă un buton de probă" , total: null }; paint(); } return; }
      if (!response.ok) throw new Error();
      link(true, "Conectat");
      read(await response.json());
      if (!socket) listen();
    } catch (_) { link(false, "Fără conexiune"); }
  }
  function listen() {
    socket = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/dashboard");
    socket.addEventListener("message", event => {
      let message; try { message = JSON.parse(event.data); } catch (_) { return; }
      retry = 1000; link(true, "Conectat");
      if (message && message.data && typeof message.data === "object") read(message.data);
    });
    socket.addEventListener("close", () => { window.setTimeout(() => { socket = null; load(); }, retry); retry = Math.min(retry * 2, 30000); });
  }
  $("login").addEventListener("submit", async event => {
    event.preventDefault();
    const password = $("password").value; $("password").value = "";
    try {
      const response = await fetch("/api/v1/auth/login", { method: "POST", credentials: "same-origin", cache: "no-store", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password }) });
      put("loginNote", response.ok ? "" : response.status === 401 ? "Parolă incorectă." : response.status === 429 ? "Prea multe încercări. Încearcă mai târziu." : "Nu merge acum.");
      if (response.ok) load();
    } catch (_) { put("loginNote", "Fără conexiune."); }
  });
  window.setInterval(() => {
    const { fps, level, calm } = ring.info();
    put("speed", calm ? "mișcare redusă" : fps + " cadre/s" + (level ? " · redus " + level : ""));
  }, 1000);
  window.setInterval(load, 15000);
  load();
})();
