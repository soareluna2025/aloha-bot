// The balance ring: 90 marks, one per minute, gold ribbons around them and the explosion at a goal.
// It only draws. It reads no data and sends no command; sold-inel.js tells it what to show.
window.AlohaInel = function (canvas, burst) {
  "use strict";
  const TAU = Math.PI * 2, HOLD = 0.35, BURST = 3.4, SEG = 96;
  const g = canvas.getContext("2d"), b = burst.getContext("2d");
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  const clamp = value => Math.min(1, Math.max(0, value));
  const ease = value => 1 - Math.pow(1 - clamp(value), 3);
  const COS = [], SIN = [];
  for (let i = 0; i <= SEG; i++) { COS.push(Math.cos(i / SEG * TAU)); SIN.push(Math.sin(i / SEG * TAU)); }
  const orbit = Array.from({ length: 60 }, () => ({ a: Math.random() * TAU, w: 0.08 + Math.random() * 0.25, d: Math.random(), z: 0.5 + Math.random() * 1.1, p: Math.random() * TAU }));

  // mode: idle (no bet), live (bet open), won (after a goal), lost (0-0 at the end)
  const goalTo = { mode: "idle", minute: 0, held: false };
  const now = { held: 0, live: 0, minute: 0, won: 0, lost: 0, pulse: 0 };
  let sparks = [], goalAt = -1e9, last = 0, drawn = 0, clock = 0, size = 0, ratio = 1;
  // Level 0 is the full drawing; a phone that cannot keep up gets fewer ribbons and sparks.
  let parts = null;  // the shares of the bots in the account; null = the marks count the minutes
  let level = 0, slow = 0, fps = 0, frames = 0, counted = 0;

  function resize() {
    const width = canvas.clientWidth, dpr = Math.min(window.devicePixelRatio || 1, level > 1 ? 1.25 : 2);
    if (width === size && dpr === ratio) return;
    size = width; ratio = dpr;
    canvas.width = Math.round(width * dpr); canvas.height = Math.round(canvas.clientHeight * dpr);
  }

  function glow(ctx, x, y, r, rgb, alpha) {
    if (alpha <= 0.004) return;
    const fill = ctx.createRadialGradient(x, y, 0, x, y, r);
    fill.addColorStop(0, "rgba(" + rgb + "," + alpha + ")");
    fill.addColorStop(0.35, "rgba(" + rgb + "," + alpha * 0.38 + ")");
    fill.addColorStop(1, "rgba(" + rgb + ",0)");
    ctx.fillStyle = fill; ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
  }

  function ring(t, u) {
    resize();
    const w = size, h = canvas.clientHeight, x = w / 2, y = h / 2, unit = w / 390, R = 132 * unit;
    const boom = u >= HOLD, v = u - HOLD, hold = u >= 0 && !boom ? ease(u / HOLD) : 0;
    const after = boom ? Math.exp(-v * 1.5) * ease(v * 6) : 0;
    // Gold while the bot looks for a match; the green of the "Activ" card from the moment it holds shares.
    const held = now.held, hue = 38 + 104 * held, sat = 100 - 24 * held;
    const bright = (1 - now.lost * 0.8) * (1 - hold * 0.5);
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.globalCompositeOperation = "source-over"; g.clearRect(0, 0, w, h);
    g.globalCompositeOperation = "lighter";
    glow(g, x, y, w * 0.5, held > 0.5 ? "34,197,94" : "215,130,20", (0.15 + 0.13 * now.live + 0.25 * now.pulse + 0.12 * now.won + 0.5 * after) * bright);

    const rr = R * (1 - 0.12 * hold) + (now.pulse * 6 + after * 8) * unit;
    const swing = ((7 + 9 * now.live + 11 * now.pulse) * (1 - hold * 0.7) * (1 - now.lost * 0.85) + after * 34) * unit;
    const ribbons = [13, 9, 6][level];
    for (let i = 0; i < ribbons; i++) {
      const k = 2 + i % 4, phase = i * 0.9;
      g.beginPath();
      for (let j = 0; j <= SEG; j++) {
        const a = j / SEG * TAU;
        const q = rr + 15 * unit + swing * (0.55 * Math.sin(k * a + t * (0.7 + i * 0.07) + phase) + 0.45 * Math.sin((k + 1) * a - t * 0.9 + phase * 2) + 0.35);
        if (j) g.lineTo(x + COS[j] * q, y + SIN[j] * q); else g.moveTo(x + COS[j] * q, y + SIN[j] * q);
      }
      const alpha = (0.1 + 0.1 * now.live + 0.2 * now.pulse + 0.06 * now.won + 0.25 * after) * bright * 13 / ribbons;
      if (level === 0) { g.strokeStyle = "hsla(" + (hue - i * 0.6) + "," + sat + "%,50%," + alpha * 0.28 + ")"; g.lineWidth = 5 * unit; g.stroke(); }
      g.strokeStyle = "hsla(" + (hue + 3) + "," + sat + "%," + (60 - 4 * held + i) + "%," + Math.min(1, alpha * 1.6) + ")"; g.lineWidth = 0.9 * unit; g.stroke();
    }
    orbit.slice(0, [60, 36, 18][level]).forEach(e => {
      const a = e.a + t * e.w, q = rr + (6 + e.d * 50 + Math.sin(t + e.p) * 4) * unit;
      g.fillStyle = "hsla(" + hue + "," + sat + "%,66%," + (0.3 + 0.3 * Math.sin(t * 2 + e.p)) * bright * (1 - now.lost) + ")";
      g.beginPath(); g.arc(x + Math.cos(a) * q, y + Math.sin(a) * q, e.z * unit, 0, TAU); g.fill();
    });

    // One path for the dark marks, one for the lit ones: far cheaper than 90 strokes.
    g.globalCompositeOperation = "source-over"; g.lineCap = "round";
    const marks = (from, to, inner, outer) => {
      g.beginPath();
      for (let i = from; i < to; i++) {
        const a = -Math.PI / 2 + (i + 0.5) / 90 * TAU, c = Math.cos(a), s = Math.sin(a);
        g.moveTo(x + c * inner, y + s * inner); g.lineTo(x + c * outer, y + s * outer);
      }
    };
    const lit = Math.round(Math.min(90, now.won > 0.01 ? Math.max(now.minute, now.won * 90) : now.minute) * Math.max(now.live, now.won));
    marks(parts ? 0 : lit, 90, rr - 12 * unit, rr - 2 * unit);
    g.lineWidth = 2.8 * unit; g.strokeStyle = held > 0.5 ? "rgba(34,110,62,.45)" : "rgba(120,92,30,.45)"; g.stroke();
    if (parts) {
      let from = 0;
      parts.forEach(part => {
        const start = Math.round(from * 90), end = Math.round((from + part.share) * 90);
        from += part.share;
        if (end <= start) return;
        // One dark mark between two bots.
        marks(start, end - start > 2 ? end - 1 : end, rr - 12 * unit, rr + 2 * unit);
        g.lineWidth = 2.8 * unit; g.strokeStyle = "rgba(" + part.rgb + "," + part.alpha * (1 - hold * 0.5) + ")"; g.stroke();
      });
    } else if (lit > 0) {
      marks(0, lit, rr - 12 * unit, rr + (2 + 3 * now.pulse) * unit);
      const alpha = 1 - now.lost * 0.72;
      g.lineWidth = 7.5 * unit; g.strokeStyle = "hsla(" + hue + "," + sat + "%,48%," + 0.16 * alpha + ")"; g.stroke();
      g.lineWidth = 2.8 * unit; g.strokeStyle = "hsla(" + hue + "," + (sat - now.lost * 60) + "%," + (58 - 6 * held) + "%," + alpha * (1 - hold * 0.5) + ")"; g.stroke();
    }
  }

  function explosion(v) {
    const W = window.innerWidth, H = window.innerHeight, dpr = Math.min(window.devicePixelRatio || 1, [1.5, 1.25, 1][level]);
    if (burst.width !== Math.round(W * dpr) || burst.height !== Math.round(H * dpr)) { burst.width = Math.round(W * dpr); burst.height = Math.round(H * dpr); }
    const box = canvas.getBoundingClientRect(), unit = box.width / 390, x = box.left + box.width / 2;
    // Scrolled away: the explosion still opens on the screen, not above it.
    const y = Math.min(H - 60, Math.max(120, box.top + box.height / 2));
    b.setTransform(dpr, 0, 0, dpr, 0, 0); b.globalCompositeOperation = "source-over"; b.clearRect(0, 0, W, H);
    b.fillStyle = "rgba(0,0,0," + 0.72 * clamp(v * 8) * (1 - clamp((v - 1.4) / 0.6)) + ")"; b.fillRect(0, 0, W, H);
    b.globalCompositeOperation = "lighter";
    glow(b, x, y, 330 * unit, "34,197,94", 0.75 * Math.exp(-v * 1.6));
    const rays = 0.2 * Math.exp(-v * 1.6);
    if (rays > 0.01) {
      b.beginPath();
      for (let i = 0; i < 26; i++) {
        const a = i / 26 * TAU + v * 0.1 + i % 3 * 0.05, d = 0.02 + 0.03 * (i * 7 % 5) / 5, far = 900;
        b.moveTo(x + Math.cos(a) * 60 * unit, y + Math.sin(a) * 60 * unit);
        b.lineTo(x + Math.cos(a - d) * far, y + Math.sin(a - d) * far); b.lineTo(x + Math.cos(a + d) * far, y + Math.sin(a + d) * far);
      }
      b.fillStyle = "rgba(60,220,120," + rays + ")"; b.fill();
    }
    for (let k = 0; k < 3; k++) {
      const q = (v - k * 0.13) / 1.7;
      if (q <= 0 || q >= 1) continue;
      b.beginPath(); b.arc(x, y, (80 + ease(q) * 600) * unit, 0, TAU);
      b.lineWidth = (k ? 7 : 22) * (1 - q) * unit; b.strokeStyle = "rgba(" + (110 - k * 35) + "," + (235 - k * 20) + ",140," + 0.65 * (1 - q) + ")"; b.stroke();
    }
    const at = (p, q) => 95 + p.v * (1 - Math.exp(-2.1 * q)) / 2.1, before = Math.max(0, v - 0.05);
    b.lineCap = "round";
    sparks.forEach(p => {
      const life = 1 - v / p.l;
      if (life <= 0) return;
      const d0 = at(p, before) * unit, d1 = at(p, v) * unit;
      b.beginPath();
      b.moveTo(x + p.c * d0, y + p.s * d0 + 90 * before * before); b.lineTo(x + p.c * d1, y + p.s * d1 + 90 * v * v);
      b.lineWidth = p.z * (0.6 + life) * unit; b.strokeStyle = "hsla(" + p.h + ",80%," + (50 + 36 * life * p.r) + "%," + life + ")"; b.stroke();
    });
    b.globalCompositeOperation = "source-over";
    const fade = 1 - clamp((v - 1.35) / 0.35);
    if (fade > 0) {
      const zoom = (v < 0.22 ? 2.6 - 1.6 * ease(v / 0.22) : 1 + 0.05 * v) * unit;
      b.save(); b.translate(x, y + 34 * zoom); b.scale(zoom, zoom); b.globalAlpha = fade;
      b.font = "italic 900 104px -apple-system,BlinkMacSystemFont,Inter,sans-serif"; b.textAlign = "center"; b.lineJoin = "round";
      b.lineWidth = 9; b.strokeStyle = "rgba(0,40,18,.85)"; b.strokeText("GOL!", 0, 0);
      const fill = b.createLinearGradient(0, -78, 0, 0);
      fill.addColorStop(0, "#fff"); fill.addColorStop(0.5, "#7df0a6"); fill.addColorStop(1, "#16a34a");
      b.fillStyle = fill; b.fillText("GOL!", 0, 0); b.restore();
    }
    const flash = 0.7 * Math.exp(-v * 7);
    if (flash > 0.01) { b.fillStyle = "rgba(200,255,220," + flash + ")"; b.fillRect(0, 0, W, H); }
  }

  function step(dt, exploding) {
    const near = (value, target, speed) => Math.abs(target - value) < 0.002 ? target : value + (target - value) * (1 - Math.exp(-dt * speed));
    const mode = goalTo.mode;
    // A quick sale must not turn the ring gold behind the green explosion: the colour changes after it.
    now.held = near(now.held, goalTo.held || exploding ? 1 : 0, exploding ? 12 : 2.5);
    now.live = near(now.live, mode === "idle" ? 0 : 1, 4);
    now.minute = near(now.minute, goalTo.minute, 3);
    now.won = near(now.won, mode === "won" ? 1 : 0, 5);
    now.lost = near(now.lost, mode === "lost" ? 1 : 0, 1.3);
    now.pulse = now.pulse < 0.01 ? 0 : now.pulse * Math.exp(-dt * 3.5);
  }

  function measure(time, dt) {
    frames += 1;
    if (time - counted >= 1000) { fps = Math.round(frames * 1000 / (time - counted)); frames = 0; counted = time; }
    // Low Power Mode on an iPhone gives 30 even frames, which is fine: only slower ones count.
    // Steps down only after a full second of slow frames; it never goes back up by itself.
    slow = dt > 0.045 && dt < 0.25 ? slow + dt : Math.max(0, slow - dt);
    if (slow > 1 && level < 2) { level += 1; slow = 0; }
  }

  function frame(time) {
    window.requestAnimationFrame(frame);
    const u = (time - goalAt) / 1000, exploding = u >= 0 && u < HOLD + BURST;
    const dt = Math.min(0.25, (time - last) / 1000); last = time;
    measure(time, dt);
    // Off the screen nothing is drawn, so the battery is spared.
    const box = canvas.getBoundingClientRect();
    if (!exploding && (box.bottom < 0 || box.top > window.innerHeight || !box.width)) { drawn = time; return; }
    // 30 frames are enough while nothing happens.
    if (!exploding && goalTo.mode !== "won" && now.pulse === 0 && time - drawn < 30) return;
    const passed = Math.min(0.1, (time - drawn) / 1000); drawn = time;
    step(passed, exploding); clock += passed;
    ring(calm.matches ? 0 : clock, exploding && !calm.matches ? u : -1);
    if (exploding && u >= HOLD) { burst.hidden = false; explosion(u - HOLD); }
    else if (!burst.hidden) { burst.hidden = true; sparks = []; }
  }
  window.requestAnimationFrame(time => { last = drawn = counted = time; frame(time); });

  return {
    // held: there are shares in the account right now, so the ring is green.
    set(mode, minute, held) { goalTo.mode = mode; goalTo.held = Boolean(held); if (Number.isFinite(minute)) goalTo.minute = clamp(minute / 90) * 90; },
    // [{ share: 0..1, rgb, alpha }], from the top, clockwise; what is left stays dark.
    split(next) { parts = next; },
    pulse(strength) { now.pulse = Math.max(now.pulse, strength); },
    // Returns after how many ms the word "GOL!" is gone and the numbers may move.
    goal() {
      // Another tab is open: no explosion over it, the balance simply shows the result.
      if (!canvas.offsetParent) return 0;
      const count = calm.matches ? 0 : [420, 240, 120][level];
      sparks = Array.from({ length: count }, () => {
        const a = Math.random() * TAU;
        return { c: Math.cos(a), s: Math.sin(a), v: 140 + Math.random() * Math.random() * 820, z: 0.6 + Math.random() * 1.9, l: 0.8 + Math.random() * 2.2, h: 134 + Math.random() * 18, r: Math.random() };
      });
      goalAt = performance.now();
      return (HOLD + 1.4) * 1000;
    },
    stop() { goalAt = -1e9; },
    info() { return { fps, level, calm: calm.matches }; },
  };
};
