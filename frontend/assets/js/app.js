(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const API_BASE = "";
  const nativeFetch = window.fetch.bind(window);
  const API_FETCH_TIMEOUT_MS = 9000;

  function fetchWithTimeout(url, options = {}, timeoutMs = API_FETCH_TIMEOUT_MS) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
    return nativeFetch(url, { ...options, signal: controller.signal }).finally(() => window.clearTimeout(timeout));
  }

  function apiHeaders(headers = {}) { return { ...headers }; }
  function showLogin(message = "") {
    state.authenticated = false;
    if (state.socket) { const current = state.socket; state.socket = null; current.close(); }
    if ($("loginOverlay")) $("loginOverlay").hidden = false;
    if ($("loginError")) $("loginError").textContent = message;
    setConnection(false, "AUTENTIFICARE NECESARĂ");
  }
  function hideLogin() {
    state.authenticated = true;
    $("loginOverlay").hidden = true;
    $("loginError").textContent = "";
  }
  async function loginWithPassword(password) {
    const button = $("loginButton");
    button.disabled = true;
    try {
      const response = await fetchWithTimeout(API_BASE + "/api/v1/auth/login", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ password }), cache: "no-store"
      });
      if (response.status === 429) {
        const minutes = Math.max(1, Math.ceil(Number(response.headers.get("Retry-After")) / 60) || 15);
        throw new Error(`Prea multe încercări. Încearcă din nou peste ${minutes} min.`);
      }
      if (!response.ok) throw new Error(response.status === 401 ? "Parolă incorectă." : "Autentificarea nu este disponibilă.");
      hideLogin();
      await refresh();
      connectSocket();
    } catch (error) { showLogin(error.message || "Autentificare eșuată."); }
    finally { button.disabled = false; $("loginPassword").value = ""; }
  }
  async function logoutDashboard() {
    try { await fetchWithTimeout(API_BASE + "/api/v1/auth/logout", { method: "POST", credentials: "same-origin", cache: "no-store" }); }
    finally {
      if (state.socket) state.socket.close();
      showLogin("Sesiunea a fost închisă.");
    }
  }
  const state = { authenticated: false, connected: false, snapshot: null, socket: null, toastTimer: null, nextMatchesExpanded: false, tradingSettingsExpanded: false, historyExpanded: false, connectivityExpanded: false, controlPending: false, startPending: false, stopPending: false, buyPriceDirty: false, buyPriceSavePending: false, sellPriceDirty: false, sellPriceSavePending: false, minSellPriceCentsX100: 9900, stakeDirty: false, stakeDraftValid: false, stakeSavePending: false, stakeMode: "fixed", stakeAmountUsdc: 100, authInProgress: false, refreshPromise: null, maxBuyPriceCents: 85, excludeMinute: 70, minMinute: 15 };

  const text = (id, value) => { const node = $(id); if (node) node.textContent = value == null || value === "" ? "—" : String(value); };
  const money = (value, currency = "USDC") => {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
    return Number(value).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " " + currency;
  };
  const safeArray = (value) => Array.isArray(value) ? value : [];

  function toast(message) {
    const node = $("toast");
    node.textContent = message;
    node.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { node.hidden = true; }, 4200);
  }

  function setConnection(connected, message) {
    state.connected = connected;
    $("headerDot").className = "state-dot " + (connected ? "online" : "offline");
    text("headerState", message || (connected ? "API CONECTAT" : "API INDISPONIBIL"));
    if (!connected) {
      const start = $("startButton"), stop = $("stopButton");
      if (start) start.disabled = true;
      if (stop) stop.disabled = true;
    }
  }

  function statusClass(status) {
    const value = String(status || "").toLowerCase();
    if (["connected", "online", "ok", "healthy", "ready"].includes(value)) return "online";
    if (["disconnected", "offline", "error", "failed"].includes(value)) return "offline";
    if (["degraded", "stale", "warning"].includes(value)) return "warning";
    return "";
  }

  function renderConnections(connections) {
    const map = [
      ["aloha_api", "connectionAloha"],
      ["telegram", "connectionTelegram"],
      ["sqlite", "connectionSqlite"],
      ["polymarket", "connectionPolymarket"],
      ["market_prices", "connectionPrices"]
    ];
    let online = 0;
    for (const [key, id] of map) {
      const item = connections && connections[key];
      const status = item && typeof item === "object" ? item.status : item;
      const label = status ? String(status).replaceAll("_", " ").toUpperCase() : "NEVERIFICAT";
      text(id, label);
      $(id).className = "connection-status " + statusClass(status);
      if (statusClass(status) === "online") online++;
    }
    text("connectivitySummary", online + " DIN " + map.length + " ACTIVE");
    $("connectivityContent").hidden = !state.connectivityExpanded;
    $("connectivityToggle").setAttribute("aria-expanded", String(state.connectivityExpanded));
    $("connectivityToggle").classList.toggle("is-expanded", state.connectivityExpanded);
  }

  function renderPosition(position, currency) {
    const empty = !position;
    $("positionEmpty").hidden = !empty;
    $("positionDetails").hidden = empty;
    if (empty) { text("positionMeta", "FĂRĂ POZIȚIE"); return; }
    text("positionMeta", position.status || "ACTIVĂ");
    text("positionMatch", position.match_name || [position.home, position.away].filter(Boolean).join(" vs "));
    text("positionMarket", position.market || "OVER 0.5 YES");
    text("positionPrice", position.average_entry_price == null ? "—" : Number(position.average_entry_price).toFixed(3));
    text("positionShares", position.filled_shares == null ? "—" : Number(position.filled_shares).toLocaleString("ro-RO"));
    text("positionInvested", money(position.invested, currency));
    text("positionMinute", position.entry_minute == null ? "—" : position.entry_minute + "'");
  }

  // Same labels and colours as matchTimeBadge in AlohaScan.
  function matchTimeBadge(status, elapsed, extra) {
    const minute = Number(elapsed) || 0;
    const added = Number(extra) > 0 ? Number(extra) : 0;
    if (status === "1H" || status === "2H") {
      const half = status === "1H" ? "R1" : "R2", end = status === "1H" ? 45 : 90;
      if (added) return { dot: true, color: "#f97316", text: half + " · " + minute + "+" + added + "'" };
      if (minute <= end) return { dot: true, color: status === "1H" ? "#22c55e" : "#3b82f6", text: half + " · " + minute + "'" };
      return { dot: true, color: "#f97316", text: half + " · " + end + "+" + (minute - end) + "'" };
    }
    if (status === "HT" || status === "BT") return { dot: false, color: "#eab308", text: "PAUZĂ · HT" };
    if (status === "ET") return { dot: true, color: "#ef4444", text: "EXTRA · " + minute + (added ? "+" + added : "") + "'" };
    if (status === "P") return { dot: true, color: "#a855f7", text: "PENALTYURI" };
    return { dot: true, color: "var(--ac)", text: minute ? minute + (added ? "+" + added : "") + "'" : "" };
  }

  // The dot pulses only while AlohaScan data for this match is fresh and the dashboard is connected.
  function updateLiveSignal(node) {
    const dot = node.querySelector(".min-dot");
    if (!dot) return;
    const updated = Date.parse(node.dataset.updated || "");
    const fresh = state.connected && Number.isFinite(updated) && Date.now() - updated <= 90000;
    dot.classList.toggle("is-stale", !fresh);
    dot.title = fresh ? "Primește date" : "Fără date noi";
  }

  function renderLiveBadge(node) {
    const badge = matchTimeBadge(node.dataset.status, node.dataset.minute, node.dataset.added);
    const pill = document.createElement("span");
    pill.className = "lc-status";
    if (badge.dot) {
      const live = document.createElement("span");
      live.className = "lc-live";
      live.textContent = "LIVE";
      const dot = document.createElement("span");
      dot.className = "min-dot";
      dot.style.background = badge.color;
      pill.append(live, dot);
    }
    if (badge.text) {
      const value = document.createElement("span");
      value.className = "min-val";
      value.style.color = badge.color;
      value.textContent = badge.text;
      pill.append(value);
    }
    node.replaceChildren(pill);
    updateLiveSignal(node);
  }

  function updateMatchCountdown(node) {
    node.classList.remove("is-urgent");
    if (node.dataset.live === "true" || node.dataset.paused === "true") { renderLiveBadge(node); return; }
    if (!node.dataset.kickoff) { node.textContent = "—"; return; }
    const kickoff = Number(node.dataset.kickoff);
    if (!Number.isFinite(kickoff)) { node.textContent = "—"; return; }
    const remaining = Math.max(0, kickoff - Date.now());
    const total = Math.floor(remaining / 1000);
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const seconds = total % 60;
    node.textContent = [hours, minutes, seconds].map(value => String(value).padStart(2, "0")).join(":");
    node.classList.toggle("is-urgent", remaining > 0 && remaining <= 1800000);
  }

  function renderNextMatch(match, selectedMatches) {
    const matches = safeArray(selectedMatches);
    const listed = matches.length ? matches : (match ? [match] : []);
    // The bet is drawn with the same card, but only the first screen shows it (nou.js).
    const bet = (state.snapshot && state.snapshot.bet_match) || null;
    const queue = bet ? [bet, ...listed] : listed;
    const empty = listed.length === 0;
    $("nextMatchEmpty").hidden = !state.nextMatchesExpanded || !empty;
    $("nextMatchDetails").hidden = !state.nextMatchesExpanded || queue.length === 0;
    const toggle = $("nextMatchToggle");
    if (toggle) {
      toggle.setAttribute("aria-expanded", state.nextMatchesExpanded ? "true" : "false");
      toggle.classList.toggle("is-expanded", state.nextMatchesExpanded);
    }
    text("selectedMatchCount", listed.length + (listed.length === 1 ? " SELECTAT" : " SELECTATE"));
    const root = $("nextMatchDetails");

    const make = (tag, className) => {
      const node = document.createElement(tag);
      node.className = className;
      return node;
    };

    const formatKickoff = (date) => {
      if (!date || Number.isNaN(date.getTime())) return { date: "DATĂ NESTABILITĂ", time: "" };
      const parts = new Intl.DateTimeFormat("ro-RO", {
        timeZone: "Europe/Stockholm",
        day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"
      }).formatToParts(date);
      const get = type => (parts.find(part => part.type === type) || {}).value || "";
      return {
        date: get("day") + " " + get("month").replace(".", "").toUpperCase(),
        time: get("hour") + ":" + get("minute")
      };
    };

    const createTeam = (sideName) => {
      const side = make("div", "match-side " + sideName);
      const crestRow = make("div", "match-crest-row");
      const logo = make("img", "match-team-logo");
      logo.alt = "";
      logo.loading = "lazy";
      logo.referrerPolicy = "no-referrer";
      logo.hidden = true;
      const fallback = make("span", "team-logo-fallback");
      fallback.hidden = true;
      const marker = make("span", "red-card-marker");
      marker.setAttribute("role", "img");
      marker.hidden = true;
      const count = make("span", "red-card-count");
      count.hidden = true;
      marker.append(count);
      if (sideName === "home") crestRow.append(logo, fallback, marker);
      else crestRow.append(marker, logo, fallback);
      const name = make("strong", "match-team-name");
      side.append(crestRow, name);
      side._matchElements = { logo, fallback, marker, count, name };
      logo.addEventListener("error", () => {
        if (logo.dataset.logoUrl === logo.getAttribute("src")) {
          logo.dataset.failed = "true";
          logo.hidden = true;
          fallback.hidden = false;
        }
      });
      return side;
    };

    const updateTeam = (side, teamValue, redCount) => {
      const team = teamValue && typeof teamValue === "object" ? teamValue : { name: teamValue };
      const els = side._matchElements;
      const logoUrl = String(team.logo || team.logo_url || "");
      const initials = String(team.name || "—").trim().slice(0, 3).toUpperCase();
      els.name.textContent = team.name || "—";
      els.fallback.textContent = initials;
      if (logoUrl) {
        if (els.logo.dataset.logoUrl !== logoUrl) {
          els.logo.dataset.logoUrl = logoUrl;
          els.logo.dataset.failed = "";
          els.logo.src = logoUrl;
        }
        const failed = els.logo.dataset.failed === "true";
        els.logo.hidden = failed;
        els.fallback.hidden = !failed;
      } else {
        els.logo.dataset.logoUrl = "";
        els.logo.dataset.failed = "";
        els.logo.removeAttribute("src");
        els.logo.hidden = true;
        els.fallback.hidden = false;
      }
      const reds = Math.max(0, Number(redCount) || 0);
      els.marker.hidden = reds === 0;
      els.marker.setAttribute("aria-label", reds + (reds === 1 ? " cartonaș roșu" : " cartonașe roșii"));
      els.count.hidden = reds <= 1;
      els.count.textContent = reds > 1 ? String(reds) : "";
    };

    const formatQuoteAge = (value, source) => {
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return "AȘTEPTARE";
      const time = date.toLocaleTimeString("ro-RO", {
        timeZone: "Europe/Stockholm",
        hour: "2-digit", minute: "2-digit", second: "2-digit"
      }) + "." + String(date.getMilliseconds()).padStart(3, "0");
      const age = Math.max(0, Date.now() - date.getTime()) / 1000;
      const sourceLabel = source === "websocket" ? "WS" :
        (source === "rest" || source === "rest_reconciliation" ? "REST" :
        (source === "stale" ? "STALE" : "OFF"));
      return sourceLabel + " · " + time + " · " + age.toFixed(1).replace(".", ",") + " s";
    };

    const quoteReasonLabel = (reason, detail, ageSeconds) => {
      const code = String(reason || "");
      if (code === "order_book_not_valid") {
        if (detail === "no_asks") return "FĂRĂ OFERTE DE VÂNZARE";
        if (detail === "stale") {
          const age = Number(ageSeconds);
          return Number.isFinite(age) && age >= 0 ? "CARNET VECHI · " + age + " s" : "CARNET VECHI";
        }
      }
      if (code === "event_not_found") return "FĂRĂ EVENIMENT POLYMARKET";
      if (code === "over_0_5_market_not_found") return "FĂRĂ PIAȚĂ OVER 0.5";
      if (code === "event_ambiguous") return "EVENIMENT AMBIGUU";
      if (code === "market_not_accepting_orders" || code === "market_closed_or_status_unknown") return "PIAȚĂ ÎNCHISĂ";
      if (code === "order_book_not_valid") return "CARNET INVALID";
      if (code.startsWith("event_discovery_unavailable") || code.startsWith("market_data_unavailable")) return "POLYMARKET INDISPONIBIL";
      return "COTAȚIE INDISPONIBILĂ";
    };

    const createCard = () => {
      const card = make("article", "next-match");
      const meta = make("div", "match-meta");
      const competition = make("strong", "match-competition");
      const price = make("strong", "match-price");
      const lambda = make("strong", "match-lambda");
      const average = make("strong", "match-average");
      const action = make("div", "match-action");
      const date = make("div", "match-date");
      const dateTime = make("span", "match-date-time");
      const dateDay = make("span", "match-date-day");
      date.append(dateTime, dateDay);
      meta.append(competition, lambda, average, action, date);
      const teams = make("div", "match-teams");
      const priceUpdated = make("span", "match-price-updated");
      const home = createTeam("home");
      const center = make("div", "match-center");
      const countdown = make("span", "match-countdown");
      const score = make("strong", "match-score");
      center.append(countdown, score);
      const away = createTeam("away");
      teams.append(price, home, center, away);
      card.append(meta, teams, priceUpdated);
      card._matchElements = { competition, price, priceUpdated, lambda, average, action, dateTime, dateDay, home, away, countdown, score };
      return card;
    };

    const existing = new Map(Array.from(root.children).map(node => [node.dataset.matchId, node]));
    const desired = [];
    const liveCodes = new Set(["1H", "2H", "LIVE", "ET", "P"]);
    const pausedCodes = new Set(["HT", "BT"]);

    queue.forEach((item, index) => {
      const key = String(item.source_match_id || item.fixture_id || ("match-" + index));
      let card = existing.get(key);
      if (!card) card = createCard();
      card.dataset.matchId = key;
      card.classList.toggle("is-choice", item !== bet && Boolean(state.nextChoice) && state.nextChoice === key);
      card.classList.toggle("is-bet", item === bet);
      const els = card._matchElements;
      const homeTeam = item.home && typeof item.home === "object" ? item.home : {};
      const awayTeam = item.away && typeof item.away === "object" ? item.away : {};
      const country = String(item.competition_country || homeTeam.country || awayTeam.country || "").trim();
      const competitionName = String(item.competition || "").trim();
      els.competition.textContent =
        [country.toUpperCase(), competitionName].filter(Boolean).join(" · ") || "COMPETIȚIE NECUNOSCUTĂ";
      const quote = item.market_quote && typeof item.market_quote === "object" ? item.market_quote : null;
      const askCents = quote && quote.quoted && quote.best_ask != null ? Number(quote.best_ask) * 100 : NaN;
      if (Number.isFinite(askCents)) {
        els.price.textContent = askCents.toFixed(1).replace(".", ",") + "¢";
        els.price.title = "Best ask OVER 0.5 YES pe Polymarket (citire privată read-only).";
        els.priceUpdated.dataset.quoteTimestamp = quote.quote_at_utc || "";
        els.priceUpdated.dataset.quoteSource = quote.source || "";
        els.priceUpdated.textContent = formatQuoteAge(quote.quote_at_utc, quote.source);
        els.priceUpdated.title = "Cotație doar pentru afișare. Nu se plasează ordine.";
      } else {
        els.price.textContent = "—";
        els.priceUpdated.dataset.quoteTimestamp = "";
        els.priceUpdated.dataset.quoteSource = "";
        els.priceUpdated.textContent = quote
          ? quoteReasonLabel(quote.reason, quote.detail, quote.book_age_seconds)
          : "COTAȚIE PRIVATĂ ÎN AȘTEPTARE";
        els.priceUpdated.title = quote
          ? "Motiv tehnic: " + String(quote.reason || "necunoscut") + (quote.detail ? " / " + quote.detail : "")
          : "Prima citire a cotațiilor private nu a rulat încă.";
        els.price.title = "Cotație indisponibilă.";
      }
      const lambdaValue = item.lambda_total;
      const lambdaText = lambdaValue !== null && lambdaValue !== undefined && Number.isFinite(Number(lambdaValue))
        ? Number(lambdaValue).toFixed(2) : "—";
      if (els.lambda.textContent !== "λ " + lambdaText) {
        const sign = make("span", "lambda-sign");
        sign.textContent = "λ ";
        els.lambda.replaceChildren(sign, lambdaText);
      }
      const action = item.action && typeof item.action === "object" ? item.action : null;
      const playing = liveCodes.has(String(item.status_short || "").toUpperCase()) || pausedCodes.has(String(item.status_short || "").toUpperCase());
      els.average.textContent = !playing ? "" : action && Number.isFinite(Number(action.average))
        ? Number(action.average).toFixed(2).replace(".", ",") : "—";
      els.average.title = action ? action.points + " puncte strânse" : "";
      if (item === bet) {
        // Bought at / price now / sells at take the places of price, average and lambda.
        const cents = value => value != null && value !== "" && Number.isFinite(Number(value)) ? Number(value).toFixed(1).replace(".", ",") + "¢" : "—";
        const order = safeArray(state.snapshot.pending_orders).find(entry => String(entry.side).toUpperCase() === "BUY");
        card.classList.toggle("is-order", bet.bought_cents == null);
        els.average.textContent = els.price.textContent;
        els.price.textContent = cents(bet.bought_cents != null ? bet.bought_cents : order && order.price != null ? Number(order.price) * 100 : null);
        els.lambda.textContent = cents((state.snapshot.bot_settings || {}).min_sell_price_cents_exact);
      }
      const parts = !playing ? [] : action
        ? [[action.shots_on_target, "pe poartă"], [action.other_shots, "alte șuturi"], [action.corners, "cornere"]] : [["", "fără statistici live"]];
      const partsKey = JSON.stringify(parts);
      if (els.action.dataset.key !== partsKey) {
        els.action.dataset.key = partsKey;
        els.action.replaceChildren(...parts.map(([count, label]) => {
          const part = make("span", "action-part");
          if (count !== "") { const number = make("b", ""); number.textContent = String(count); part.append(number, " "); }
          part.append(label);
          return part;
        }));
      }
      const kickoff = item.kickoff_utc ? new Date(item.kickoff_utc) : null;
      const kickoffLabel = formatKickoff(kickoff);
      els.dateTime.textContent = kickoffLabel.time;
      els.dateDay.textContent = kickoffLabel.date;
      els.countdown.dataset.kickoff = kickoff && !Number.isNaN(kickoff.getTime()) ? String(kickoff.getTime()) : "";
      const short = String(item.status_short || "").toUpperCase();
      els.countdown.dataset.live = liveCodes.has(short) ? "true" : "false";
      els.countdown.dataset.paused = pausedCodes.has(short) ? "true" : "false";
      els.countdown.dataset.status = short;
      els.countdown.dataset.minute = item.elapsed_minute ?? "";
      els.countdown.dataset.added = item.added_time ?? "";
      els.countdown.dataset.updated = item.updated_at_utc || "";
      updateMatchCountdown(els.countdown);
      els.score.textContent = item.score && item.score.home != null && item.score.away != null
        ? item.score.home + " – " + item.score.away : "VS";
      const red = item.red_cards || {};
      updateTeam(els.home, item.home, red.home);
      updateTeam(els.away, item.away, red.away);
      desired.push(card);
      existing.delete(key);
    });

    for (const stale of existing.values()) stale.remove();
    desired.forEach((card, index) => {
      const current = root.children[index];
      if (current !== card) root.insertBefore(card, current || null);
    });

    if (!window.__alohaMatchCountdownTimer) {
      window.__alohaMatchCountdownTimer = window.setInterval(() => {
        document.querySelectorAll(".match-countdown[data-kickoff]").forEach(updateMatchCountdown);
      }, 1000);
    }
    if (!window.__alohaQuoteAgeTimer) {
      window.__alohaQuoteAgeTimer = window.setInterval(() => {
        document.querySelectorAll(".match-price-updated[data-quote-timestamp]").forEach((node) => {
          if (node.dataset.quoteTimestamp) {
            node.textContent = formatQuoteAge(node.dataset.quoteTimestamp, node.dataset.quoteSource);
          }
        });
      }, 1000);
    }
  }

  function renderHistory(operations) {
    const list = safeArray(operations);
    $("historyContent").hidden = !state.historyExpanded;
    $("historyToggle").setAttribute("aria-expanded", String(state.historyExpanded));
    $("historyToggle").classList.toggle("is-expanded", state.historyExpanded);
    $("historyEmpty").hidden = list.length > 0;
    $("historyList").hidden = list.length === 0;
    text("historyCount", list.length + (list.length === 1 ? " OPERAȚIUNE" : " OPERAȚIUNI"));
    const root = $("historyList");
    root.replaceChildren();
    for (const item of list.slice(0, 20)) {
      const row = document.createElement("div"); row.className = "history-row";
      const main = document.createElement("div"); main.className = "history-main";
      const title = document.createElement("strong"); title.textContent = item.match_name || item.description || "Operațiune";
      const kinds = { BUY: "Cumpărare", SELL: "Vânzare", REDEEM: "Încasare", LOST: "Pierdut" };
      // The time is shown in the timezone of the device that opens the dashboard.
      const at = new Date(item.timestamp_utc || "");
      const when = Number.isNaN(at.getTime()) ? item.timestamp_utc : at.toLocaleString("ro-RO", { timeZone: "Europe/Stockholm", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
      const meta = document.createElement("span"); meta.textContent = [kinds[item.type] || item.type, when].filter(Boolean).join(" · ");
      const result = document.createElement("div"); result.className = "history-result";
      const profit = item.net_profit == null ? NaN : Number(item.net_profit);
      if (Number.isFinite(profit)) {
        result.textContent = (profit > 0 ? "+" : profit < 0 ? "−" : "") + Math.abs(profit).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $";
        if (profit < 0) result.classList.add("is-loss");
      } else {
        result.textContent = item.amount == null ? "—" : money(item.amount);
      }
      main.append(title, meta); row.append(main, result); root.append(row);
    }
  }

  async function connectPolymarketAccount() {
    const button = $("polymarketConnectButton");
    if (!window.ethereum || typeof window.ethereum.request !== "function") {
      toast("MetaMask nu este disponibil în acest browser.");
      return;
    }
    if (state.authInProgress) return;
    state.authInProgress = true;
    if (button) { button.disabled = true; button.textContent = "SE CONECTEAZĂ..."; }
    try {
      const accounts = await window.ethereum.request({ method: "eth_requestAccounts" });
      if (!Array.isArray(accounts) || !accounts[0]) throw new Error("MetaMask nu a furnizat un cont.");
      const signer = String(accounts[0]);
      const challengeResponse = await fetchWithTimeout(API_BASE + "/api/v1/polymarket/account/auth-challenge", {
        method: "POST", headers: apiHeaders({ Accept: "application/json" }), cache: "no-store"
      });
      const challenge = await challengeResponse.json().catch(() => ({}));
      if (!challengeResponse.ok) throw new Error(challenge.detail || "Serverul nu a putut crea provocarea de autentificare.");
      const typedData = challenge.typed_data;
      const expectedSigner = typedData && typedData.message && typedData.message.address;
      if (!expectedSigner || signer.toLowerCase() !== String(expectedSigner).toLowerCase()) {
        throw new Error("Contul MetaMask selectat nu corespunde adresei signer configurate pentru Laganenze.");
      }
      const signature = await window.ethereum.request({
        method: "eth_signTypedData_v4",
        params: [signer, JSON.stringify(typedData)]
      });
      const authorizationResponse = await fetchWithTimeout(API_BASE + "/api/v1/polymarket/account/authorize", {
        method: "POST",
        headers: apiHeaders({ Accept: "application/json", "Content-Type": "application/json" }),
        cache: "no-store",
        body: JSON.stringify({ challenge_id: challenge.challenge_id, signature })
      });
      const result = await authorizationResponse.json().catch(() => ({}));
      if (!authorizationResponse.ok) throw new Error(result.detail || "Polymarket a refuzat autentificarea CLOB.");
      toast("Autentificarea privată a fost confirmată. Se sincronizează contul.");
      await refresh();
    } catch (error) {
      toast(error && error.message ? error.message : "Autentificarea privată nu a reușit.");
    } finally {
      state.authInProgress = false;
      if (button) {
        button.disabled = false;
        button.textContent = state.snapshot && state.snapshot.polymarket_account &&
          state.snapshot.polymarket_account.connection &&
          state.snapshot.polymarket_account.connection.authenticated === true
          ? "REAUTENTIFICĂ METAMASK" : "CONECTEAZĂ CU METAMASK";
      }
    }
  }

  function renderPolymarketAccount(account) {
    if (!account || typeof account !== "object") return;
    const profile = account.profile || {};
    const connection = account.connection || {};
    const data = account.account_data || {};
    const balance = data.balance || {};
    const positions = data.positions || {};
    const trades = data.trades || {};
    const pnlHistory = data.pnl_history || {};

    const connectionStatus = String(connection.status || "not_connected");
    const labels = {
      not_connected: "NECONECTAT",
      connected: "CONECTAT",
      authenticated: "AUTENTIFICAT",
      partial: "DATE PARȚIALE",
      error: "EROARE"
    };
    const stateNode = $("polymarketAccountState");
    if (stateNode) {
      text("polymarketAccountState", labels[connectionStatus] || connectionStatus.replaceAll("_", " ").toUpperCase());
      stateNode.className = "account-state " + (connectionStatus === "connected" ? "online" : "");
    }

    text("polymarketAccountUsername", profile.username || "Laganenze");
    const authenticated = connection.authenticated === true;
    const connectRow = $("polymarketConnectRow");
    const connectButton = $("polymarketConnectButton");
    if (connectRow) connectRow.hidden = authenticated;
    if (connectButton) {
      connectButton.disabled = state.authInProgress;
      connectButton.textContent = state.authInProgress ? "SE AUTENTIFICĂ…" : "Conectează cu MetaMask";
    }

    const asset = balance.asset || "USDC";
    text("polymarketBalanceTotal", balance.status === "synced" ? money(balance.total, asset) : "—");
    text("polymarketBalanceAvailable", balance.status === "synced" ? money(balance.available, asset) : "—");

    const positionRoot = $("polymarketOpenPosition");
    const positionStatus = $("polymarketPositionStatus");
    if (positionRoot) {
      positionRoot.replaceChildren();
      const items = Array.isArray(positions.items) ? positions.items : [];
      const positionSize = item => Number(item && (item.current_size ?? item.size ?? 0));
      const positionState = item => String(item && item.status || "").trim().toUpperCase();
      const isTerminalPosition = item => {
        const status = positionState(item);
        return item && (item.redeemable === true || item.archived === true ||
          ["REDEEMABLE", "RESOLVED", "SETTLED", "CLOSED", "REDEEMED", "CANCELLED"].includes(status));
      };
      const active = items.find(item => positionSize(item) > 0 && !isTerminalPosition(item)) || null;
      // A won position still waiting for redemption stays visible; old lost ones do not.
      const awaitingRedeem = items.find(item => positionSize(item) > 0 && item.redeemable === true &&
        Number(item.current_value ?? item.currentValue ?? 0) > 0) || null;
      const displayed = active || awaitingRedeem;
      // Money in open bets, next to the wallet balance; empty while it is not known.
      const inPlay = items.filter(item => positionSize(item) > 0 && (!isTerminalPosition(item) || item === awaitingRedeem))
        .reduce((sum, item) => sum + Number(item.current_value ?? item.currentValue ?? item.value ?? NaN), 0);
      $("polymarketBalanceTotal").dataset.inPlay = positions.status === "synced" && Number.isFinite(inPlay) ? inPlay.toFixed(2) : "";
      if (!displayed) {
        if (positionStatus) {
          positionStatus.textContent = positions.status === "synced" ? "" : "NESINCRONIZAT";
          positionStatus.className = "account-position-status";
        }
        if (positions.status !== "synced") {
          const empty = document.createElement("span");
          empty.className = "account-empty";
          empty.textContent = "Pozițiile nu sunt sincronizate.";
          positionRoot.append(empty);
        }
      } else {
        const rawStatus = positionState(displayed);
        const redeemable = isTerminalPosition(displayed);
        const statusLabel = active ? "OPEN" :
          (displayed.redeemable === true || rawStatus === "REDEEMABLE" ? "RĂSCUMPĂRABILĂ" :
          (["RESOLVED", "SETTLED", "CLOSED", "REDEEMED"].includes(rawStatus) ? "REZOLVATĂ" :
          (displayed.archived === true ? "ARHIVATĂ" : (rawStatus || "INACTIVĂ").replaceAll("_", " ").toUpperCase())));
        if (positionStatus) {
          positionStatus.textContent = statusLabel;
          positionStatus.className = "account-position-status" + (active ? " online" : "");
        }
        const title = displayed.eventTitle || displayed.event_title || displayed.title || displayed.market_title || displayed.slug || "Eveniment Polymarket";
        const outcome = displayed.outcome || displayed.side || "";
        const invested = Number(displayed.total_cost_usdc ?? displayed.initialValue ?? displayed.initial_value ?? displayed.entry_cost_usdc ?? displayed.cost ?? NaN);
        const current = Number(displayed.current_value ?? displayed.currentValue ?? displayed.value ?? NaN);
        const pnl = Number(displayed.total_pnl ?? displayed.totalPnl ?? NaN);
        const delta = Number.isFinite(pnl) ? pnl :
          (Number.isFinite(invested) && Number.isFinite(current) ? current - invested : NaN);
        const shares = positionSize(displayed);
        const titleNode = document.createElement("strong");
        titleNode.className = "account-position-title";
        titleNode.textContent = title;
        positionRoot.append(titleNode);
        if (outcome) {
          const meta = document.createElement("span");
          meta.className = "account-position-meta";
          meta.textContent = outcome;
          positionRoot.append(meta);
        }
        const metrics = document.createElement("div");
        metrics.className = "account-position-metrics";
        const addMetric = (label, value) => {
          const cell = document.createElement("div");
          const name = document.createElement("span");
          const amount = document.createElement("strong");
          name.textContent = label;
          amount.textContent = value;
          cell.append(name, amount);
          metrics.append(cell);
        };
        addMetric("SUMĂ INVESTITĂ", Number.isFinite(invested) ? money(invested, "USDC") : "—");
        addMetric("VALOARE ACTUALĂ", Number.isFinite(current) ? money(current, "USDC") : "—");
        addMetric("ACȚIUNI", Number.isFinite(shares) ? shares.toLocaleString("ro-RO", { maximumFractionDigits: 4 }) : "—");
        // Price per share behind VALOARE ACTUALĂ, from the same positions snapshot.
        const priceCents = shares > 0 && Number.isFinite(current) ? current / shares * 100 : NaN;
        addMetric("PREȚ PIAȚĂ", Number.isFinite(priceCents) ? priceCents.toLocaleString("ro-RO", { maximumFractionDigits: 1 }) + "¢" : "—");
        metrics.lastElementChild.classList.add("account-position-price");
        positionRoot.append(metrics);
        const deltaNode = document.createElement("div");
        deltaNode.className = "account-position-delta";
        if (Number.isFinite(delta)) {
          const sign = delta > 0 ? "+" : delta < 0 ? "−" : "";
          deltaNode.classList.add(delta > 0 ? "positive" : delta < 0 ? "negative" : "neutral");
          deltaNode.textContent = sign + money(Math.abs(delta), "USDC") + " PnL total";
        } else {
          deltaNode.textContent = "PnL-ul poziției nu este disponibil.";
          deltaNode.classList.add("neutral");
        }
        positionRoot.append(deltaNode);
      }
    }

    const renderRows = (id, rows, mapper, emptyText) => {
      const root = $(id);
      if (!root) return;
      root.replaceChildren();
      if (!Array.isArray(rows) || rows.length === 0) {
        const empty = document.createElement("span");
        empty.className = "account-empty";
        empty.textContent = emptyText;
        root.append(empty);
        return;
      }
      for (const item of rows) {
        const row = document.createElement("div");
        row.className = "account-history-row";
        const main = document.createElement("div");
        main.className = "account-history-main";
        const heading = document.createElement("strong");
        const meta = document.createElement("span");
        const value = document.createElement("span");
        value.className = "account-history-value";
        const mapped = mapper(item);
        heading.textContent = mapped.title || "—";
        meta.textContent = mapped.meta || "";
        value.textContent = mapped.value || "";
        if (mapped.kind) value.classList.add(mapped.kind);
        main.append(heading, meta);
        row.append(main, value);
        root.append(row);
      }
    };

    const totalPnlNode = $("polymarketTotalPnl");
    if (totalPnlNode) {
      const raw = (data.total_pnl || {}).value;
      const known = typeof raw === "number" && Number.isFinite(raw);
      const cents = known ? Math.round(raw * 100) : 0;
      const sign = cents > 0 ? "+" : cents < 0 ? "−" : "";
      totalPnlNode.textContent = known
        ? sign + (Math.abs(cents) / 100).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $"
        : "—";
      totalPnlNode.className = "account-total-pnl-value " + (cents > 0 ? "positive" : cents < 0 ? "negative" : "zero");
    }

    renderRows("polymarketPnlHistory", Array.isArray(pnlHistory.points) ? pnlHistory.points.slice(-14) : [], point => {
      const rawTime = Number(point.timestamp);
      const date = Number.isFinite(rawTime) ? new Date(rawTime * 1000).toLocaleDateString("ro-RO", { timeZone: "Europe/Stockholm" }) : "—";
      const pnl = point.economic_pnl ?? point.realized_pnl ?? point.trade_pnl;
      const label = point.economic_pnl != null ? "PNL economic" : "PNL realizat";
      const number = Number(pnl);
      return { title: date, meta: label, value: pnl == null ? "—" : money(pnl, "USD"), kind: number > 0 ? "positive" : number < 0 ? "negative" : "neutral" };
    }, pnlHistory.status === "synced" ? "Nu există puncte PNL." : "Istoricul PNL nu este sincronizat.");

    renderRows("polymarketRecentTrades", trades.items, trade => {
      const title = trade.eventTitle || trade.event_title || trade.title || trade.market_title || trade.slug || "Tranzacție Polymarket";
      const side = String(trade.side || "").toUpperCase();
      const outcome = trade.outcome || "";
      const rawTime = Number(trade.timestamp || trade.match_time);
      const date = Number.isFinite(rawTime) ? new Date(rawTime * 1000).toLocaleString("ro-RO", { timeZone: "Europe/Stockholm" }) : "";
      const shares = Number(trade.size);
      const price = Number(trade.price);
      const metaParts = [side, outcome, date, Number.isFinite(shares) ? shares.toLocaleString("ro-RO") + " shares" : ""].filter(Boolean);
      const amount = Number.isFinite(shares) && Number.isFinite(price) ? shares * price : Number(trade.usdcSize ?? trade.amount ?? NaN);
      const currency = trade.asset ? "USDC" : "USDC";
      return { title, meta: metaParts.join(" · "), value: Number.isFinite(amount) ? money(amount, currency) : (Number.isFinite(price) ? (price * 100).toFixed(1) + "¢" : "—") };
    }, trades.status === "synced" ? "Nu există tranzacții în istoricul returnat." : "Istoricul tranzacțiilor nu este sincronizat.");
  }

  function renderPendingOrders(orders) {
    const root = $("polymarketOpenPosition");
    if (!root) return;
    for (const order of safeArray(orders)) {
      const buy = String(order.side || "").toUpperCase() === "BUY";
      const price = Number(order.price), shares = Number(order.size);
      const kind = buy ? "Ordin de cumpărare" : "Ordin de vânzare";
      const title = document.createElement("strong");
      title.className = "account-position-title";
      title.textContent = order.match_name || kind;
      const meta = document.createElement("span");
      meta.className = "account-position-meta";
      meta.textContent = [
        kind + (order.status === "submission_unknown" ? " incert" : " în așteptare"),
        Number.isFinite(price) && price > 0 ? (price * 100).toLocaleString("ro-RO", { maximumFractionDigits: 2 }) + "¢" : "",
        Number.isFinite(shares) && shares > 0 ? shares.toLocaleString("ro-RO", { maximumFractionDigits: 2 }) + " acțiuni" : ""
      ].filter(Boolean).join(" · ");
      root.append(title, meta);
    }
  }

  function centsText(valueX100) {
    return Math.floor(valueX100 / 100) + "." + String(valueX100 % 100).padStart(2, "0");
  }

  function parseCentsInput(rawValue, minimumX100, maximumX100) {
    const raw = String(rawValue ?? "").trim().replace(",", ".");
    if (!/^\d{1,2}(?:\.\d{1,2})?$/.test(raw)) return null;
    const value = Number(raw);
    if (!Number.isFinite(value)) return null;
    const scaled = Math.round(value * 100);
    return Math.abs(value * 100 - scaled) < 1e-7 && scaled >= minimumX100 && scaled <= maximumX100 ? scaled : null;
  }

  function renderTradingSettingsSummary() { const buy=state.buyPriceDirty?parseCentsInput($("maxBuyPriceInput").value,6000,9500):Math.round(state.maxBuyPriceCents*100); const sell=state.sellPriceDirty?parseCentsInput($("minSellPriceInput").value,8000,9999):state.minSellPriceCentsX100; const stake=state.stakeDirty&&!state.stakeDraftValid?"—":state.stakeMode==="unlimited"?"N/A":Number(state.stakeAmountUsdc).toLocaleString("ro-RO")+" USDC"; const minuteOf=field=>minuteDraft[field]?parseMinute($(MINUTES[field].input).value,field):state[MINUTES[field].saved]; const minute=minuteOf("exclude_minute"), first=minuteOf("min_minute"); text("tradingSummaryBuy","BUY: "+(buy===null?"—":centsText(buy)+"¢")); text("tradingSummarySell","SELL: "+(sell===null?"—":centsText(sell)+"¢")); text("tradingSummaryStake","STAKE: "+stake); text("tradingSummaryMinute","MIN: "+(first===null||minute===null?"—":first+"–"+minute)); }

  function renderBuyPriceSettings(settings) {
    if (!settings || typeof settings !== "object") return;
    const centsX100 = Number(settings.max_buy_price_cents_x100 ?? Number(settings.max_buy_price_cents) * 100);
    if (!Number.isInteger(centsX100) || centsX100 < 6000 || centsX100 > 9500) return;
    state.maxBuyPriceCents = centsX100 / 100;
    if (!state.buyPriceDirty) {
      $("maxBuyPriceSlider").value = String(centsX100);
      $("maxBuyPriceInput").value = centsText(centsX100);
      text("maxBuyPriceValue", centsText(centsX100) + "¢");
      text("buyPriceStatus", "Setare salvată: " + centsText(centsX100) + "¢");
    }
    const buyDraftValid = parseCentsInput($("maxBuyPriceInput").value, 6000, 9500) !== null;
    $("saveBuyPriceButton").disabled = !(state.connected && state.buyPriceDirty && buyDraftValid && !state.buyPriceSavePending);
    renderTradingSettingsSummary();
  }

  function updateBuyPriceDraft(rawValue, source) {
    const centsX100 = source === "slider" ? Number(rawValue) : parseCentsInput(rawValue, 6000, 9500);
    const valid = Number.isInteger(centsX100) && centsX100 >= 6000 && centsX100 <= 9500;
    state.buyPriceDirty = true;
    if (valid && source !== "slider") $("maxBuyPriceSlider").value = String(centsX100);
    if (valid && source !== "input") $("maxBuyPriceInput").value = centsText(centsX100);
    text("maxBuyPriceValue", valid ? centsText(centsX100) + "¢" : "—");
    text("buyPriceStatus", valid ? "Modificare nesalvată: " + centsText(centsX100) + "¢" : "Introdu un preț între 60,00 și 95,00, cu maximum două zecimale.");
    $("saveBuyPriceButton").disabled = !(state.connected && valid && !state.buyPriceSavePending);
    renderTradingSettingsSummary();
  }

  async function saveBuyPriceSettings() {
    if (!state.connected || state.buyPriceSavePending) return;
    const centsX100 = parseCentsInput($("maxBuyPriceInput").value, 6000, 9500);
    if (centsX100 === null) {
      updateBuyPriceDraft($("maxBuyPriceInput").value, "input");
      toast("Introdu un preț între 60,00¢ și 95,00¢.");
      return;
    }
    state.buyPriceSavePending = true;
    $("saveBuyPriceButton").disabled = true;
    try {
      const response = await fetchWithTimeout(API_BASE + "/api/v1/bot/settings", {
        method: "PUT", headers: apiHeaders({ "Content-Type": "application/json", Accept: "application/json" }),
        cache: "no-store", body: JSON.stringify({ max_buy_price_cents_exact: centsText(centsX100) })
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || "Setarea nu a putut fi salvată.");
      state.maxBuyPriceCents = centsX100 / 100;
      state.buyPriceDirty = false;
      text("buyPriceStatus", "Setare salvată: " + centsText(centsX100) + "¢");
      toast("Prețul maxim BUY a fost salvat.");
      await refresh();
    } catch (error) {
      toast(error.message || "Setarea nu a putut fi salvată.");
    } finally {
      state.buyPriceSavePending = false;
      renderBuyPriceSettings({ max_buy_price_cents_x100: Math.round(state.maxBuyPriceCents * 100) });
    }
  }

  function renderSellPriceSettings(settings) {
    if (!settings || typeof settings !== "object") return;
    const centsX100 = Number(settings.min_sell_price_cents_x100 ?? 9900);
    if (!Number.isInteger(centsX100) || centsX100 < 8000 || centsX100 > 9999) return;
    state.minSellPriceCentsX100 = centsX100;
    if (!state.sellPriceDirty) {
      $("minSellPriceSlider").value = String(centsX100);
      $("minSellPriceInput").value = centsText(centsX100);
      text("minSellPriceValue", centsText(centsX100) + "¢");
      text("sellPriceStatus", "Setare salvată: " + centsText(centsX100) + "¢");
    }
    const sellDraftValid = parseCentsInput($("minSellPriceInput").value, 8000, 9999) !== null;
    $("saveSellPriceButton").disabled = !(state.connected && state.sellPriceDirty && sellDraftValid && !state.sellPriceSavePending);
    renderTradingSettingsSummary();
  }

  function updateSellPriceDraft(rawValue, source) {
    const centsX100 = source === "slider" ? Number(rawValue) : parseCentsInput(rawValue, 8000, 9999);
    const valid = Number.isInteger(centsX100) && centsX100 >= 8000 && centsX100 <= 9999;
    state.sellPriceDirty = true;
    if (valid && source !== "slider") $("minSellPriceSlider").value = String(centsX100);
    if (valid && source !== "input") $("minSellPriceInput").value = centsText(centsX100);
    text("minSellPriceValue", valid ? centsText(centsX100) + "¢" : "—");
    text("sellPriceStatus", valid ? "Modificare nesalvată: " + centsText(centsX100) + "¢" : "Introdu un preț între 80,00 și 99,99, cu maximum două zecimale.");
    $("saveSellPriceButton").disabled = !(state.connected && valid && !state.sellPriceSavePending);
    renderTradingSettingsSummary();
  }

  async function saveSellPriceSettings() {
    if (!state.connected || state.sellPriceSavePending) return;
    const centsX100 = parseCentsInput($("minSellPriceInput").value, 8000, 9999);
    if (centsX100 === null) {
      updateSellPriceDraft($("minSellPriceInput").value, "input");
      toast("Introdu un preț între 80,00¢ și 99,99¢.");
      return;
    }
    state.sellPriceSavePending = true;
    $("saveSellPriceButton").disabled = true;
    try {
      const response = await fetchWithTimeout(API_BASE + "/api/v1/bot/settings", {
        method: "PUT", headers: apiHeaders({ "Content-Type": "application/json", Accept: "application/json" }),
        cache: "no-store", body: JSON.stringify({ min_sell_price_cents_exact: centsText(centsX100) })
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || "Setarea nu a putut fi salvată.");
      state.minSellPriceCentsX100 = centsX100;
      state.sellPriceDirty = false;
      text("sellPriceStatus", "Setare salvată: " + centsText(centsX100) + "¢");
      toast("Prețul minim SELL a fost salvat.");
      await refresh();
    } catch (error) {
      toast(error.message || "Setarea nu a putut fi salvată.");
    } finally {
      state.sellPriceSavePending = false;
      renderSellPriceSettings({ min_sell_price_cents_x100: state.minSellPriceCentsX100 });
    }
  }


  function renderStakeSettings(settings) {
    if (!settings || typeof settings !== "object") return;
    const mode = settings.stake_mode === "unlimited" ? "unlimited" : "fixed";
    const amount = Number(settings.stake_amount_usdc);
    if (!Number.isInteger(amount) || amount < 1 || amount > 5000) return;
    if (state.stakeDirty) {
      $("saveStakeButton").disabled = !(state.connected && state.stakeDraftValid && !state.stakeSavePending);
      return;
    }
    state.stakeMode = mode;
    state.stakeAmountUsdc = amount;
    $("stakeSlider").value = mode === "unlimited" ? "5001" : String(amount);
    $("stakeInput").value = mode === "unlimited" ? "" : String(amount);
    $("stakeInput").disabled = mode === "unlimited";
    $("stakeUnit").textContent = mode === "unlimited" ? "Nelimitat" : "USDC";
    $("stakeUnit").classList.toggle("is-unlimited", mode === "unlimited");
    text("stakeCurrentValue", mode === "unlimited" ? "Nelimitat" : amount.toLocaleString("ro-RO") + " USDC");
    text("stakeStatus", "Setare salvată: " + (mode === "unlimited" ? "Nelimitat" : amount + " USDC"));
    $("saveStakeButton").disabled = true;
    renderTradingSettingsSummary();
  }

  function updateStakeDraft(rawValue, source) {
    const unlimited = source === "slider" && Number(rawValue) === 5001;
    const amount = Number(rawValue);
    const valid = unlimited || (Number.isInteger(amount) && amount >= 1 && amount <= 5000);
    state.stakeDirty = true;
    state.stakeDraftValid = valid;
    if (unlimited) {
      state.stakeMode = "unlimited";
      $("stakeSlider").value = "5001";
      $("stakeInput").value = "";
      $("stakeInput").disabled = true;
      $("stakeUnit").textContent = "Nelimitat";
      $("stakeUnit").classList.add("is-unlimited");
      text("stakeCurrentValue", "Nelimitat");
      text("stakeStatus", "Modificare nesalvată: Nelimitat");
    } else if (valid) {
      state.stakeMode = "fixed";
      state.stakeAmountUsdc = amount;
      if (source !== "slider") $("stakeSlider").value = String(amount);
      if (source !== "input") $("stakeInput").value = String(amount);
      $("stakeInput").disabled = false;
      $("stakeUnit").textContent = "USDC";
      $("stakeUnit").classList.remove("is-unlimited");
      text("stakeCurrentValue", amount.toLocaleString("ro-RO") + " USDC");
      text("stakeStatus", "Modificare nesalvată: " + amount + " USDC per eveniment");
    } else {
      text("stakeCurrentValue", "—");
      text("stakeStatus", "Introdu un număr întreg între 1 și 5.000 USDC.");
    }
    $("saveStakeButton").disabled = !(state.connected && valid && !state.stakeSavePending);
    renderTradingSettingsSummary();
  }

  async function saveStakeSettings() {
    if (!state.connected || state.stakeSavePending) return;
    if (state.stakeMode === "fixed") {
      const amount = Number($("stakeInput").value);
      if (!Number.isInteger(amount) || amount < 1 || amount > 5000) {
        updateStakeDraft($("stakeInput").value, "input");
        toast("Introdu o sumă între 1 și 5.000 USDC.");
        return;
      }
      state.stakeAmountUsdc = amount;
    }
    state.stakeSavePending = true;
    $("saveStakeButton").disabled = true;
    try {
      const response = await fetchWithTimeout(API_BASE + "/api/v1/bot/settings", {
        method: "PUT",
        headers: apiHeaders({ "Content-Type": "application/json", Accept: "application/json" }),
        cache: "no-store",
        body: JSON.stringify({
          stake_mode: state.stakeMode,
          stake_amount_usdc: state.stakeAmountUsdc
        })
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || "Setarea sumei nu a putut fi salvată.");
      state.stakeMode = payload.stake_mode;
      state.stakeAmountUsdc = Number(payload.stake_amount_usdc);
      state.stakeDirty = false;
      state.stakeDraftValid = false;
      renderStakeSettings(payload);
      toast("Setarea sumei per cumpărare a fost salvată.");
      await refresh();
    } catch (error) {
      toast(error.message || "Setarea sumei nu a putut fi salvată.");
    } finally {
      state.stakeSavePending = false;
      renderStakeSettings({
        stake_mode: state.stakeMode,
        stake_amount_usdc: state.stakeAmountUsdc
      });
    }
  }

  // The first and the last minute at which the bot buys: two controls with the same behaviour.
  const MINUTES = {
    exclude_minute: { last: 90, saved: "excludeMinute", slider: "minuteSlider", input: "minuteInput", value: "minuteCurrentValue", save: "saveMinuteButton", done: "Minutul de excludere a fost salvat." },
    min_minute: { last: 60, saved: "minMinute", slider: "minMinuteSlider", input: "minMinuteInput", value: "minMinuteCurrentValue", save: "saveMinMinuteButton", done: "Primul minut de cumpărare a fost salvat." },
  };
  const minuteDraft = { exclude_minute: false, min_minute: false }, minuteSaving = { exclude_minute: false, min_minute: false };

  function parseMinute(rawValue, field) {
    const minute = Number(rawValue);
    if (!Number.isInteger(minute) || minute < 1 || minute > MINUTES[field].last) return null;
    // The first minute always stays under the last one.
    return (field === "min_minute" ? minute < state.excludeMinute : minute > state.minMinute) ? minute : null;
  }

  function minuteButton(field) {
    const control = MINUTES[field];
    $(control.save).disabled = !(state.connected && minuteDraft[field] && parseMinute($(control.input).value, field) !== null && !minuteSaving[field]);
  }

  function renderMinuteSettings(settings) {
    if (!settings || typeof settings !== "object") return;
    Object.entries(MINUTES).forEach(([field, control]) => {
      const minute = Number(settings[field]);
      if (!Number.isInteger(minute) || minute < 1 || minute > control.last) return;
      state[control.saved] = minute;
      if (!minuteDraft[field]) {
        $(control.slider).value = String(minute);
        $(control.input).value = String(minute);
        text(control.value, minute + " MIN");
      }
    });
    Object.keys(MINUTES).forEach(minuteButton);
    renderTradingSettingsSummary();
  }

  function updateMinuteDraft(field, rawValue, source) {
    const control = MINUTES[field], minute = parseMinute(rawValue, field);
    minuteDraft[field] = true;
    if (source !== "slider") { if (minute !== null) $(control.slider).value = String(minute); }
    else $(control.input).value = rawValue;
    text(control.value, minute === null ? "—" : minute + " MIN");
    minuteButton(field);
    renderTradingSettingsSummary();
  }

  async function saveMinuteSettings(field) {
    if (!state.connected || minuteSaving[field]) return;
    const control = MINUTES[field], minute = parseMinute($(control.input).value, field);
    if (minute === null) {
      toast("Introdu un minut întreg între 1 și " + control.last + ", primul sub ultimul.");
      return;
    }
    minuteSaving[field] = true;
    $(control.save).disabled = true;
    try {
      const response = await fetchWithTimeout(API_BASE + "/api/v1/bot/settings", {
        method: "PUT", headers: apiHeaders({ "Content-Type": "application/json", Accept: "application/json" }),
        cache: "no-store", body: JSON.stringify({ [field]: minute })
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || "Setarea nu a putut fi salvată.");
      state[control.saved] = minute;
      minuteDraft[field] = false;
      toast(control.done);
      await refresh();
    } catch (error) {
      toast(error.message || "Setarea nu a putut fi salvată.");
    } finally {
      minuteSaving[field] = false;
      renderMinuteSettings({ [field]: state[control.saved] });
    }
  }

  function renderBot(bot) {
    const current = bot || {};
    const stateName = String(current.state || "stopped");
    $("startButton").closest(".control-card").classList.toggle("is-running", stateName === "running");
    const stateLabels = { running: "ACTIV", starting: "SE PORNEȘTE", stopping: "SE OPREȘTE" };
    text("botControlStatus", stateLabels[stateName] || "INACTIV");
    const note = String(current.note || "");
    $("botNote").textContent = note;
    $("botNote").hidden = !note;

    const start = $("startButton");
    const stop = $("stopButton");
    start.disabled = !(state.connected && current.can_start === true && !state.startPending && !state.stopPending);
    const stopDuringStart = state.startPending && current.start_in_progress === true;
    stop.disabled = !(state.connected && (current.can_stop === true || stopDuringStart) && !state.stopPending);


  }

  async function requestBotAction(action) {
    if (!state.connected) return;
    if (action === "start") {
      if (state.startPending || state.stopPending) return;
      state.startPending = true;
    } else {
      if (state.stopPending) return;
      const currentBot = state.snapshot && state.snapshot.bot;
      const startWasAcknowledged = state.startPending && currentBot && (
        currentBot.start_in_progress === true || currentBot.can_stop === true
      );
      if (state.startPending && !startWasAcknowledged) return;
      state.stopPending = true;
    }
    state.controlPending = true;
    if (state.snapshot) renderBot(state.snapshot.bot);
    try {
      const response = await fetchWithTimeout(API_BASE + "/api/v1/bot/" + action, {
        method: "POST",
        headers: apiHeaders({ Accept: "application/json" }),
        cache: "no-store"
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = payload.detail;
        const code = detail && typeof detail === "object" ? detail.code : "";
        const message = detail && typeof detail === "object" ? detail.message : detail;
        if (!(action === "start" && code === "start_cancelled_by_stop")) {
          throw new Error(message || ("Comanda " + action.toUpperCase() + " a fost refuzată (HTTP " + response.status + ")."));
        }
        toast("Pornirea LIVE a fost anulată de STOP.");
      } else {
        toast(action === "start" ? "Aloha-Bot a pornit." : "Comanda STOP a fost executată.");
      }
      await refresh();
    } catch (error) {
      toast(error.message || "Comanda nu a putut fi executată.");
      await refresh();
    } finally {
      if (action === "start") state.startPending = false;
      else state.stopPending = false;
      state.controlPending = state.startPending || state.stopPending;
      if (state.snapshot) renderBot(state.snapshot.bot);
    }
  }

  function render(snapshot) {
    if (!snapshot || typeof snapshot !== "object") return;
    state.snapshot = snapshot;
    const bot = snapshot.bot || {};
    const currency = (snapshot.active_position && snapshot.active_position.currency) || "USDC";
    renderBot(bot);
    renderPosition(snapshot.active_position || null, currency);
    state.nextChoice = snapshot.next_choice || null;
    renderNextMatch(snapshot.next_match || null, snapshot.selected_matches);
    renderHistory(snapshot.operations);
    renderWithdrawal(snapshot.withdrawal);
    renderNotifications(snapshot.notifications);
    renderConnections(snapshot.connectivity || {});
    renderPolymarketAccount(snapshot.polymarket_account);
    renderPendingOrders(snapshot.pending_orders);
    renderBuyPriceSettings(snapshot.bot_settings);
    renderSellPriceSettings(snapshot.bot_settings);
    renderStakeSettings(snapshot.bot_settings);
    renderMinuteSettings(snapshot.bot_settings);
    text("updatedAt", "Ultima actualizare: " + (snapshot.updated_at_local || snapshot.updated_at_utc || "—"));
    // The balance ring of the new interface (sold-inel.js) listens to this; nothing else does.
    document.dispatchEvent(new CustomEvent("aloha:dashboard", { detail: snapshot }));
  }

  async function refresh() {
    if (state.refreshPromise) return state.refreshPromise;
    const pending = (async () => {
      try {
        const response = await fetchWithTimeout(API_BASE + "/api/v1/dashboard", {
          headers: apiHeaders({ Accept: "application/json" }), cache: "no-store"
        });
        if (response.status === 401) {
          showLogin("Sesiunea a expirat. Introdu parola pentru a continua.");
          return;
        }
        if (!response.ok) throw new Error("HTTP " + response.status);
        const data = await response.json();
        setConnection(true, "API CONECTAT");
        try {
          render(data);
        } catch (renderError) {
          console.error("Dashboard render failed; API response was received successfully.", renderError);
          setConnection(true, "API CONECTAT");
        }
      } catch (error) {
        const timedOut = error && error.name === "AbortError";
        setConnection(false, timedOut ? "API TIMEOUT" : (error && error.message && error.message.includes("Token API") ? "TOKEN INVALID" : "API INDISPONIBIL"));
      }
    })();
    state.refreshPromise = pending;
    try {
      await pending;
    } finally {
      if (state.refreshPromise === pending) state.refreshPromise = null;
    }
  }

  function connectSocket() {
    if (!state.authenticated || !("WebSocket" in window)) return;
    let retryDelay = 1000;
    let retryTimer = null;
    const open = () => {
      const protocol = location.protocol === "https:" ? "wss:" : "ws:";
      let socket;
      try {
        socket = new WebSocket(protocol + "//" + location.host + "/ws/dashboard");
        state.socket = socket;
        socket.addEventListener("open", () => {
          retryDelay = 1000;
          refresh();
        });
        socket.addEventListener("message", (event) => {
          try {
            const payload = JSON.parse(event.data);
            if (payload && payload.type === "heartbeat") {
              setConnection(true, "API CONECTAT");
              return;
            }
            const snapshot = payload && payload.type === "dashboard" ? payload.data : (payload && payload.data);
            if (snapshot && typeof snapshot === "object") {
              setConnection(true, "API CONECTAT");
              try {
                render(snapshot);
              } catch (renderError) {
                console.error("Dashboard WebSocket render failed; connection remains active.", renderError);
                setConnection(true, "API CONECTAT");
              }
            }
          } catch (_) { /* Ignore malformed push; REST refresh remains available. */ }
        });
        socket.addEventListener("close", () => {
          if (state.socket === socket) state.socket = null;
          if (!state.authenticated) return;
          retryTimer = window.setTimeout(open, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 30000);
        });
        socket.addEventListener("error", () => { try { socket.close(); } catch (_) {} });
      } catch (_) {
        retryTimer = window.setTimeout(open, retryDelay);
        retryDelay = Math.min(retryDelay * 2, 30000);
      }
    };
    open();
  }

  $("maxBuyPriceSlider").addEventListener("input", event => updateBuyPriceDraft(event.target.value, "slider"));
  $("maxBuyPriceInput").addEventListener("input", event => updateBuyPriceDraft(event.target.value, "input"));
  $("saveBuyPriceButton").addEventListener("click", saveBuyPriceSettings);
  $("minSellPriceSlider").addEventListener("input", event => updateSellPriceDraft(event.target.value, "slider"));
  $("minSellPriceInput").addEventListener("input", event => updateSellPriceDraft(event.target.value, "input"));
  $("saveSellPriceButton").addEventListener("click", saveSellPriceSettings);
  $("stakeSlider").addEventListener("input", event => updateStakeDraft(event.target.value, "slider"));
  $("stakeInput").addEventListener("input", event => updateStakeDraft(event.target.value, "input"));
  $("saveStakeButton").addEventListener("click", saveStakeSettings);
  Object.entries(MINUTES).forEach(([field, control]) => {
    $(control.slider).addEventListener("input", event => updateMinuteDraft(field, event.target.value, "slider"));
    $(control.input).addEventListener("input", event => updateMinuteDraft(field, event.target.value, "input"));
    $(control.save).addEventListener("click", () => saveMinuteSettings(field));
  });
  $("polymarketConnectButton").addEventListener("click", connectPolymarketAccount);
  $("startButton").addEventListener("click", () => requestBotAction("start"));
  $("stopButton").addEventListener("click", () => requestBotAction("stop"));
  $("tradingSettingsToggle").addEventListener("click", () => {
    state.tradingSettingsExpanded = !state.tradingSettingsExpanded;
    $("tradingSettingsContent").hidden = !state.tradingSettingsExpanded;
    $("tradingSettingsToggle").setAttribute("aria-expanded", String(state.tradingSettingsExpanded));
    $("tradingSettingsToggle").classList.toggle("is-expanded", state.tradingSettingsExpanded);
  });
  $("nextMatchToggle").addEventListener("click", () => {
    state.nextMatchesExpanded = !state.nextMatchesExpanded;
    if (state.snapshot) renderNextMatch(state.snapshot.next_match || null, state.snapshot.selected_matches);
  });
  $("historyToggle").addEventListener("click", () => {
    state.historyExpanded = !state.historyExpanded;
    if (state.snapshot) renderHistory(state.snapshot.operations);
  });
  $("connectivityToggle").addEventListener("click", () => {
    state.connectivityExpanded = !state.connectivityExpanded;
    if (state.snapshot) renderConnections(state.snapshot.connectivity || {});
  });
  // WITHDRAWAL: local UI interactions only; no API or trading actions.
  const withdrawalToggle = $("withdrawalToggle");
  const withdrawalContent = $("withdrawalContent");
  const withdrawalReserve = $("withdrawalReserve");
  const withdrawalFrequency = $("withdrawalFrequency");
  const withdrawalNotice = $("withdrawalNotice");
  const formatWithdrawalAmount = value => {
    const amount = Number(value);
    if (!Number.isFinite(amount) || amount < 0) return "— USDC";
    return new Intl.NumberFormat("ro-RO", { maximumFractionDigits: 2 }).format(amount) + " USDC";
  };
  const withdrawalIntervals = [1, 2, 3, 4, 5, 6, 12, 24];
  const updateWithdrawalSummary = () => {
    const hours = withdrawalIntervals[Number(withdrawalFrequency.value)];
    const intervalLabel = "La fiecare " + hours + (hours === 1 ? " oră" : " ore");
    $("withdrawalReserveSummary").textContent = formatWithdrawalAmount(withdrawalReserve.value);
    $("withdrawalFrequencySummary").textContent = intervalLabel;
    text("withdrawalFrequencyValue", intervalLabel); // only the new interface shows it by the slider
    withdrawalFrequency.setAttribute("aria-valuetext", hours + (hours === 1 ? " oră" : " ore"));
  };
  withdrawalToggle.addEventListener("click", () => {
    const expanded = withdrawalToggle.getAttribute("aria-expanded") !== "true";
    withdrawalContent.hidden = !expanded;
    withdrawalToggle.setAttribute("aria-expanded", String(expanded));
    withdrawalToggle.classList.toggle("is-expanded", expanded);
  });
  withdrawalReserve.addEventListener("input", updateWithdrawalSummary);
  withdrawalFrequency.addEventListener("input", updateWithdrawalSummary);
  document.querySelectorAll(".withdrawal-wallet").forEach(button => {
    button.addEventListener("click", () => {
      document.querySelectorAll(".withdrawal-wallet").forEach(item => {
        item.setAttribute("aria-pressed", String(item === button));
      });
      $("withdrawalWalletSummary").textContent = button.dataset.wallet;
      updateWithdrawalControls();
    });
  });
  let withdrawalDirty = false;
  let withdrawalPending = false;
  const selectedWithdrawalWallet = () => {
    const button = document.querySelector('.withdrawal-wallet[aria-pressed="true"]');
    return button ? button.dataset.wallet : null;
  };
  const markWithdrawalDirty = () => { withdrawalDirty = true; };
  withdrawalReserve.addEventListener("input", markWithdrawalDirty);
  withdrawalFrequency.addEventListener("input", markWithdrawalDirty);
  document.querySelectorAll(".withdrawal-wallet").forEach(button => button.addEventListener("click", markWithdrawalDirty));
  withdrawalReserve.addEventListener("input", () => updateWithdrawalControls());
  withdrawalFrequency.addEventListener("input", () => updateWithdrawalControls());
  // The bar of the closed card counts down to the next automatic check.
  let withdrawalState = null;
  function withdrawalCountdown(data, now) {
    if (!data) return null;
    if (data.pending_amount_usdc) return { label: "ÎN CURS", value: formatWithdrawalAmount(data.pending_amount_usdc) };
    const next = data.enabled ? Date.parse(data.next_run_at_utc || "") : NaN;
    if (!Number.isFinite(next)) return null;
    const seconds = Math.ceil((next - now) / 1000);
    if (seconds <= 0) return { label: "RETRAGERE", value: "SE VERIFICĂ" };
    const pad = value => String(value).padStart(2, "0");
    return { label: "RETRAGERE ÎN", soon: seconds <= 60,
      value: pad(Math.floor(seconds / 3600)) + ":" + pad(Math.floor(seconds / 60) % 60) + ":" + pad(seconds % 60) };
  }
  function paintWithdrawalCountdown() {
    const node = $("withdrawalCountdown");
    const shown = withdrawalCountdown(withdrawalState, Date.now());
    node.hidden = !shown;
    if (!shown) return;
    node.querySelector("small").textContent = shown.label;
    node.querySelector("strong").textContent = shown.value;
    node.classList.toggle("is-soon", shown.soon === true);
  }
  window.setInterval(paintWithdrawalCountdown, 1000);
  // A wallet without an address on the server is marked and cannot be activated. While the
  // automation runs, SAVE opens only for a real change, so a stray tap cannot restart the hour.
  function updateWithdrawalControls() {
    const data = withdrawalState;
    const wallets = (data && data.wallets) || {};
    document.querySelectorAll(".withdrawal-wallet").forEach(button => {
      button.classList.toggle("is-unlinked", wallets[button.dataset.wallet] === null);
    });
    const wallet = selectedWithdrawalWallet();
    text("withdrawalAddress", (wallet && wallets[wallet]) || "Neconfigurată");
    const changed = Boolean(data) && (wallet !== data.wallet || withdrawalReserve.value === "" ||
      Number(withdrawalReserve.value) !== Number(data.reserve_usdc) ||
      withdrawalIntervals[Number(withdrawalFrequency.value)] !== Number(data.interval_hours));
    // The lit button is the state right now; the other one changes it. A change made while the
    // automation runs is not in force until it is saved, so the first button says so.
    const enabled = Boolean(data && data.enabled);
    $("withdrawalActivate").setAttribute("aria-pressed", String(enabled && !changed));
    $("withdrawalStop").setAttribute("aria-pressed", String(Boolean(data) && !enabled));
    text("withdrawalActivate", enabled && changed ? "Salvează" : "Activ");
    $("withdrawalStop").disabled = !data || !data.enabled || withdrawalPending;
    $("withdrawalActivate").disabled = !data || withdrawalPending || wallets[wallet] === null || (data.enabled && !changed);
  }
  function renderWithdrawal(data) {
    if (!data) return;
    withdrawalState = data;
    paintWithdrawalCountdown();
    if (!withdrawalDirty && !withdrawalPending) {
      withdrawalReserve.value = data.reserve_usdc;
      withdrawalFrequency.value = String(withdrawalIntervals.indexOf(Number(data.interval_hours)));
      document.querySelectorAll(".withdrawal-wallet").forEach(button => {
        button.setAttribute("aria-pressed", String(button.dataset.wallet === data.wallet));
      });
      text("withdrawalWalletSummary", data.wallet || "Neselectată");
      updateWithdrawalSummary();
    }
    text("withdrawalSummary", "REAL · " + (data.enabled
      ? formatWithdrawalAmount(data.reserve_usdc) + " · " + data.interval_hours + "h · " + data.wallet
      : "OPRITĂ"));
    text("withdrawalNetwork", data.network + " · " + data.token);
    withdrawalNotice.textContent = "Transfer REAL, de minimum 2 USDC. " + (data.pending_amount_usdc
      ? "În curs: " + data.pending_amount_usdc + " USDC. "
      : "") + (data.last_result
      ? "Ultima verificare: " + data.last_result
      : (data.enabled ? "Prima verificare după intervalul ales." : ""));
    updateWithdrawalControls();
  }
  async function sendWithdrawal(path, method, body, done) {
    if (withdrawalPending) return;
    withdrawalPending = true;
    updateWithdrawalControls();
    try {
      const response = await fetchWithTimeout(API_BASE + path, {
        method, headers: apiHeaders({ "Content-Type": "application/json", Accept: "application/json" }),
        cache: "no-store", body
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || "Setarea nu a putut fi salvată.");
      withdrawalDirty = false;
      toast(done);
    } catch (error) {
      toast(error.message || "Setarea nu a putut fi salvată.");
    } finally {
      withdrawalPending = false;
      await refresh();
    }
  }
  $("withdrawalActivate").addEventListener("click", () => {
    const wallet = selectedWithdrawalWallet();
    const hours = withdrawalIntervals[Number(withdrawalFrequency.value)];
    if (wallet && !window.confirm("Bani reali: tot ce depășește " + formatWithdrawalAmount(withdrawalReserve.value) +
      " pleacă automat în " + wallet + ", la fiecare " + hours + "h. Activezi?")) return;
    sendWithdrawal("/api/v1/withdrawal", "PUT", JSON.stringify({
      reserve_usdc: withdrawalReserve.value, interval_hours: hours, wallet
    }), "Salvat. Retragerea reală este activă.");
  });
  $("withdrawalStop").addEventListener("click", () => sendWithdrawal("/api/v1/withdrawal/stop", "POST", undefined, "Automatizarea a fost oprită."));
  // TELEGRAM NOTIFICATIONS: the server stores the switches and applies them before each delivery.
  const telegramMainToggle = $("telegramNotificationsToggle");
  const telegramMainContent = $("telegramNotificationsContent");
  telegramMainToggle.addEventListener("click", () => {
    const expanded = telegramMainToggle.getAttribute("aria-expanded") !== "true";
    telegramMainContent.hidden = !expanded;
    telegramMainToggle.setAttribute("aria-expanded", String(expanded));
    telegramMainToggle.classList.toggle("is-expanded", expanded);
  });
  [
    ["telegramInfrastructureToggle", "telegramInfrastructureContent"],
    ["telegramActionsToggle", "telegramActionsContent"],
    ["telegramSafetyToggle", "telegramSafetyContent"]
  ].forEach(([toggleId, contentId]) => {
    const toggle = $(toggleId);
    const content = $(contentId);
    toggle.addEventListener("click", () => {
      const expanded = toggle.getAttribute("aria-expanded") !== "true";
      content.hidden = !expanded;
      toggle.setAttribute("aria-expanded", String(expanded));
      toggle.classList.toggle("is-expanded", expanded);
    });
  });
  const telegramMaster = $("telegramMasterToggle");
  const telegramOptions = Array.from(document.querySelectorAll(".telegram-option-input"));
  const telegramCategories = Array.from(document.querySelectorAll(".telegram-category")).map(category => ({
    toggle: category.querySelector(".telegram-category-enabled"),
    options: Array.from(category.querySelectorAll(".telegram-option-input"))
  }));
  let telegramPending = false;
  let telegramSettings = null;

  function renderNotifications(data) {
    if (!data || !data.settings || telegramPending) return;
    telegramSettings = data.settings;
    telegramMaster.checked = telegramSettings.master !== false;
    telegramMaster.disabled = false;
    telegramOptions.forEach(input => {
      input.checked = telegramSettings[input.dataset.notify] !== false;
      input.disabled = false;
    });
    telegramCategories.forEach(({ toggle, options }) => {
      const on = options.filter(item => item.checked).length;
      toggle.checked = on === options.length;
      toggle.indeterminate = on > 0 && on < options.length;
      toggle.disabled = false;
    });
    telegramMainContent.classList.toggle("is-muted", !telegramMaster.checked);
    const watchdog = data.watchdog || {};
    const states = {
      active: "Supraveghetor server: ACTIV",
      stopped: "Supraveghetor server: OPRIT",
      missing: "Supraveghetor server: NEINSTALAT (opțiunile Nginx, SSL, Backend și server nu trimit încă nimic)"
    };
    let note = states[watchdog.status] || states.missing;
    if (watchdog.status === "active") {
      note += watchdog.ssl === "none" ? " · fără HTTPS pe server, alertele SSL nu au ce verifica"
        : " · certificat SSL: " + watchdog.ssl + " zile rămase";
    }
    text("telegramWatchdogNote", note);
  }

  async function sendNotificationRequest(path, method, body) {
    const response = await fetchWithTimeout(API_BASE + path, {
      method, headers: apiHeaders({ "Content-Type": "application/json", Accept: "application/json" }),
      cache: "no-store", body: JSON.stringify(body)
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Cererea nu a reușit.");
    return payload;
  }

  // The switches always end up showing what the server saved, also after an error.
  async function saveNotifications(changes, risky) {
    const previous = telegramSettings;
    if (telegramPending || !previous) return;
    let saved = previous;
    const confirmed = !risky.length || window.confirm(
      "Oprești alerte importante:\n- " + risky.join("\n- ") + "\n\nFără ele poți pierde bani fără să afli. Continui?");
    if (confirmed) {
      telegramPending = true;
      try {
        saved = (await sendNotificationRequest("/api/v1/notifications", "PUT", { settings: changes })).settings;
        toast("Setările de notificare au fost salvate.");
      } catch (error) {
        toast(error.message || "Setarea nu a putut fi salvată.");
      }
      telegramPending = false;
    }
    renderNotifications({ settings: saved, watchdog: ((state.snapshot || {}).notifications || {}).watchdog });
  }

  function criticalLabels(inputs) {
    return inputs.filter(item => "critical" in item.dataset && telegramSettings && telegramSettings[item.dataset.notify] !== false)
      .map(item => item.nextElementSibling.textContent);
  }

  telegramOptions.forEach(input => input.addEventListener("change", () => {
    saveNotifications({ [input.dataset.notify]: input.checked }, input.checked ? [] : criticalLabels([input]));
  }));
  telegramCategories.forEach(({ toggle, options }) => toggle.addEventListener("change", () => {
    saveNotifications(Object.fromEntries(options.map(item => [item.dataset.notify, toggle.checked])),
      toggle.checked ? [] : criticalLabels(options));
  }));
  telegramMaster.addEventListener("change", () => {
    saveNotifications({ master: telegramMaster.checked },
      telegramMaster.checked ? [] : ["TOATE notificările Telegram, inclusiv ordin incert și poziție blocată"]);
  });
  document.querySelectorAll("[data-notify-test]").forEach(button => button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await sendNotificationRequest("/api/v1/notifications/test", "POST", { option: button.dataset.notifyTest });
      toast("Mesajul de test pleacă spre Telegram.");
    } catch (error) {
      toast(error.message || "Testul nu a putut fi trimis.");
    }
    window.setTimeout(() => { button.disabled = false; }, 2000);
  }));

  updateWithdrawalSummary();
  $("loginForm").addEventListener("submit", event => {
    event.preventDefault();
    loginWithPassword($("loginPassword").value || "");
  });
  $("logoutButton").addEventListener("click", logoutDashboard);
  async function bootstrapDashboard() {
    try {
      const response = await fetchWithTimeout(API_BASE + "/api/v1/auth/session", { credentials: "same-origin", cache: "no-store" });
      const session = response.ok ? await response.json() : { authenticated: false };
      if (session.authenticated) {
        hideLogin();
        await refresh();
        connectSocket();
      } else showLogin();
    } catch (_) { showLogin("Nu se poate verifica sesiunea. Reîncearcă."); }
  }
  bootstrapDashboard();
  window.setInterval(() => { if ($("loginOverlay").hidden) refresh(); }, 15000);
})();
