// The most the bot pays for a match, by its lambda: six steps, each with its own price.
// Typing, "−" and "+" only edit a draft; the save bar of the rules (reguli.js) asks for the confirmation and calls save().
window.AlohaTrepte = (() => {
  "use strict";
  const LOWS = [0, 2, 2.5, 3, 3.3, 3.7], NAMES = ["sub 2,0", "2,0 – 2,5", "2,5 – 3,0", "3,0 – 3,3", "3,3 – 3,7", "de la 3,7"];  // as in price_steps.py
  const MIN = 50, MAX = 98;
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const element = (tag, className, content) => { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = content; return node; };
  const written = value => String(Math.round(value * 100) / 100).replace(".", ",");
  const number = text => /^\d{1,2}([.,]\d{1,2})?$/.test(String(text).trim()) ? Number(String(text).trim().replace(",", ".")) : NaN;
  const good = value => Number.isFinite(value) && value >= MIN && value <= MAX;

  let saved = null, sell = 100, saving = false;
  const draft = new Map();  // place of the step -> what is typed
  const typed = place => draft.has(place) ? number(draft.get(place)) : saved[place];
  const places = LOWS.map((_, place) => place);
  const changed = () => saved ? places.filter(place => draft.has(place) && typed(place) !== saved[place]) : [];

  const rows = places.map(place => {
    const row = element("div", "step-row"), bar = element("label", "step-bar"), fill = element("i"), name = element("span", "", "λ " + NAMES[place]), input = element("input"), unit = element("b", "", "¢");
    input.type = "text"; input.inputMode = "decimal"; input.maxLength = 5; input.autocomplete = "off"; input.setAttribute("aria-label", "Cel mult pentru λ " + NAMES[place]);
    fill.style.width = [30, 43, 56, 70, 85, 100][place] + "%"; bar.append(fill, name, input, unit);
    bar.style.setProperty("--step", ["#6d4a12", "#87600f", "#a37713", "#c2921a", "#e0ad1e", "#ffd21f"][place]);
    const nudge = by => {
      const node = element("button", "nudge", by < 0 ? "−" : "+");
      node.type = "button"; node.setAttribute("aria-label", "λ " + NAMES[place] + (by < 0 ? ": scade" : ": crește"));
      node.addEventListener("click", () => {
        if (!saved || saving) return;
        const now = good(typed(place)) ? typed(place) : saved[place];
        input.value = written(Math.min(MAX, Math.max(MIN, now + by)));
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
      return node;
    };
    const less = nudge(-1), more = nudge(1);
    input.addEventListener("focus", () => input.select());
    input.addEventListener("input", () => { if (number(input.value) === saved[place]) draft.delete(place); else draft.set(place, input.value); draw(); });
    input.addEventListener("blur", () => { if (!draft.has(place) && saved) input.value = written(saved[place]); });
    row.append(bar, less, more);
    return { row, input, less, more, bar };
  });
  document.getElementById("steps").append(...rows.slice().reverse().map(view => view.row));

  function problem() {
    const wrong = changed().find(place => !good(typed(place)) || typed(place) >= sell);
    return wrong === undefined ? "" : "λ " + NAMES[wrong] + ": " + (good(typed(wrong)) ? "prețul trebuie să fie sub cel de vânzare." : "un preț între " + MIN + " și " + MAX + "¢.");
  }
  function draw() {
    if (!saved) return;
    rows.forEach((view, place) => {
      if (document.activeElement !== view.input) { const text = draft.has(place) ? draft.get(place) : written(saved[place]); if (view.input.value !== text) view.input.value = text; }
      view.bar.classList.toggle("is-changed", changed().includes(place)); view.input.disabled = view.less.disabled = view.more.disabled = saving;
    });
    const low = Math.min(...saved), high = Math.max(...saved), range = low === high ? written(low) + "¢" : written(low) + "–" + written(high) + "¢";
    Array.from(document.querySelectorAll(".steps-range")).forEach(node => put(node, range));
  }
  document.addEventListener("aloha:dashboard", event => {
    const settings = (event.detail || {}).bot_settings || {}, steps = settings.buy_steps_x100;
    if (Number(settings.min_sell_price_cents_x100) > 0) sell = Number(settings.min_sell_price_cents_x100) / 100;
    if (!Array.isArray(steps) || steps.length !== LOWS.length) return;
    saved = steps.map(value => Number(value) / 100); draw();
  });

  return {
    // The most for a match with this lambda, as saved; null while it is not known.
    limit: lambda => { if (!saved || !(Number(lambda) > 0)) return null; let place = 0; LOWS.forEach((low, index) => { if (Number(lambda) >= low) place = index; }); return saved[place]; },
    highest: () => saved ? Math.max(...places.map(place => good(typed(place)) ? typed(place) : saved[place])) : MIN,
    changed: () => changed().length > 0, problem,
    says: () => changed().map(place => "λ " + NAMES[place] + " cel mult " + (good(typed(place)) ? written(typed(place)) : "?") + "¢").join(", "),
    before: () => changed().map(place => written(saved[place]) + "¢").join(", "),
    undo() { draft.clear(); rows.forEach((view, place) => { if (saved) view.input.value = written(saved[place]); }); draw(); },
    // All six go at once. Resolves to "" or to what went wrong; the draft stays after a refusal.
    async save() {
      if (!saved || saving || problem()) return problem() || "Așteaptă.";
      const steps = places.map(typed), control = new AbortController(), timer = window.setTimeout(() => control.abort(), 15000);
      saving = true; draw();
      try {
        const response = await fetch("/api/v1/bot/settings", {
          method: "PUT", credentials: "same-origin", cache: "no-store", signal: control.signal,
          headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify({ buy_steps: steps.map(price => price.toFixed(2)) }),
        });
        const answer = await response.json().catch(() => ({}));
        if (!response.ok || !Array.isArray(answer.buy_steps_x100)) return typeof answer.detail === "string" ? answer.detail : "Prețurile nu s-au putut salva.";
        saved = answer.buy_steps_x100.map(value => Number(value) / 100); draft.clear();
        return "";
      } catch (error) {
        return error && error.name === "AbortError" ? "Serverul nu a răspuns. Verifică prețurile înainte să încerci din nou." : "Fără conexiune.";
      } finally { window.clearTimeout(timer); saving = false; draw(); }
    },
  };
})();
