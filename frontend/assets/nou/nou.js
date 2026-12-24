// New interface: tabs and the summary on the first tab. Every command, saved setting and piece of
// data comes from app.js, shared with the main page; this file only rearranges what app.js shows.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const put = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const show = (node, visible) => { if (node.hidden === visible) node.hidden = !visible; };

  // Tabs live in the address (#meciuri), so the back gesture works too.
  const pages = all("[data-page]");
  function openTab() {
    const wanted = location.hash.slice(1);
    const current = pages.some(page => page.dataset.page === wanted) ? wanted : "acasa";
    pages.forEach(page => show(page, page.dataset.page === current));
    all("[data-tab]").forEach(tab => {
      if (tab.dataset.tab === current) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });
    window.scrollTo(0, 0);
  }
  window.addEventListener("hashchange", openTab);
  openTab();

  // These lists are always open here.
  ["nextMatchToggle", "historyToggle", "connectivityToggle"].forEach(id => $(id).click());

  // One setting is open at a time.
  function openSetting(name) {
    all("[data-setting]").forEach(item => {
      const button = item.querySelector(".setting-toggle");
      const open = item.dataset.setting === name;
      button.setAttribute("aria-expanded", String(open));
      show($(button.getAttribute("aria-controls")), open);
    });
  }
  all("[data-setting]").forEach(item => item.querySelector(".setting-toggle").addEventListener("click", event => {
    openSetting(event.currentTarget.getAttribute("aria-expanded") === "true" ? "" : item.dataset.setting);
  }));
  $("homeAlert").addEventListener("click", () => { location.hash = "setari"; openSetting("connections"); });

  // START and STOP share one place. A double tap must never stop the bot and start it again.
  const start = $("startButton"), stop = $("stopButton");
  let swappedAt = 0;
  document.addEventListener("click", event => {
    const button = event.target.closest && event.target.closest(".power");
    if (!button) return;
    const refused = Date.now() - swappedAt < 1500 ||
      (button === start && !window.confirm("Pornești botul? Cumpără și vinde cu bani reali."));
    if (refused) { event.preventDefault(); event.stopPropagation(); }
  }, true);

  const plain = value => String(value || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();
  const shortPrice = value => value.replace(/[.,]00(?=¢)/, "");
  const inProgress = card => {
    const data = card.querySelector(".match-countdown").dataset;
    return data.live === "true" || data.paused === "true";
  };
  const teamName = (card, side) => card.querySelector("." + side + " .match-team-name").textContent;

  function header() {
    const status = $("botControlStatus").textContent;
    const offline = $("headerDot").classList.contains("offline");
    const titles = { ACTIV: "Bot pornit", INACTIV: "Bot oprit", "SE PORNEȘTE": "Botul pornește…", "SE OPREȘTE": "Botul se oprește…" };
    put($("botTitle"), titles[status] || "Se încarcă…");
    $("headerDot").classList.toggle("bot-on", !offline && status === "ACTIV");
    show($("headerState"), offline);
    const stopping = !stop.disabled || (status !== "INACTIV" && Boolean(titles[status]));
    if (stop.hidden === stopping) { swappedAt = Date.now(); show(stop, stopping); show(start, !stopping); }
  }

  function matches() {
    const cards = all(".next-match", $("nextMatchDetails"));
    const live = cards.filter(inProgress), next = cards.filter(card => !inProgress(card));
    cards.forEach(card => {
      card.classList.toggle("is-live", live.includes(card));
      const heading = card === live[0] ? "Live" : card === next[0] ? "Urmează" : "";
      if (heading) { if (card.dataset.heading !== heading) card.dataset.heading = heading; }
      else if (card.dataset.heading) delete card.dataset.heading;
    });
    return { cards, live, next };
  }

  function homeMatch({ live, next }) {
    const byKickoff = next.slice().sort((a, b) =>
      Number(a.querySelector(".match-countdown").dataset.kickoff || Infinity) - Number(b.querySelector(".match-countdown").dataset.kickoff || Infinity));
    const card = byKickoff[0] || live[0];
    put($("homeMatchLabel"), card && !byKickoff[0] ? "Meci live" : "Următorul meci");
    const teams = $("homeMatchTeams");
    const key = card ? ["home", "away"].map(side => {
      const logo = card.querySelector("." + side + " .match-team-logo");
      return teamName(card, side) + "|" + (logo.hidden ? "" : logo.getAttribute("src") || "");
    }).join("|") : "";
    if (teams.dataset.key !== key) {
      teams.dataset.key = key;
      teams.replaceChildren();
      if (!card) teams.textContent = "Niciun meci în listă";
      else ["home", "away"].forEach((side, index) => {
        const logo = card.querySelector("." + side + " .match-team-logo");
        if (index) teams.append("–");
        if (!logo.hidden && logo.getAttribute("src")) {
          const small = document.createElement("img");
          small.alt = ""; small.referrerPolicy = "no-referrer"; small.src = logo.getAttribute("src");
          teams.append(small);
        }
        const name = document.createElement("span");
        name.textContent = teamName(card, side);
        teams.append(name);
      });
    }
    put($("homeMatchTime"), !card ? "" : byKickoff[0] ? card.querySelector(".match-countdown").textContent
      : card.querySelector(".match-score").textContent);
    put($("homeMatchPrice"), card ? card.querySelector(".match-price").textContent : "");
  }

  function position({ live }) {
    const root = $("polymarketOpenPosition");
    const title = root.querySelector(".account-position-title");
    $("positionCard").classList.toggle("is-open", Boolean(title));
    show($("positionNone"), root.childElementCount === 0);
    const wanted = title ? plain(title.textContent) : "";
    const card = wanted && live.find(item => ["home", "away"].every(side => wanted.includes(plain(teamName(item, side)))));
    const minute = card && card.querySelector(".min-val");
    put($("positionLive"), card ? [minute ? minute.textContent : "", card.querySelector(".match-score").textContent].filter(Boolean).join("  ") : "");
  }

  function withdrawal() {
    const [, reserve, hours, wallet] = $("withdrawalSummary").textContent.split(" · ");
    const enabled = Boolean(wallet);
    const every = !hours ? "" : hours === "1h" ? "la fiecare oră" : "la fiecare " + parseInt(hours, 10) + " ore";
    const info = enabled ? "Păstrează " + reserve + ", " + every : reserve ? "Oprită" : "—";
    const count = $("withdrawalCountdown"), time = count.hidden ? "" : count.querySelector("strong").textContent;
    const label = count.querySelector("small").textContent;
    put($("withdrawalTitle"), enabled ? "Retragere în " + wallet : "Retragere automată");
    put($("homeWithdrawalTitle"), enabled ? "Retragere în " + wallet : "Retragere automată");
    put($("withdrawalInfo"), label === "ÎN CURS" ? "Transfer în curs" : enabled ? info : "Alege Modifică pentru a o porni.");
    put($("homeWithdrawalInfo"), label === "ÎN CURS" ? "Transfer în curs" : info);
    put($("homeWithdrawalTime"), time === "SE VERIFICĂ" ? "Se verifică" : time);
    show($("withdrawalOff"), !enabled && Boolean(reserve));
    put($("withdrawalToggle"), $("withdrawalToggle").getAttribute("aria-expanded") === "true" ? "Închide" : "Modifică");
  }

  function settings() {
    all("[data-from]").forEach(node => {
      const save = node.closest("[data-setting]").querySelector(".btn-main");
      const value = $(node.dataset.from).textContent;
      put(node, save.disabled ? shortPrice(value).replace(" MIN", "'") : "nesalvat");
      node.classList.toggle("warn", !save.disabled);
    });
    const options = all(".telegram-option-input");
    const master = $("telegramMasterToggle");
    const on = options.filter(input => input.checked).length;
    const off = master.checked === false;
    put($("telegramRowValue"), master.disabled ? "—" : off ? "Oprite" : on === options.length ? "Toate" : on + " din " + options.length);
    $("telegramRowValue").classList.toggle("warn", off);

    const services = all("#connectivityContent .connection-status");
    const down = services.filter(node => !node.classList.contains("online"));
    // Right after a restart the services are only "not checked yet": that is not an alert.
    const names = down.filter(node => !["NEVERIFICAT", "UNKNOWN"].includes(node.textContent))
      .map(node => node.previousElementSibling.textContent);
    put($("connectionsRowValue"), !services.length ? "—" : down.length ? (services.length - down.length) + " din " + services.length : "Toate merg");
    $("connectionsRowValue").classList.toggle("warn", down.length > 0);
    show($("homeAlert"), names.length > 0);
    put($("homeAlert"), names.length ? "Fără conexiune: " + names.join(", ") : "");
  }

  function history() {
    all(".history-result").forEach(node => node.classList.toggle("is-gain", node.textContent.startsWith("+")));
  }

  function sync() {
    header();
    const list = matches();
    homeMatch(list);
    position(list);
    withdrawal();
    settings();
    history();
  }
  let queued = false;
  // Follows what app.js writes; put() and show() skip equal values, so this settles by itself.
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; sync(); });
  }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["class", "disabled", "hidden", "src"] });
  document.addEventListener("input", sync);
  sync();
})();
