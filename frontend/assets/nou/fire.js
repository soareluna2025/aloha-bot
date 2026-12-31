// The rings of the bots and the gold strands between them and the balance ring.
// It only draws: boti.js says what each bot is doing. Still while nothing happens; it moves for a few
// seconds when a bot starts, buys, sees a goal or gets its money back, then stops by itself.
window.AlohaFire = function (canvas, ring) {
  "use strict";
  const TAU = Math.PI * 2, PLAY = 2.8, MARKS = 45;
  const g = canvas.getContext("2d");
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  // rgb, strength of the ribbons, strength of the light inside
  const LOOKS = {
    off: ["150,116,40", 0.5, 0.05], wait: ["255,190,50", 0.8, 0.13], order: ["255,190,50", 0.9, 0.16],
    bet: ["255,190,50", 0.9, 0.24], goal: ["47,224,119", 0.95, 0.3], lost: ["255,90,104", 0.85, 0.2], problem: ["255,90,104", 0.85, 0.12],
  };
  // The same "random" numbers at every drawing, so that nothing jumps between two readings.
  const seed = n => { const v = Math.sin(n * 127.1 + 11.7) * 43758.5453; return v - Math.floor(v); };
  const clamp = value => Math.min(1, Math.max(0, value));

  let items = [], plays = new Map(), running = 0, width = 0, height = 0;

  function place() {
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return false;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    width = box.width; height = box.height;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, width, height);
    return box;
  }

  function circle(node, box) {
    const own = node.getBoundingClientRect();
    return { x: own.left - box.left + own.width / 2, y: own.top - box.top + own.height / 2, r: own.width / 2 };
  }

  // Two bundles leave the balance ring along its edge, cross and close around the ring of the bot.
  function strands(big, bot, index) {
    const side = Math.max(-1, Math.min(1, (bot.x - big.x) / big.r)), middle = 90 - 90 * side, spread = 28 - 5 * Math.abs(side);
    const scale = big.r / 146, lines = [];
    [[middle + spread, 1], [middle - spread, -1]].forEach(([angle, turn], bundle) => {
      for (let k = 0; k < 8; k++) {
        const a = (angle + (k - 3.5) * 2.6) / 180 * Math.PI, q = big.r + (k - 3.5) * 0.7;
        const x0 = big.x + q * Math.cos(a), y0 = big.y + q * Math.sin(a);
        let tx = Math.sin(a), ty = -Math.cos(a);
        if (ty < 0) { tx = -tx; ty = -ty; }
        const pull = (75 + k * 3.5) * scale, x3 = bot.x + turn * (bot.r + (k - 3.5) * 0.55), y3 = bot.y;
        const up = Math.min(95 + k * 3, (y3 - big.y) * 0.4);
        lines.push({ p: [x0, y0, x0 + tx * pull, y0 + ty * pull, x3, y3 - up, x3, y3], k, n: index * 100 + bundle * 10 + k });
      }
    });
    return lines;
  }
  const along = (p, t) => {
    const m = 1 - t, a = m * m * m, b = 3 * m * m * t, c = 3 * m * t * t, d = t * t * t;
    return [a * p[0] + b * p[2] + c * p[4] + d * p[6], a * p[1] + b * p[3] + c * p[5] + d * p[7]];
  };
  function dot(x, y, r, rgb, alpha) {
    g.fillStyle = "rgba(" + rgb + "," + alpha + ")";
    g.beginPath(); g.arc(x, y, r, 0, TAU); g.fill();
  }

  function drawStrands(lines, item, play) {
    const [rgb, strength] = LOOKS[item.look], off = item.look === "off", bright = item.look === "goal" ? "170,255,205" : "255,226,145";
    g.setLineDash(item.look === "order" ? [3, 5] : []);
    lines.forEach(({ p, k }) => {
      const alpha = strength * (off ? 0.42 : 0.62) * (0.55 + 0.06 * k);
      // Soft where it leaves the big ring, which moves under it.
      const paint = g.createLinearGradient(p[0], p[1], p[6], p[7]);
      paint.addColorStop(0, "rgba(" + rgb + ",0)"); paint.addColorStop(0.16, "rgba(" + rgb + "," + alpha + ")"); paint.addColorStop(1, "rgba(" + rgb + "," + alpha + ")");
      g.strokeStyle = paint; g.lineWidth = 0.75;
      g.beginPath(); g.moveTo(p[0], p[1]); g.bezierCurveTo(p[2], p[3], p[4], p[5], p[6], p[7]); g.stroke();
    });
    g.setLineDash([]);
    if (off || !item.live) return;
    lines.forEach(({ p, k, n }) => {
      if (k !== 1 && k !== 4 && k !== 6) return;
      for (let i = 0; i < 2; i++) {
        const [x, y] = along(p, 0.15 + 0.75 * seed(n * 3 + i));
        dot(x, y, 0.7 + seed(n * 5 + i) * 1.1, bright, 0.85);
      }
    });
    if (!play || play.kind === "shine") return;
    // The money on its way: down to the bot, or back up into the balance.
    lines.forEach(({ p, n }) => {
      for (let i = 0; i < 2; i++) {
        const t = (play.t - seed(n * 7 + i) * 1.3) / 1.1;
        if (t <= 0 || t >= 1) continue;
        const eased = t * t * (3 - 2 * t), [x, y] = along(p, play.kind === "back" ? 1 - eased : eased);
        dot(x, y, 1 + seed(n + i) * 1.6, bright, Math.sin(t * Math.PI));
      }
    });
  }

  function drawRing(c, item, index, play) {
    const [rgb, strength, light] = LOOKS[item.look], { x, y, r } = c;
    const boost = play ? Math.sin(clamp(play.t / PLAY) * Math.PI) : 0, phase = play ? play.t * 1.6 : 0;
    const glow = g.createRadialGradient(x, y, 0, x, y, r * 1.45);
    glow.addColorStop(0, "rgba(" + rgb + "," + (light + 0.25 * boost) + ")"); glow.addColorStop(0.68, "rgba(" + rgb + "," + (light * 0.35 + 0.12 * boost) + ")"); glow.addColorStop(1, "rgba(" + rgb + ",0)");
    g.fillStyle = "#050301"; g.beginPath(); g.arc(x, y, r - 1, 0, TAU); g.fill();
    g.fillStyle = glow; g.fillRect(x - r * 1.45, y - r * 1.45, r * 2.9, r * 2.9);

    const marks = (from, to) => {
      g.beginPath();
      for (let i = from; i < to; i++) {
        const a = -Math.PI / 2 + (i + 0.5) / MARKS * TAU, cos = Math.cos(a), sin = Math.sin(a);
        g.moveTo(x + cos * (r - 13), y + sin * (r - 13)); g.lineTo(x + cos * (r - 7.5), y + sin * (r - 7.5));
      }
    };
    const lit = Math.round(clamp(item.part || 0) * MARKS);
    g.lineCap = "round"; g.lineWidth = 1.9;
    marks(lit, MARKS); g.strokeStyle = item.look === "goal" ? "rgba(34,110,62,.6)" : "rgba(120,92,30,.5)"; g.stroke();
    if (lit) { marks(0, lit); g.strokeStyle = item.look === "goal" ? "#2fe077" : item.look === "lost" ? "#ff5a68" : "#ffd21a"; g.stroke(); }

    g.setLineDash(item.look === "order" ? [3, 5] : []);
    g.lineWidth = 0.75; g.lineCap = "butt";
    const swing = 1.6 + 2.6 * boost;
    for (let i = 0; i < 9; i++) {
      const s = index * 40 + i * 3, a1 = seed(s) * TAU + phase, a2 = seed(s + 1) * TAU - phase, a3 = seed(s + 2) * TAU + phase;
      g.beginPath();
      for (let j = 0; j <= 72; j++) {
        const a = j / 72 * TAU, q = r + swing * (Math.sin(2 * a + a1) + 0.7 * Math.sin(3 * a + a2) + 0.4 * Math.sin(5 * a + a3)) * (0.4 + i / 9);
        if (j) g.lineTo(x + Math.cos(a) * q, y + Math.sin(a) * q); else g.moveTo(x + Math.cos(a) * q, y + Math.sin(a) * q);
      }
      g.strokeStyle = "rgba(" + rgb + "," + strength * (0.5 + 0.4 * boost) + ")"; g.stroke();
    }
    g.setLineDash([]);
  }

  function draw() {
    const box = place();
    if (!box || !items.length) return;
    const outer = circle(ring, box), big = { x: outer.x, y: outer.y, r: outer.r * 2 * 147 / 390 };
    const spots = items.map(item => circle(item.node, box)), now = performance.now();
    const playOf = item => { const play = plays.get(item.id); return play && { kind: play.kind, t: (now - play.at) / 1000 }; };
    // Strands reach the first row only: further down they would run over the names above.
    items.forEach((item, index) => { if (Math.abs(spots[index].y - spots[0].y) < 4) drawStrands(strands(big, spots[index], index), item, playOf(item)); });
    items.forEach((item, index) => drawRing(spots[index], item, index, playOf(item)));
  }
  function frame() {
    running = 0;
    const now = performance.now();
    plays.forEach((play, id) => { if (now - play.at > PLAY * 1000) plays.delete(id); });
    draw();
    if (plays.size && canvas.offsetParent) running = window.requestAnimationFrame(frame);
  }
  const redraw = () => { if (!running) running = window.requestAnimationFrame(frame); };

  window.addEventListener("resize", redraw);
  // The home tab was hidden, or a long name made the row taller.
  window.addEventListener("hashchange", redraw);
  if (window.ResizeObserver) new ResizeObserver(redraw).observe(canvas);

  return {
    // [{ id, node, look, part, live }]: node is the round part of the button of the bot.
    show(next) { items = next; redraw(); },
    // "out": money goes to the bot; "back": it returns to the balance; "shine": only its own ring moves.
    play(id, kind) { if (!calm.matches && canvas.offsetParent) { plays.set(id, { kind, at: performance.now() }); redraw(); } },
  };
};
