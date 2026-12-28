// The start/stop bar on the first tab: slide the round button to the right to start, one tap to stop.
// It only draws and reads the finger. The commands stay in app.js, on the same two buttons.
window.AlohaButon = function (card, startNow, changed) {
  "use strict";
  const canvas = card.querySelector("canvas"), knob = card.querySelector(".power-knob"), start = card.querySelector(".power-start");
  const g = canvas.getContext("2d"), calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  const DONE = 0.85, GAP = 7;
  const sparks = Array.from({ length: 26 }, () => ({ a: Math.random(), y: Math.random() - 0.5, v: 0.12 + Math.random() * 0.2, z: 0.6 + Math.random() }));
  let state = "wait", offline = false, place = 0, drag = null, sentAt = 0, nudgeAt = -1e9, clock = 0, last = 0, drawn = 0;
  let width = 0, height = 0, ratio = 1, painted = "";

  const travel = () => Math.max(1, card.clientWidth - knob.offsetWidth - 2 * GAP);
  const right = () => sentAt > 0 || state === "start" || state === "on" || state === "stop";
  const mix = (a, b, k) => a.map((value, i) => Math.round(value + (b[i] - value) * k)).join(",");

  function threads(from, to, middle, lit, green, t) {
    if (to - from < 4) return;
    for (let i = 0; i < 12; i++) {
      const f = i / 11, phase = i * 0.7;
      g.beginPath();
      for (let x = from; x <= to + 4; x += 5) {
        const u = x / width, wide = (lit ? 0.14 + 0.2 * f : 0.08 + 0.12 * f) * height;
        const y = middle + Math.sin(u * (5 + f * 3) + phase + t * (lit ? 2.4 : 0.35)) * wide * (0.55 + 0.45 * Math.sin(u * 3.1 + f * 4)) + Math.sin(u * 13 + phase * 2 + t * (lit ? 1.6 : 0.2)) * height * 0.035;
        if (x === from) g.moveTo(x, y); else g.lineTo(x, y);
      }
      g.lineWidth = lit ? 1.5 - 0.7 * f : 0.7;
      g.strokeStyle = lit ? "rgba(" + mix([255, 184, 58], i % 4 ? [255, 214, 120] : [120, 235, 160], green * (i % 4 ? 0.4 : 1)) + "," + (0.42 - 0.2 * f) + ")" : "rgba(176,92,56," + (0.13 + 0.06 * f) + ")";
      g.stroke();
    }
  }

  function draw(t) {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (w !== width || h !== height || dpr !== ratio) { width = w; height = h; ratio = dpr; canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    const middle = h / 2, radius = knob.offsetWidth / 2, centre = GAP + radius + place * travel();
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.globalCompositeOperation = "source-over"; g.clearRect(0, 0, w, h);
    g.globalAlpha = offline ? 0.35 : 1; g.globalCompositeOperation = "lighter";
    threads(centre, w, middle, false, 0, t);
    if (place > 0.02) {
      threads(0, centre, middle, true, state === "on" && !sentAt ? 1 : 0, t);
      sparks.forEach(spark => {
        const part = (spark.a + t * spark.v) % 1;
        g.fillStyle = "rgba(255,216,130," + 0.75 * Math.sin(part * Math.PI) + ")";
        g.beginPath(); g.arc(part * centre, middle + spark.y * h * 0.8, spark.z, 0, 7); g.fill();
      });
    }
    // The arrows show the way while the bot is stopped.
    if (state === "off" && !offline && !start.disabled && !sentAt && place < 0.5) {
      g.globalCompositeOperation = "source-over"; g.lineWidth = 2.4; g.lineCap = g.lineJoin = "round";
      for (let i = 0; i < 3; i++) {
        const x = w - 50 + i * 12;
        if (x < centre + radius + 8) continue;
        g.strokeStyle = "rgba(255,205,120," + (1 - place * 2) * (0.25 + 0.65 * Math.max(0, Math.sin(t * 3.2 - i * 0.8))) + ")";
        g.beginPath(); g.moveTo(x - 3.5, middle - 7); g.lineTo(x + 3.5, middle); g.lineTo(x - 3.5, middle + 7); g.stroke();
      }
    }
    g.globalAlpha = 1;
  }

  // Changes the page only when something really changed: nou.js watches every class.
  function paint() {
    const look = drag && place > 0.04 ? "drag" : sentAt ? "start" : state;
    const key = look + (offline ? "|offline" : "");
    if (key !== painted) { painted = key; card.dataset.look = look; card.classList.toggle("is-offline", offline); }
    const shake = (window.performance.now() - nudgeAt) / 600;
    const extra = shake < 1 ? Math.sin(shake * Math.PI * 2) * (1 - shake) * 14 : 0;
    knob.style.transform = "translateX(" + Math.max(0, place * travel() + Math.max(0, extra)).toFixed(1) + "px)";
  }

  function frame(time) {
    window.requestAnimationFrame(frame);
    if (sentAt && (state !== "off" || (time - sentAt > 700 && !start.disabled) || time - sentAt > 20000)) { sentAt = 0; changed(); }
    const goal = drag ? drag.place : right() ? 1 : 0, moving = Boolean(drag) || Math.abs(goal - place) > 0.001 || time - nudgeAt < 650;
    if (!card.offsetParent || (!moving && time - drawn < 32)) { if (!card.offsetParent) last = time; return; }
    const passed = Math.min(0.1, (time - last) / 1000); last = drawn = time;
    if (drag || calm.matches) place = goal;
    else { place += (goal - place) * (1 - Math.exp(-passed * 11)); if (Math.abs(goal - place) < 0.002) place = goal; }
    clock += passed;
    paint(); draw(calm.matches ? 0 : clock);
  }

  start.addEventListener("pointerdown", event => {
    if (start.disabled || sentAt || (event.pointerType === "mouse" && event.button !== 0)) return;
    drag = { id: event.pointerId, x: event.clientX, place: 0, far: 0 };
    try { start.setPointerCapture(event.pointerId); } catch (_) { /* the finger is already up */ }
  });
  start.addEventListener("pointermove", event => {
    if (!drag || event.pointerId !== drag.id) return;
    // Stopped being possible under the finger (no connection, or started from another device).
    if (start.disabled || start.hidden) { drag = null; return; }
    drag.place = Math.min(1, Math.max(0, (event.clientX - drag.x) / travel()));
    drag.far = Math.max(drag.far, drag.place);
  });
  start.addEventListener("pointerup", event => {
    if (!drag || event.pointerId !== drag.id) return;
    const done = drag.place >= DONE && !start.disabled && !start.hidden, tapped = drag.far < 0.04;
    drag = null;
    if (done) { sentAt = window.performance.now(); place = Math.max(place, DONE); startNow(); changed(); }
    else if (tapped) nudgeAt = window.performance.now();
  });
  ["pointercancel", "lostpointercapture"].forEach(type => start.addEventListener(type, event => { if (drag && event.pointerId === drag.id) drag = null; }));
  // The slide is not a pull-down reload.
  start.addEventListener("touchstart", event => event.stopPropagation(), { passive: true });
  window.requestAnimationFrame(time => { last = time; frame(time); });

  return {
    // off, start (starting), on, stop (stopping), wait (nothing known yet)
    set(next, isOffline) { state = next; offline = isOffline; },
    // Sent, but the server has not answered yet.
    waiting() { return sentAt > 0; },
  };
};
