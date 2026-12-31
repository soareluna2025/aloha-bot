// The drawings of the settings: the money columns of the bots, the price line and the pitch of the minutes.
// It only draws, once for every change; it reads no data and sends nothing (boti.js and reguli.js do).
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
  function ring(g, x, y, r, rgb, alpha, key, light) {
    const fill = g.createRadialGradient(x, y, 0, x, y, r);
    fill.addColorStop(0, "rgba(" + (light ? "66,45,6" : "24,18,6") + ",1)"); fill.addColorStop(1, "rgba(12,8,1,1)");
    g.fillStyle = fill; g.beginPath(); g.arc(x, y, r, 0, TAU); g.fill();
    g.lineWidth = 0.8; g.strokeStyle = "rgba(" + rgb + "," + alpha + ")";
    for (let i = 0; i < 7; i++) {
      const a = seed(key + i) * TAU, b = seed(key + i + 50) * TAU;
      g.beginPath();
      for (let j = 0; j <= 60; j++) {
        const t = j / 60 * TAU, q = r + 1.3 * (Math.sin(2 * t + a) + 0.7 * Math.sin(3 * t + b));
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
