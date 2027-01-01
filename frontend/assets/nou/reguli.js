// The common rules in the settings: the price of the sale, two rings for the minutes, and one save bar for all,
// the steps of the purchase (trepte.js) included. A ring only edits the field of its rule, exactly as typing does; saving is that of app.js, one rule at a time.
(() => {
  "use strict";
  const $ = id => document.getElementById(id), desk = window.AlohaPupitru, steps = window.AlohaTrepte;
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const show = (node, visible) => { if (node.hidden === visible) node.hidden = !visible; };
  const number = value => /^\d+([.,]\d+)?$/.test(String(value).trim()) ? Number(String(value).trim().replace(",", ".")) : NaN;
  const written = value => String(Math.round(value * 100) / 100).replace(".", ",");
  const RULES = {
    sell: { input: "minSellPriceInput", save: "saveSellPriceButton", low: 80, high: 99.99, from: 60, to: 100, unit: "¢", says: "vinde la ", field: "min_sell_price_cents_x100", parts: 100 },
    first: { input: "minMinuteInput", save: "saveMinMinuteButton", low: 1, high: 60, from: 0, to: 90, unit: "'", says: "începe la minutul ", field: "min_minute", parts: 1 },
    last: { input: "minuteInput", save: "saveMinuteButton", low: 1, high: 90, from: 0, to: 90, unit: "'", says: "se oprește la minutul ", field: "exclude_minute", parts: 1 },
  };
  const names = Object.keys(RULES), rings = ["first", "last"], saved = {};
  let saving = false, started = 0;
  const knob = name => $(name + "Knob"), typed = name => number($(RULES[name].input).value);
  // What the ring shows: the typed value, or the saved one while the typing makes no sense.
  const value = name => { const now = typed(name); return Number.isFinite(now) && now >= RULES[name].low && now <= RULES[name].high ? now : saved[name]; };
  const changed = () => names.filter(name => Number.isFinite(saved[name]) && Number.isFinite(typed(name)) && typed(name) !== saved[name] && !$(RULES[name].save).disabled);

  const drawMinutes = desk.minutes($("minuteLine"), knob("first"), knob("last"));

  function limits(name) {
    const { low, high } = RULES[name];
    // The minutes go by the saved ones, as the server checks them one by one.
    return name === "first" ? [low, Math.min(high, saved.last - 1)] : [Math.max(low, saved.first + 1), high];
  }
  function write(name, next) {
    if (saving || !Number.isFinite(saved[name])) return;
    const [low, high] = limits(name), input = $(RULES[name].input), text = written(Math.min(high, Math.max(low, next)));
    if (input.value === text) return;
    input.value = input.type === "number" ? text.replace(",", ".") : text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }
  // Back to the saved value is no change at all: app.js forgets the draft.
  function settle() { if (!saving && names.every(name => typed(name) === saved[name])) document.dispatchEvent(new CustomEvent("aloha:forget-drafts")); }

  function spot(name) {
    const { from, to, unit } = RULES[name], node = knob(name), part = (value(name) - from) / (to - from), left = "calc(34px + (100% - 68px) * " + part.toFixed(4) + ")";
    if (node.style.left !== left) node.style.left = left;
    put(node.firstElementChild, written(value(name)) + unit);
    node.classList.toggle("is-small", written(value(name)).length > 4);
    node.setAttribute("aria-valuenow", String(value(name))); node.setAttribute("aria-valuetext", RULES[name].says + written(value(name)) + unit);
    // The words under a ring stay on the panel: to its right near the left edge, to its left near the right edge.
    const word = $(name + "Word"), right = name === "first" ? part >= 0.4 : part >= 0.7;
    word.style.left = right ? "auto" : "calc(10px + (100% - 68px) * " + part.toFixed(4) + ")";
    word.style.right = right ? "calc(10px + (100% - 68px) * " + (1 - part).toFixed(4) + ")" : "auto";
    return part;
  }
  function axis(root, parts) {
    const width = root.clientWidth - 68;
    Array.from(root.querySelectorAll("[data-at]")).forEach(mark => { mark.style.visibility = parts.some(part => Math.abs(part - Number(mark.dataset.at)) * width < 42) ? "hidden" : "visible"; });
  }
  // Why nothing can be saved as it is now; "" = all is well.
  function problem() {
    const sell = typed("sell");
    if (!(Number.isFinite(sell) && sell >= RULES.sell.low && sell <= RULES.sell.high)) return "Vinde la: între 80 și 99,99¢.";
    return steps.problem() || (sell <= steps.highest() ? "Prețul de vânzare trebuie să fie peste toate cele de cumpărare." : "");
  }
  function draw() {
    if (!names.every(name => Number.isFinite(saved[name]))) return;
    axis($("minutePanel"), rings.map(spot)); drawMinutes();
    rings.forEach(name => { knob(name).disabled = saving; });
    const list = changed(), dirty = list.length > 0 || steps.changed() || typed("sell") !== saved.sell;
    show($("rulesBar"), saving || dirty);
    const wrong = problem();
    if (!saving && dirty) {
      const said = [steps.says(), ...list.map(name => RULES[name].says + written(typed(name)) + RULES[name].unit)].filter(Boolean).join(", ");
      put($("rulesText"), wrong || (said[0] === "λ" ? said : said.charAt(0).toUpperCase() + said.slice(1)));
      put($("rulesNow"), wrong ? "" : "Acum " + [steps.before(), ...list.map(name => written(saved[name]) + RULES[name].unit)].filter(Boolean).join(", ") + ". Se schimbă pentru toți boții.");
    }
    $("rulesBar").classList.toggle("is-wrong", Boolean(wrong));
    $("rulesSave").disabled = saving || Boolean(wrong) || !(list.length || steps.changed()); $("rulesUndo").disabled = saving;
    put($("rulesSave"), saving ? "Se salvează…" : "Salvează");
  }

  rings.forEach(name => {
    const rule = RULES[name], node = knob(name), step = 1;
    desk.handle(node, {
      start() { started = value(name); },
      move(x) { const width = node.parentNode.clientWidth - 68; if (width > 0) write(name, Math.round(started + x / width * (rule.to - rule.from))); },
      end: settle,
      tap() {
        const row = $(rule.input).closest(".rule"), open = row.classList.contains("is-open");
        Array.from(document.querySelectorAll(".rule.is-open")).forEach(other => other.classList.remove("is-open"));
        // Right under the drawing that was touched.
        node.parentNode.after(row.parentNode);
        row.classList.toggle("is-open", !open);
      },
      key(by) { write(name, Math.round(value(name)) + by * step); settle(); },
    });
  });

  const wait = time => new Promise(done => window.setTimeout(done, time));
  let telling = 0;
  async function saveSteps() {
    const refused = await steps.save();
    put($("toast"), refused || "Prețurile de cumpărare au fost salvate."); show($("toast"), true);
    window.clearTimeout(telling); telling = window.setTimeout(() => show($("toast"), false), 4200);
    return !refused;
  }
  // app.js saves one rule at a time and nou.js keeps 1.5 s between two saves, so they go one after the other.
  async function saveAll() {
    const list = changed().map(name => [name, typed(name)]);
    if (saving || problem() || !(list.length || steps.changed())) return;
    saving = true; draw();
    // The server keeps every purchase price under the sale: the steps go first while they fit under the saved one.
    const afterSale = steps.changed() && steps.highest() >= saved.sell;
    if (steps.changed() && !afterSale && !(await saveSteps())) { saving = false; draw(); return; }
    for (let i = 0; i < list.length; i++) {
      const [name, wanted] = list[i], button = $(RULES[name].save);
      if (i) await wait(1600);
      button.click();
      // nou.js may have kept it back, too close to another save: once more.
      if (!button.disabled) { await wait(1600); button.click(); }
      const until = Date.now() + 16000;
      while (saved[name] !== wanted && Date.now() < until) {
        await wait(120);
        if (saved[name] !== wanted && !button.disabled) break;  // refused: app.js has said why, the draft stays
      }
      if (saved[name] !== wanted) { saving = false; draw(); return; }
    }
    if (afterSale) await saveSteps();
    saving = false; draw();
  }
  $("rulesSave").addEventListener("click", saveAll);
  $("rulesUndo").addEventListener("click", () => { if (!saving) { document.dispatchEvent(new CustomEvent("aloha:forget-drafts")); steps.undo(); draw(); } });

  document.addEventListener("input", draw);
  // "−" and "+" write into the field from a click.
  document.addEventListener("click", event => { if (event.target.closest && event.target.closest(".step")) { settle(); draw(); } });
  document.addEventListener("aloha:dashboard", event => {
    const data = event.detail || {}, settings = data.bot_settings || {};
    names.forEach(name => { const next = Number(settings[RULES[name].field]); if (next > 0) saved[name] = next / RULES[name].parts; });
    draw();
  });
  window.addEventListener("resize", draw);
  window.addEventListener("hashchange", () => window.requestAnimationFrame(draw));
})();
