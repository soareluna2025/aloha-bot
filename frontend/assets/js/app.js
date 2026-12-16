(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const API_BASE = "";
  const state = { connected: false, snapshot: null, socket: null, toastTimer: null, nextMatchesExpanded: false, historyExpanded: false, connectivityExpanded: false, polymarketByMatch: new Map(), paperStatus: null };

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
      ["polymarket", "connectionPolymarket"],
      ["aloha_api", "connectionAloha"],
      ["telegram", "connectionTelegram"],
      ["sqlite", "connectionSqlite"]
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
    text("connectivitySummary", online + " DIN 4 ACTIVE");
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

  function updateMatchCountdown(node) {
    node.classList.remove("is-urgent");
    if (!node.dataset.kickoff) { node.textContent = "—"; return; }
    const kickoff = Number(node.dataset.kickoff);
    if (!Number.isFinite(kickoff)) { node.textContent = "—"; return; }
    if (node.dataset.live === "true") { node.textContent = "LIVE"; return; }
    if (node.dataset.paused === "true") { node.textContent = "PAUZĂ"; return; }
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
    const queue = matches.length ? matches : (match ? [match] : []);
    const empty = queue.length === 0;
    $("nextMatchEmpty").hidden = !state.nextMatchesExpanded || !empty;
    $("nextMatchDetails").hidden = !state.nextMatchesExpanded || empty;
    const toggle = $("nextMatchToggle");
    if (toggle) {
      toggle.setAttribute("aria-expanded", state.nextMatchesExpanded ? "true" : "false");
      toggle.classList.toggle("is-expanded", state.nextMatchesExpanded);
    }
    text("selectedMatchCount", queue.length + (queue.length === 1 ? " SELECTAT" : " SELECTATE"));
    const root = $("nextMatchDetails");

    const make = (tag, className) => {
      const node = document.createElement(tag);
      node.className = className;
      return node;
    };

    const formatKickoff = (date) => {
      if (!date || Number.isNaN(date.getTime())) return { date: "DATĂ NESTABILITĂ", time: "" };
      const parts = new Intl.DateTimeFormat("ro-RO", {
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
        hour: "2-digit", minute: "2-digit", second: "2-digit"
      }) + "." + String(date.getMilliseconds()).padStart(3, "0");
      const age = Math.max(0, Date.now() - date.getTime()) / 1000;
      const sourceLabel = source === "websocket" ? "WS" :
        (source === "rest" || source === "rest_reconciliation" ? "REST" :
        (source === "stale" ? "STALE" : "OFF"));
      return sourceLabel + " · " + time + " · " + age.toFixed(1).replace(".", ",") + " s";
    };

    const createCard = () => {
      const card = make("article", "next-match");
      const meta = make("div", "match-meta");
      const competition = make("strong", "match-competition");
      const price = make("strong", "match-price");
      const lambda = make("strong", "match-lambda");
      const date = make("div", "match-date");
      const dateTime = make("span", "match-date-time");
      const dateDay = make("span", "match-date-day");
      date.append(dateTime, dateDay);
      meta.append(competition, lambda, date);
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
      card._matchElements = { competition, price, priceUpdated, lambda, dateTime, dateDay, home, away, countdown, score };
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
      const els = card._matchElements;
      const homeTeam = item.home && typeof item.home === "object" ? item.home : {};
      const awayTeam = item.away && typeof item.away === "object" ? item.away : {};
      const country = String(item.competition_country || homeTeam.country || awayTeam.country || "").trim();
      const competitionName = String(item.competition || "").trim();
      els.competition.textContent =
        [country.toUpperCase(), competitionName].filter(Boolean).join(" · ") || "COMPETIȚIE NECUNOSCUTĂ";
      const marketState = state.polymarketByMatch.get(key);
      const bestAskCents = marketState && marketState.status === "matched" && marketState.quote_valid === true
        ? (marketState.over_05_yes_best_ask_cents_exact ?? marketState.over_05_yes_best_ask_cents) : null;
      els.price.textContent = bestAskCents !== null && bestAskCents !== undefined && Number.isFinite(Number(bestAskCents))
        ? Number(bestAskCents).toFixed(1).replace(".", ",") + "¢" : "—";
      const quoteTimestamp = marketState && marketState.quote_confirmed_at_utc;
      const quoteSource = marketState && marketState.quote_connection;
      els.priceUpdated.dataset.quoteTimestamp = quoteTimestamp || "";
      els.priceUpdated.dataset.quoteSource = quoteSource || "";
      els.priceUpdated.textContent = quoteTimestamp ? formatQuoteAge(quoteTimestamp, quoteSource) : "AȘTEPTARE PREȚ";
      els.priceUpdated.title = quoteTimestamp
        ? "Ora confirmării la server: " + quoteTimestamp
        : "Nu a fost primită încă o confirmare de preț.";
      els.price.title = quoteTimestamp
        ? "Ultima confirmare Order Book la server: " + quoteTimestamp
        : "Preț indisponibil sau neconfirmat";
      const lambdaValue = item.lambda_total;
      els.lambda.textContent = lambdaValue !== null && lambdaValue !== undefined && Number.isFinite(Number(lambdaValue))
        ? "λ " + Number(lambdaValue).toFixed(2) : "λ —";
      const kickoff = item.kickoff_utc ? new Date(item.kickoff_utc) : null;
      const kickoffLabel = formatKickoff(kickoff);
      els.dateTime.textContent = kickoffLabel.time;
      els.dateDay.textContent = kickoffLabel.date;
      els.countdown.dataset.kickoff = kickoff && !Number.isNaN(kickoff.getTime()) ? String(kickoff.getTime()) : "";
      const short = String(item.status_short || "").toUpperCase();
      els.countdown.dataset.live = liveCodes.has(short) ? "true" : "false";
      els.countdown.dataset.paused = pausedCodes.has(short) ? "true" : "false";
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
      const meta = document.createElement("span"); meta.textContent = [item.type, item.timestamp_local || item.timestamp_utc, item.status].filter(Boolean).join(" · ");
      const result = document.createElement("div"); result.className = "history-result"; result.textContent = item.net_profit == null ? (item.amount == null ? "—" : money(item.amount)) : money(item.net_profit);
      main.append(title, meta); row.append(main, result); root.append(row);
    }
  }

  function render(snapshot) {
    if (!snapshot || typeof snapshot !== "object") return;
    state.snapshot = snapshot;
    const marketStates = safeArray(snapshot.polymarket && snapshot.polymarket.markets);
    state.polymarketByMatch = new Map(marketStates.map(item => [String(item.source_match_id), item]));
    const bot = snapshot.bot || {};
    const capital = snapshot.capital || {};
    const currency = capital.currency || "USDC";
    text("currencyLabel", currency);
    text("capitalAvailable", money(capital.available, currency));
    text("capitalLocked", money(capital.locked, currency));
    text("capitalProfit", money(capital.net_profit, currency));
    const legacyStart = $("startButton"), legacyStop = $("stopButton");
    if (legacyStart) legacyStart.disabled = !(state.connected && bot.can_start === true);
    if (legacyStop) legacyStop.disabled = !(state.connected && bot.can_stop === true);
    renderPosition(snapshot.active_position || null, currency);
    renderNextMatch(snapshot.next_match || null, snapshot.selected_matches);
    renderHistory(snapshot.operations);
    renderConnections(snapshot.connectivity || {});
    if (snapshot.paper) renderPaper(snapshot.paper);
    text("updatedAt", "Ultima actualizare: " + (snapshot.updated_at_local || snapshot.updated_at_utc || "—"));
  }

  async function refresh() {
    try {
      const response = await fetch(API_BASE + "/api/v1/dashboard", { headers: { Accept: "application/json" }, cache: "no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      setConnection(true, "API CONECTAT");
      render(data);
    } catch (error) {
      setConnection(false, "API INDISPONIBIL");
    }
  }

  function paperToken() { return $("paperToken").value.trim(); }

  function paperFeedback(message, error = false) {
    const node = $("paperFeedback");
    node.textContent = message;
    node.classList.toggle("is-error", error);
  }

  function renderPaper(status) {
    if (!status || typeof status !== "object") return;
    state.paperStatus = status;
    const stateName = String(status.state || "unknown");
    const label = {
      unconfigured: "NECONFIGURAT",
      stopped: status.loss_latch ? "OPRIT · PIERDERE" : "OPRIT",
      running: "ACTIV · PAPER",
      stopping: "STOPPING · POZIȚIE GESTIONATĂ",
      reconciliation_required: "BLOCAT · RECONCILIERE"
    }[stateName] || stateName.replaceAll("_", " ").toUpperCase();
    text("paperState", label);
    $("paperState").className = "paper-state " + (stateName === "running" ? "online" : (status.loss_latch || stateName === "reconciliation_required" ? "offline" : ""));
    text("paperAvailable", money(status.available_balance));
    text("paperLocked", money(status.locked_balance));
    text("paperClosed", status.closed_trade_count == null ? "—" : status.closed_trade_count);
    const position = status.open_position;
    text("paperPosition", position
      ? "Poziție PAPER deschisă: " + (position.match_name || position.source_match_id) + " · " + position.shares + " shares."
      : "Nu există poziție PAPER deschisă.");
    $("paperStart").disabled = stateName !== "stopped" || Boolean(status.loss_latch);
    $("paperStop").disabled = stateName !== "running";
    $("paperResetLoss").disabled = !status.loss_latch;
    $("paperConfigure").disabled = stateName !== "unconfigured";
    $("paperBalance").disabled = stateName !== "unconfigured";
  }

  async function paperRequest(path, method = "GET", body = null) {
    const token = paperToken();
    if (!token) throw new Error("Introdu tokenul de control PAPER configurat pe server.");
    const headers = { Accept: "application/json", "X-Paper-Control-Token": token };
    if (body !== null) headers["Content-Type"] = "application/json";
    const response = await fetch(API_BASE + path, {
      method, headers, cache: "no-store",
      ...(body !== null ? { body: JSON.stringify(body) } : {})
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || result.message || ("HTTP " + response.status));
    return result;
  }

  async function paperAction(action) {
    const buttons = ["paperCheck", "paperConfigure", "paperStart", "paperStop", "paperResetLoss"];
    buttons.forEach(id => { $(id).disabled = true; });
    let commandConfirmed = false;
    try {
      if (action === "check") {
        renderPaper(await paperRequest("/api/v1/paper/status"));
        paperFeedback("Status PAPER verificat de API.");
        return;
      }
      if (action === "configure") {
        const amount = Number($("paperBalance").value);
        if (!Number.isFinite(amount) || amount <= 0) throw new Error("Introdu un sold virtual pozitiv.");
        await paperRequest("/api/v1/paper/configure", "POST", { initial_balance_usdc: String(amount) });
      } else if (action === "start") {
        await paperRequest("/api/v1/paper/start", "POST", {});
      } else if (action === "stop") {
        await paperRequest("/api/v1/paper/stop", "POST", {});
      } else if (action === "reset-loss") {
        const reason = $("paperResetReason").value.trim();
        if (!reason) throw new Error("Resetarea loss latch necesită un motiv explicit.");
        await paperRequest("/api/v1/paper/reset-loss", "POST", { reason });
        $("paperResetReason").value = "";
      }
      commandConfirmed = true;
      try {
        renderPaper(await paperRequest("/api/v1/paper/status"));
        paperFeedback("Comanda " + action.toUpperCase() + " a fost confirmată de API.");
      } catch (statusError) {
        state.paperStatus = null;
        paperFeedback("Comanda " + action.toUpperCase() + " a fost confirmată; statusul nu a putut fi reîncărcat: " + statusError.message, true);
      }
    } catch (error) {
      paperFeedback((commandConfirmed ? "Comanda a fost confirmată; " : "Acțiune PAPER neconfirmată: ") + error.message, true);
    } finally {
      $("paperCheck").disabled = false;
      if (state.paperStatus) renderPaper(state.paperStatus);
      else ["paperConfigure", "paperStart", "paperStop", "paperResetLoss"].forEach(id => { $(id).disabled = true; });
      if (state.snapshot) render(state.snapshot);
    }
  }

  function connectSocket() {
    if (!("WebSocket" in window)) return;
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
          setConnection(true, "API CONECTAT");
          refresh();
        });
        socket.addEventListener("message", (event) => {
          try {
            const payload = JSON.parse(event.data);
            if (payload.type === "dashboard" && payload.data) render(payload.data);
            else if (payload.data) render(payload.data);
          } catch (_) { /* Ignore malformed push; REST refresh remains available. */ }
        });
        socket.addEventListener("close", () => {
          if (state.socket === socket) state.socket = null;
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


  let pmAuthPending = false;
  const pmMoney = value => value == null || !Number.isFinite(Number(value)) ? "—" : Number(value).toLocaleString("ro-RO", {minimumFractionDigits:2, maximumFractionDigits:2}) + " USDC";

  async function refreshPolymarketAccount() {
    try {
      const response = await fetch(API_BASE + "/api/v1/polymarket/account/status", {headers:{Accept:"application/json"}, cache:"no-store"});
      const account = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(account.detail || "Status Polymarket indisponibil.");
      const authenticated = account.connection?.authenticated === true;
      text("pmAuthState", authenticated ? "AUTORIZAT" : "NECONECTAT");
      $("pmAuthState").className = "account-state " + (authenticated ? "online" : "");
      text("pmBalance", pmMoney(account.balance?.total_usdc));
      text("pmReserved", pmMoney(account.balance?.reserved_usdc));
      text("pmAvailable", pmMoney(account.balance?.available_usdc));
      text("pmOrders", account.open_orders?.count == null ? "—" : account.open_orders.count);
      text("pmTrades", account.trades?.count == null ? "—" : account.trades.count);
      $("pmAuthorizeButton").disabled = authenticated || pmAuthPending || account.encryption_ready !== true;
      text("pmAuthMessage", authenticated
        ? (account.connection.status === "connected" ? "Cont autorizat. Citirile private CLOB sunt sincronizate." : "Cont autorizat; sincronizarea privată este parțială.")
        : (account.encryption_ready ? "Apasă pentru autorizare MetaMask." : "Cheia de criptare server nu este configurată."));
    } catch (error) {
      text("pmAuthMessage", error.message || "Nu s-a putut citi statusul Polymarket.");
      $("pmAuthorizeButton").disabled = true;
    }
  }

  async function authorizePolymarket() {
    if (pmAuthPending) return;
    const provider = window.ethereum;
    if (!provider || typeof provider.request !== "function") {
      toast("Deschide Aloha-Bot în browserul MetaMask.");
      return;
    }
    pmAuthPending = true;
    $("pmAuthorizeButton").disabled = true;
    text("pmAuthMessage", "Se pregătește autorizarea MetaMask…");
    try {
      const challengeResponse = await fetch(API_BASE + "/api/v1/polymarket/account/auth-challenge", {method:"POST",headers:{Accept:"application/json"},cache:"no-store"});
      const challenge = await challengeResponse.json().catch(() => ({}));
      if (!challengeResponse.ok) throw new Error(challenge.detail || "Nu s-a putut crea provocarea de autorizare.");
      const accounts = await provider.request({method:"eth_requestAccounts"});
      const selected = Array.isArray(accounts) && accounts.length ? String(accounts[0]) : "";
      const expected = String(challenge.typed_data?.message?.address || "");
      if (!selected || selected.toLowerCase() !== expected.toLowerCase()) {
        throw new Error("MetaMask nu are selectat signer-ul configurat pentru Laganenze.");
      }
      const signature = await provider.request({method:"eth_signTypedData_v4",params:[selected,JSON.stringify(challenge.typed_data)]});
      const response = await fetch(API_BASE + "/api/v1/polymarket/account/authorize", {
        method:"POST",headers:{"Content-Type":"application/json",Accept:"application/json"},cache:"no-store",
        body:JSON.stringify({challenge_id:challenge.challenge_id,signature})
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || "Polymarket a respins autorizarea.");
      toast("Contul Polymarket a fost autorizat.");
      await refreshPolymarketAccount();
    } catch (error) {
      text("pmAuthMessage", error.message || "Autorizarea MetaMask a eșuat.");
      toast(error.message || "Autorizarea MetaMask a eșuat.");
    } finally {
      pmAuthPending = false;
      await refreshPolymarketAccount();
    }
  }

  $("pmAuthorizeButton").addEventListener("click", authorizePolymarket);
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
  $("paperCheck").addEventListener("click", () => paperAction("check"));
  $("paperConfigure").addEventListener("click", () => paperAction("configure"));
  $("paperStart").addEventListener("click", () => paperAction("start"));
  $("paperStop").addEventListener("click", () => paperAction("stop"));
  $("paperResetLoss").addEventListener("click", () => paperAction("reset-loss"));
  refresh();
  refreshPolymarketAccount();
  window.setInterval(refreshPolymarketAccount, 60000);
  connectSocket();
  window.setInterval(refresh, 15000);
})();
