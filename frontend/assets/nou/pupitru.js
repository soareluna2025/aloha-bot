// The drawings of the settings: the money columns of the bots, the price line and the pitch of the minutes;
// and those of the race between the matches (cursa.js).
// It only draws, once for every change; it reads no data and sends nothing (boti.js, reguli.js and cursa.js say what to draw).
window.AlohaPupitru = (() => {
  "use strict";
  const TAU = Math.PI * 2, GOLD = "255,190,50", DIM = "150,116,40", GREEN = "47,224,119";
  const seed = n => { const v = Math.sin(n * 91.7 + 3.1) * 43758.5453; return v - Math.floor(v); };

  // A canvas over a panel that is drawn again when asked, resized or shown.
  function sheet(canvas, paint) {
    const g = canvas.getContext("2d");
    let asked = 0;
    function run() {
      asked = 0;
      const box = canvas.getBoundingClientRect();
      if (!box.width || !box.height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2), w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, box.width, box.height);
      paint(g, box);
    }
    const draw = () => { if (!asked) asked = window.requestAnimationFrame(run); };
    window.addEventListener("resize", draw); window.addEventListener("hashchange", draw);
    if (window.ResizeObserver) new ResizeObserver(draw).observe(canvas);
    return draw;
  }
  function stream(g, x1, x2, y, count, gap, wave, rgb, alpha, key) {
    g.lineWidth = 0.8;
    for (let k = 0; k < count; k++) {
      const p = seed(key + k) * TAU, base = y + (k - (count - 1) / 2) * gap;
      g.beginPath();
      for (let x = x1; ; x += 5) {
        const at = Math.min(x, x2), yy = base + wave * Math.sin(at / 24 + p);
        if (x === x1) g.moveTo(at, yy); else g.lineTo(at, yy);
        if (at >= x2) break;
      }
      g.strokeStyle = "rgba(" + rgb + "," + alpha + ")"; g.stroke();
    }
  }
  function ring(g, x, y, r, rgb, alpha, key, light, wave, count) {
    const fill = g.createRadialGradient(x, y, 0, x, y, r);
    fill.addColorStop(0, "rgba(" + (light ? "66,45,6" : "24,18,6") + ",1)"); fill.addColorStop(1, "rgba(12,8,1,1)");
    g.fillStyle = fill; g.beginPath(); g.arc(x, y, r, 0, TAU); g.fill();
    g.lineWidth = 0.8; g.strokeStyle = "rgba(" + rgb + "," + alpha + ")";
    for (let i = 0; i < (count || 7); i++) {
      const a = seed(key + i) * TAU, b = seed(key + i + 50) * TAU;
      g.beginPath();
      for (let j = 0; j <= 60; j++) {
        const t = j / 60 * TAU, q = r + (wave || 1.3) * (0.5 + i / (count || 7)) * (Math.sin(2 * t + a) + 0.7 * Math.sin(3 * t + b));
        if (j) g.lineTo(x + q * Math.cos(t), y + q * Math.sin(t)); else g.moveTo(x + q * Math.cos(t), y + q * Math.sin(t));
      }
      g.stroke();
    }
  }
  function pill(g, x, y, w, h, r) {
    g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
  }
  const middle = (node, box) => { const own = node.getBoundingClientRect(); return { x: own.left - box.left + own.width / 2, y: own.top - box.top + own.height / 2, r: own.width / 2, top: own.top - box.top, bottom: own.bottom - box.top }; };

  return {
    // columns: [{ track, knob, part: 0..1, on }]
    mixer(canvas) {
      let columns = [];
      const draw = sheet(canvas, (g, box) => {
        if (!columns.length) return;
        const tracks = columns.map(column => middle(column.track, box)), first = tracks[0].top;
        stream(g, 10, box.width - 10, 14, 10, 1.7, 2.2, GOLD, 0.42, 7);
        columns.forEach((column, index) => {
          const { x, top, bottom } = tracks[index], knob = middle(column.knob, box), lit = column.part > 0;
          if (Math.abs(top - first) < 4) {
            g.lineWidth = 0.8; g.strokeStyle = "rgba(" + GOLD + "," + (lit ? 0.6 : 0.25) + ")";
            for (let k = -3; k <= 3; k++) { g.beginPath(); g.moveTo(x + k * 2.6, 18); g.bezierCurveTo(x + k * 2.6, (18 + top) / 2, x + k * 1.6, (18 + top) / 2, x + k * 1.6, top); g.stroke(); }
          }
          pill(g, x - 22, top, 44, bottom - top, 22);
          g.fillStyle = "#0a0702"; g.fill(); g.lineWidth = 1; g.strokeStyle = "#3b2c0c"; g.stroke();
          const from = bottom - 26, to = top + 26, level = knob.y;
          g.lineCap = "round"; g.lineWidth = 1.7;
          for (let i = 0; i <= 24; i++) {
            const y = from + (to - from) * i / 24, half = i % 6 ? 7.5 : 11.5, under = lit && y >= level - 1;
            g.beginPath(); g.moveTo(x - half, y); g.lineTo(x + half, y);
            g.strokeStyle = under ? "rgba(" + GOLD + "," + (0.5 + i / 48) + ")" : "#3a2d12"; g.stroke();
          }
          g.lineCap = "butt";
          if (lit) {
            g.lineWidth = 0.8; g.strokeStyle = "rgba(" + GOLD + ",.5)";
            for (let k = 0; k < 9; k++) {
              const p = seed(index * 20 + k) * TAU;
              g.beginPath();
              for (let y = level; y <= bottom - 8; y += 4) { const xx = x + (k - 4) * 3.4 + 2.4 * Math.sin(y / 17 + p); if (y === level) g.moveTo(xx, y); else g.lineTo(xx, y); }
              g.stroke();
            }
          }
          ring(g, x, knob.y, knob.r, column.on || lit ? GOLD : DIM, 0.8, index * 9 + 1, lit);
        });
      });
      return next => { columns = next; draw(); };
    },
    // The price: from what is paid to what is received; green while it brings something.
    price(canvas, buy, sell) {
      let gains = true;
      const draw = sheet(canvas, (g, box) => {
        const a = middle(buy, box), b = middle(sell, box), far = Math.max(a.x, b.x);
        stream(g, 14, Math.max(16, a.x), a.y, 5, 1.6, 1.4, DIM, 0.5, 31);
        if (far < box.width - 16) stream(g, far, box.width - 14, a.y, 5, 1.6, 1.4, DIM, 0.3, 41);
        const paint = g.createLinearGradient(a.x, 0, b.x + 0.1, 0);
        paint.addColorStop(0, "rgba(" + GOLD + ",.85)"); paint.addColorStop(1, gains ? "rgba(" + GREEN + ",.85)" : "rgba(255,90,104,.85)");
        g.lineWidth = 0.9; g.strokeStyle = paint;
        for (let k = -6; k <= 6; k++) { const d = (b.x - a.x) / 3; g.beginPath(); g.moveTo(a.x, a.y + k * 1.4); g.bezierCurveTo(a.x + d, a.y + k * 3.6, b.x - d, a.y + k * 3.6, b.x, a.y + k * 1.4); g.stroke(); }
        ring(g, a.x, a.y, a.r, GOLD, 0.85, 3, true); ring(g, b.x, b.y, b.r, gains ? GREEN : "255,90,104", 0.85, 12, true);
      });
      return good => { gains = good; draw(); };
    },
    // The minutes on a pitch: the part between the two rings is where the bots may buy.
    minutes(canvas, first, last) {
      return sheet(canvas, (g, box) => {
        const a = middle(first, box), b = middle(last, box), pad = 34, w = box.width - 2 * pad, top = a.y - 37, h = 74;
        pill(g, pad, top, w, h, 9); g.fillStyle = "#06130a"; g.fill();
        g.fillStyle = "rgba(" + GOLD + ",.1)"; g.fillRect(a.x, top, b.x - a.x, h);
        g.lineWidth = 1; g.strokeStyle = "#1f4029"; pill(g, pad, top, w, h, 9); g.stroke();
        g.beginPath(); g.moveTo(pad + w / 2, top); g.lineTo(pad + w / 2, top + h); g.stroke();
        g.beginPath(); g.arc(pad + w / 2, a.y, 17, 0, TAU); g.stroke();
        g.strokeRect(pad, a.y - 22, 30, 44); g.strokeRect(pad + w - 30, a.y - 22, 30, 44);
        stream(g, a.x, b.x, a.y, 15, 2.6, 3.2, GOLD, 0.5, 61);
        ring(g, a.x, a.y, a.r, GOLD, 0.85, 21, true); ring(g, b.x, b.y, b.r, GOLD, 0.85, 33, true);
      });
    },
    // The race. rings: [{ node, rgb, part: 0..1 of the marks lit, marks, size, key }], threads: [{ from, to, lines, rgb, key }].
    // follow = for how many milliseconds the panel is still moving; after that nothing is drawn any more.
    race(canvas) {
      let told = { rings: [], threads: [] }, until = 0;
      const draw = sheet(canvas, (g, box) => {
        told.threads.forEach(({ from, to, lines, rgb, key }) => {
          const a = middle(from, box), b = middle(to, box), x0 = a.x + a.r * 0.5, w = b.x - x0;
          g.lineWidth = 0.9; g.strokeStyle = "rgba(" + rgb + ",.62)";
          for (let k = 0; k < Math.min(lines, 38); k++) {
            const p = seed(key + k) * TAU, off = (k - (lines - 1) / 2) * Math.min(1.25, 26 / lines);
            g.beginPath();
            for (let i = 0; i <= 26; i++) { const t = i / 26, open = Math.sin(Math.PI * Math.min(1, 0.22 + t * 0.78)), y = b.y + (off + 1.6 * Math.sin(i / 3.6 + p)) * open; if (i) g.lineTo(x0 + w * t, y); else g.moveTo(x0, y); }
            g.stroke();
          }
        });
        told.rings.forEach(({ node, rgb, part, marks, size, key }) => {
          const { x, y, r } = middle(node, box);
          if (!r) return;
          if (size > 9) { const glow = g.createRadialGradient(x, y, 0, x, y, r * 1.6); glow.addColorStop(0, "rgba(" + rgb + ",.13)"); glow.addColorStop(1, "rgba(" + rgb + ",0)"); g.fillStyle = glow; g.beginPath(); g.arc(x, y, r * 1.6, 0, TAU); g.fill(); }
          ring(g, x, y, r - 2, rgb, size > 9 ? 0.7 : 0.65, key, false, size > 9 ? 2.4 : 1.3, size > 9 ? 14 : 7);
          if (!marks) return;
          const near = r - (size > 9 ? 13 : 6), long = size > 9 ? 9 : 4;
          g.lineCap = "round"; g.lineWidth = size > 9 ? 2.4 : 1.6;
          for (let i = 0; i < marks; i++) {
            const at = (i + 0.5) / marks, angle = at * TAU - Math.PI / 2;
            g.strokeStyle = at < part ? "rgba(" + rgb + ",.95)" : "rgba(" + rgb + ",.2)";
            g.beginPath(); g.moveTo(x + near * Math.cos(angle), y + near * Math.sin(angle)); g.lineTo(x + (near - long) * Math.cos(angle), y + (near - long) * Math.sin(angle)); g.stroke();
          }
          g.lineCap = "butt";
        });
        if (performance.now() < until) window.requestAnimationFrame(draw);
      });
      return (next, follow) => { told = next; until = Math.max(until, performance.now() + follow); draw(); };
    },
    // The thread of the money: from one bet to the next, up in gold, down in red; under it the wins against the losses.
    // It is drawn from left to right the first time it is seen, then stays still. Gives back where it starts (0 = top, 1 = bottom).
    flow(canvas, line, scale) {
      const RED = "255,90,104", calm = window.matchMedia("(prefers-reduced-motion: reduce)");
      let gains = [], plus = 0, minus = 0, began = 0, low = 0, high = 1;
      const draw = sheet(canvas, (g, box) => {
        if (!gains.length) return;
        const now = performance.now();
        if (!began) began = calm.matches ? now - 5000 : now;
        const shown = Math.min(1, (now - began) / 1100), at = middle(line, box), left = at.x - at.r + 10, width = 2 * at.r - 20;
        const X = i => left + width * i / gains.length, Y = v => at.top + 10 + (high - v) / (high - low) * (at.bottom - at.top - 20), most = Math.max(...gains.map(Math.abs), 1);
        g.save(); g.beginPath(); g.rect(0, 0, left + (width + 14) * shown, box.height); g.clip();
        g.setLineDash([2, 5]); g.lineWidth = 1; g.strokeStyle = "rgba(" + GOLD + ",.35)"; g.beginPath(); g.moveTo(at.x - at.r, Y(0)); g.lineTo(at.x + at.r, Y(0)); g.stroke(); g.setLineDash([]);
        let sum = 0;
        const points = gains.map((gain, i) => { const from = sum; sum += gain; return { gain, x0: X(i), x1: X(i + 1), y0: Y(from), y1: Y(sum) }; });
        points.forEach(({ gain, x0, x1, y0, y1 }) => {
          const lines = Math.round(5 + 13 * Math.abs(gain) / most), m = (x0 + x1) / 2;
          g.lineWidth = 0.9; g.strokeStyle = "rgba(" + (gain > 0 ? GOLD : RED) + ",.6)";
          for (let k = 0; k < lines; k++) { const d = k - (lines - 1) / 2; g.beginPath(); g.moveTo(x0, y0 + d * 0.35); g.bezierCurveTo(m + d, y0 + d * 0.5, m + d, y1 + d * 0.5, x1, y1 + d * 0.35); g.stroke(); }
        });
        const step = width / gains.length;
        points.forEach(({ gain, x1, y1 }, i) => ring(g, x1, y1, gain > 0 ? Math.min(5.5, Math.max(3, step * 0.4)) : Math.min(9, Math.max(4.5, step * 0.6)), gain > 0 ? GREEN : RED, 0.85, 500 + i * 7, false, 0.9));
        const bar = middle(scale, box), from = bar.x - bar.r, all = plus + minus, cut = all > 0 ? from + 2 * bar.r * plus / all : bar.x;
        if (plus > 0) stream(g, from, minus > 0 ? cut - 4 : bar.x + bar.r, bar.y, 13, 1.5, 1.3, GREEN, 0.7, 700);
        if (minus > 0) stream(g, plus > 0 ? cut + 4 : from, bar.x + bar.r, bar.y, 13, 1.5, 1.3, RED, 0.7, 730);
        g.restore();
        if (shown < 1) window.requestAnimationFrame(draw);
      });
      return (list, won, lost) => {
        gains = list; plus = won; minus = lost; low = high = 0;
        let sum = 0;
        list.forEach(gain => { sum += gain; low = Math.min(low, sum); high = Math.max(high, sum); });
        if (high - low < 0.01) high = low + 1;
        draw();
        return high / (high - low);
      };
    },
    // A finger on a ring: move(change in pixels from where it started), tap() without a move. Shared by all the rings.
    handle(node, { start, move, end, tap, key }) {
      let drag = null;
      node.addEventListener("pointerdown", event => {
        if (node.disabled || drag || (event.pointerType === "mouse" && event.button !== 0)) return;
        drag = { id: event.pointerId, x: event.clientX, y: event.clientY, moved: false };
        try { node.setPointerCapture(event.pointerId); } catch (_) { /* the finger is already up */ }
        start();
      });
      node.addEventListener("pointermove", event => {
        if (!drag || event.pointerId !== drag.id) return;
        const x = event.clientX - drag.x, y = event.clientY - drag.y;
        if (!drag.moved && Math.abs(x) < 5 && Math.abs(y) < 5) return;
        drag.moved = true; node.classList.add("is-held");
        move(x, y);
      });
      let draggedAt = 0;
      const finish = event => {
        if (!drag || event.pointerId !== drag.id) return;
        const moved = drag.moved;
        drag = null; node.classList.remove("is-held");
        if (moved) { draggedAt = Date.now(); end(); }
      };
      ["pointerup", "pointercancel", "lostpointercapture"].forEach(type => node.addEventListener(type, finish));
      // The click that follows a drag is not a tap.
      node.addEventListener("click", () => { if (Date.now() - draggedAt > 350) tap(); });
      // A drag is not a pull-down reload.
      node.addEventListener("touchstart", event => event.stopPropagation(), { passive: true });
      node.addEventListener("keydown", event => {
        const by = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[event.key];
        if (by && !node.disabled) { event.preventDefault(); key(by); }
      });
    },
  };
})();
