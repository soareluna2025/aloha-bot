// The common rules in the settings: two rings for the price, two for the minutes, and what they mean.
// A ring only edits the field of its rule, exactly as typing does; saving is that of app.js, one rule at a time.
(() => {
  "use strict";
  const $ = id => document.getElementById(id), desk = window.AlohaPupitru;
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const show = (node, visible) => { if (node.hidden === visible) node.hidden = !visible; };
  const number = value => /^\d+([.,]\d+)?$/.test(String(value).trim()) ? Number(String(value).trim().replace(",", ".")) : NaN;
  const written = value => String(Math.round(value * 100) / 100).replace(".", ",");
  const RULES = {
    buy: { input: "maxBuyPriceInput", save: "saveBuyPriceButton", low: 60, high: 95, from: 60, to: 100, unit: "¢", says: "cumpără la cel mult ", field: "max_buy_price_cents_x100", parts: 100 },
    sell: { input: "minSellPriceInput", save: "saveSellPriceButton", low: 80, high: 99.99, from: 60, to: 100, unit: "¢", says: "vinde la ", field: "min_sell_price_cents_x100", parts: 100 },
    first: { input: "minMinuteInput", save: "saveMinMinuteButton", low: 1, high: 60, from: 0, to: 90, unit: "'", says: "începe la minutul ", field: "min_minute", parts: 1 },
    last: { input: "minuteInput", save: "saveMinuteButton", low: 1, high: 90, from: 0, to: 90, unit: "'", says: "se oprește la minutul ", field: "exclude_minute", parts: 1 },
  };
  const names = Object.keys(RULES), saved = {};
  let bots = [], saving = false, started = 0;
  const knob = name => $(name + "Knob"), typed = name => number($(RULES[name].input).value);
  // What the ring shows: the typed value, or the saved one while the typing makes no sense.
  const value = name => { const now = typed(name); return Number.isFinite(now) && now >= RULES[name].low && now <= RULES[name].high ? now : saved[name]; };
  const changed = () => names.filter(name => Number.isFinite(saved[name]) && Number.isFinite(typed(name)) && typed(name) !== saved[name] && !$(RULES[name].save).disabled);

  const drawPrice = desk.price($("priceLine"), knob("buy"), knob("sell")), drawMinutes = desk.minutes($("minuteLine"), knob("first"), knob("last"));

  function limits(name) {
    const { low, high } = RULES[name];
    // One cent between buying and selling; the minutes go by the saved ones, as the server checks them one by one.
    if (name === "buy") return [low, Math.min(high, value("sell") - 1)];
    if (name === "sell") return [Math.max(low, value("buy") + 1), high];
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
    const word = $(name + "Word"), right = name === "first" ? part >= 0.4 : name === "buy" ? part >= 0.3 : part >= 0.7;
    word.style.left = right ? "auto" : "calc(10px + (100% - 68px) * " + part.toFixed(4) + ")";
    word.style.right = right ? "calc(10px + (100% - 68px) * " + (1 - part).toFixed(4) + ")" : "auto";
    return part;
  }
  function axis(root, parts) {
    const width = root.clientWidth - 68;
    Array.from(root.querySelectorAll("[data-at]")).forEach(mark => { mark.style.visibility = parts.some(part => Math.abs(part - Number(mark.dataset.at)) * width < 42) ? "hidden" : "visible"; });
  }
  function meaning() {
    const buy = value("buy"), sell = value("sell"), stakes = bots.map(bot => bot.stake_mode === "fixed" ? bot.stake_amount_usdc : 0);
    const stake = stakes.length && stakes[0] > 0 && stakes.every(one => one === stakes[0]) ? stakes[0] : 10, gain = stake / buy * (sell - buy);
    const money = amount => amount.toLocaleString("ro-RO", { minimumFractionDigits: amount % 1 ? 2 : 0, maximumFractionDigits: 2 }) + " $";
    put($("meanStake"), "Cu miza de " + money(stake) + ", la prețurile astea");
    put($("meanWin"), (gain > 0 ? "+" : gain < 0 ? "−" : "") + money(Math.round(Math.abs(gain) * 100) / 100));
    put($("meanLose"), "−" + money(stake));
    put($("meanNeed"), gain > 0 ? Math.ceil(100 * buy / sell - 1e-9) + " din 100" : "nu se poate");
    return gain > 0;
  }
  function draw() {
    if (!names.every(name => Number.isFinite(saved[name]))) return;
    const prices = [spot("buy"), spot("sell")], minutes = [spot("first"), spot("last")];
    axis($("pricePanel"), prices); axis($("minutePanel"), minutes);
    drawPrice(meaning()); drawMinutes();
    names.forEach(name => { knob(name).disabled = saving; });
    const list = changed();
    show($("rulesBar"), saving || list.length > 0);
    if (!saving && list.length) {
      const said = list.map(name => RULES[name].says + written(typed(name)) + RULES[name].unit).join(", ");
      put($("rulesText"), said.charAt(0).toUpperCase() + said.slice(1));
      put($("rulesNow"), "Acum " + list.map(name => written(saved[name]) + RULES[name].unit).join(", ") + ". Se schimbă pentru toți boții.");
    }
    $("rulesSave").disabled = saving || !list.length; $("rulesUndo").disabled = saving;
    put($("rulesSave"), saving ? "Se salvează…" : "Salvează");
  }

  names.forEach(name => {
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
  // app.js saves one rule at a time and nou.js keeps 1.5 s between two saves, so they go one after the other.
  async function saveAll() {
    const list = changed().map(name => [name, typed(name)]);
    if (saving || !list.length) return;
    saving = true; draw();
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
      if (saved[name] !== wanted) break;
    }
    saving = false; draw();
  }
  $("rulesSave").addEventListener("click", saveAll);
  $("rulesUndo").addEventListener("click", () => { if (!saving) { document.dispatchEvent(new CustomEvent("aloha:forget-drafts")); draw(); } });

  document.addEventListener("input", draw);
  // "−" and "+" write into the field from a click.
  document.addEventListener("click", event => { if (event.target.closest && event.target.closest(".step")) { settle(); draw(); } });
  document.addEventListener("aloha:dashboard", event => {
    const data = event.detail || {}, settings = data.bot_settings || {};
    names.forEach(name => { const next = Number(settings[RULES[name].field]); if (next > 0) saved[name] = next / RULES[name].parts; });
    if (Array.isArray(data.bots)) bots = data.bots;
    draw();
  });
  window.addEventListener("resize", draw);
  window.addEventListener("hashchange", () => window.requestAnimationFrame(draw));
})();
