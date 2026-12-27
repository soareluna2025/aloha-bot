// Test page for the balance ring. Reads /api/v1/dashboard and /ws/dashboard; besides the login it sends
// nothing, so it cannot start, stop, buy or sell.
(() => {
  "use strict";
  const $ = id => document.getElementById(id), sold = window.AlohaSold;
  const put = (id, value) => { if ($(id).textContent !== value) $(id).textContent = value; };

  // Example data, only after a button is pressed.
  let demo = false, storyTimers = [], snapshot = null, view = {};
  const draw = (next, slow) => { view = next; sold.show(next, slow); };
  const SHARES = 56.82, CASH = 0.12;
  const example = (mode, minute, price, extra) => ({
    mode, minute, price, held: mode === "live", home: mode === "idle" ? "" : "Echipa A", away: "Echipa B", score: "0 – 0", line: "Caut meciul potrivit",
    bought: 88, sellAt: 99, free: mode === "idle" ? 50.12 : CASH, inPlay: mode === "idle" ? 0 : SHARES * price / 100,
    total: mode === "idle" ? 50.12 : CASH + SHARES * price / 100, ...extra,
  });
  const DEMO = {
    idle() { draw(example("idle", 0, 88)); sold.say(""); },
    bet() { draw(example("live", 23, 88)); sold.say(""); },
    move(minute, price) { draw(example("live", minute, price)); },
    shot() { if (view.mode !== "live") DEMO.bet(); sold.ring.pulse(1); sold.say("Șut pe poartă"); },
    corner() { if (view.mode !== "live") DEMO.bet(); sold.ring.pulse(0.6); sold.say("Corner"); },
    goal() {
      if (view.mode !== "live") DEMO.bet();
      const end = CASH + SHARES * 0.99;
      view = example("won", view.minute, 99, { score: "1 – 0", free: end, inPlay: 0, total: end, profit: end - 50.12 });
      sold.goal(view); sold.say("Vândut la 99¢", true, true);
    },
    nil() { draw(example("lost", 90, 0, { free: CASH, total: CASH }), true); sold.say(""); },
  };
  function press(name) {
    storyTimers.forEach(window.clearTimeout); storyTimers = [];
    sold.reset();
    demo = name !== "real";
    put("source", demo ? "Probă, sume de exemplu" : "Date reale");
    $("real").hidden = !demo;
    if (!demo) { if (snapshot) sold.read(snapshot); else draw({ mode: "idle", line: "Aștept datele botului", total: null }); return; }
    document.querySelector("main").scrollTop = 0; window.scrollTo(0, 0);
    if (name !== "story") { DEMO[name](); return; }
    DEMO.idle();
    [[1500, "bet"], [2300, "move", 31, 87], [3000, "move", 38, 86], [3000, "shot"], [3900, "move", 45, 84], [4300, "corner"], [5000, "move", 53, 82], [5600, "move", 61, 81], [5700, "shot"], [6900, "goal"]]
      .forEach(([after, action, ...values]) => storyTimers.push(window.setTimeout(() => DEMO[action](...values), after)));
  }
  document.querySelectorAll("[data-demo]").forEach(button => button.addEventListener("click", () => press(button.dataset.demo)));

  function link(online, label) {
    $("dot").className = "state-dot " + (online ? "online" : "offline");
    put("link", label);
  }
  function receive(data) { snapshot = data; if (!demo) sold.read(data); }
  let socket = null, retry = 1000;
  async function load() {
    try {
      const response = await fetch("/api/v1/dashboard", { credentials: "same-origin", cache: "no-store" });
      $("login").hidden = response.status !== 401;
      if (response.status === 401) { link(false, "Neconectat"); if (!snapshot && !demo) draw({ mode: "idle", line: "Apasă un buton de probă", total: null }); return; }
      if (!response.ok) throw new Error();
      link(true, "Conectat");
      receive(await response.json());
      if (!socket) listen();
    } catch (_) { link(false, "Fără conexiune"); }
  }
  function listen() {
    socket = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/dashboard");
    socket.addEventListener("message", event => {
      let message; try { message = JSON.parse(event.data); } catch (_) { return; }
      retry = 1000; link(true, "Conectat");
      if (message && message.data && typeof message.data === "object") receive(message.data);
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
    const { fps, level, calm } = sold.ring.info();
    put("speed", calm ? "mișcare redusă" : (fps || "…") + " cadre/s" + (level ? " · redus " + level : ""));
  }, 1000);
  window.setInterval(load, 15000);
  load();
})();
