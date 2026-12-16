(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const API_BASE = "";
  const state = { connected: false, snapshot: null, socket: null, toastTimer: null, nextMatchesExpanded: false, historyExpanded: false, connectivityExpanded: false, polymarketByMatch: new Map(), paperStatus: null, syntheticStatus: null };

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

  function renderPolymarketAccount(account) {
    if (!account || typeof account !== "object") return;
    const profile = account.profile || {};
    const identity = account.identity || {};
    const connection = account.connection || {};
    const authentication = account.authentication || {};
    const data = account.account_data || {};
    const balance = data.balance || {};
    const positions = data.positions || {};
    const orders = data.open_orders || {};
    const activity = data.activity || {};
    const labels = {
      not_connected: "NECONECTAT",
      connected: "CONECTAT",
      authenticated: "AUTENTIFICAT",
      not_configured: "NECONFIGURAT",
      not_synced: "NESINCRONIZAT",
      pending: "ÎN AȘTEPTARE",
      unverified: "NEVERIFICAT",
      ready: "PREGĂTIT",
      revoked: "REVOCAT",
      expired: "EXPIRAT"
    };
    const connectionStatus = String(connection.status || "not_connected");
    text("polymarketAccountState", labels[connectionStatus] || connectionStatus.replaceAll("_", " ").toUpperCase());
    $("polymarketAccountState").className = "paper-state " + (connection.authenticated === true ? "online" : "");
    text("polymarketAccountUsername", profile.username || "—");
    text("polymarketProfileWallet", profile.profile_wallet_address || "—");
    text("polymarketSignerAddress", identity.signer_address || "NEIDENTIFICAT");
    text("polymarketWalletType", labels[identity.wallet_type] || String(identity.wallet_type || "unverified").replaceAll("_", " ").toUpperCase());
    text("polymarketClobStatus", labels[authentication.clob_credentials] || String(authentication.clob_credentials || "not_configured").replaceAll("_", " ").toUpperCase());
    text("polymarketRelayerStatus", labels[authentication.relayer_credentials] || String(authentication.relayer_credentials || "not_configured").replaceAll("_", " ").toUpperCase());
    text("polymarketSessionStatus", labels[authentication.session_key] || String(authentication.session_key || "not_configured").replaceAll("_", " ").toUpperCase());
    const asset = balance.asset || "";
    text("polymarketBalanceTotal", balance.status === "synced" ? money(balance.total, asset) : "—");
    text("polymarketBalanceAvailable", balance.status === "synced" ? money(balance.available, asset) : "—");
    text("polymarketBalanceAllowance", balance.status === "synced" ? money(balance.allowance, asset) : "—");
    text("polymarketPositionsCount", positions.status === "synced" && positions.count != null ? positions.count : "—");
    text("polymarketOrdersCount", orders.status === "synced" && orders.count != null ? orders.count : "—");
    text("polymarketActivityCount", activity.status === "synced" && activity.count != null ? activity.count : "—");
    text("polymarketAccountNote", account.message || "Datele contului vor apărea după implementarea și autorizarea conectorului.");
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
    renderPolymarketAccount(snapshot.polymarket_account);
    if (snapshot.paper) renderPaper(snapshot.paper);
    const syntheticSection = $("syntheticPaperSection");
    const syntheticEnabled = snapshot.synthetic_paper_enabled === true;
    if (syntheticSection) syntheticSection.hidden = !syntheticEnabled;
    if (syntheticEnabled && snapshot.synthetic_paper) renderSynthetic(snapshot.synthetic_paper);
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

  function renderSynthetic(status) {
    if (!status || typeof status !== "object") return;
    state.syntheticStatus = status;
    const stateName = String(status.state || "stopped");
    const labels = { stopped: "OPRITĂ", running: "ACTIVĂ", completed: "FINALIZATĂ" };
    $("syntheticState").textContent = labels[stateName] || stateName.toUpperCase();
    $("syntheticState").className = "paper-state " + (stateName === "running" ? "online" : "");
    const elapsed = Math.max(0, Number(status.elapsed_seconds) || 0);
    const duration = Math.max(0, Number(status.duration_seconds) || 150);
    const clock = value => Math.floor(value / 60) + ":" + String(value % 60).padStart(2, "0");
    text("syntheticElapsed", clock(Math.min(elapsed, duration)) + " / " + clock(duration));
    text("syntheticAvailable", money(status.available_balance));
    const position = status.open_position;
    text("syntheticPosition", position ? position.match_name : (status.closed_position ? status.closed_position.match_name + " · ÎNCHISĂ" : "NICIUNA"));
    $("syntheticStart").disabled = stateName === "running";
    $("syntheticStop").disabled = stateName !== "running";
    $("syntheticClose").disabled = !position || stateName === "running";
    const closed = status.closed_position;
    text("syntheticSettlement", closed
      ? "POZIȚIE ÎNCHISĂ la " + Math.round(Number(closed.exit_price) * 100) + "¢ · Încasare " + money(closed.exit_proceeds) + " · Profit net " + money(closed.realized_profit)
      : position ? "Poziție deschisă · " + money(position.invested) + " blocați · ieșire de test disponibilă după finalizarea sesiunii."
      : "Rezultatul poziției: încă necalculat.");

    const eventsRoot = $("syntheticEvents");
    eventsRoot.replaceChildren();
    const kindLabels = {
      odds_ladder: "SCĂDERE COTE 89¢ → 85¢",
      red_card: "CARTONAȘ ROȘU",
      score_already_open: "SCOR 1–0 DE LA START",
      goal_after_start: "GOL DUPĂ START",
      control: "EVENIMENT DE CONTROL"
    };
    const reasonLabels = {
      eligible: "ELIGIBIL",
      score_not_0_0: "RESPINS · SCOR DIFERIT",
      red_card_present: "RESPINS · CARTONAȘ ROȘU",
      entry_price_above_85_cents: "RESPINS · PREȚ PESTE 85¢",
      minute_limit_reached: "RESPINS · LIMITĂ MINUT",
      not_evaluated: "ÎN AȘTEPTARE"
    };
    for (const event of Array.isArray(status.events) ? status.events : []) {
      const card = document.createElement("article");
      card.className = "synthetic-event";
      const head = document.createElement("div");
      head.className = "synthetic-event-head";
      const name = document.createElement("strong");
      name.className = "synthetic-event-name";
      name.textContent = event.name || "Eveniment sintetic";
      const kind = document.createElement("span");
      kind.className = "synthetic-event-kind";
      kind.textContent = kindLabels[event.kind] || event.kind || "SCENARIU";
      head.append(name, kind);
      const data = document.createElement("div");
      data.className = "synthetic-event-data";
      const values = [
        ["MINUT", String(event.minute || 0) + "'"],
        ["SCOR", String(event.home_score || 0) + "–" + String(event.away_score || 0)],
        ["ROȘII", String((event.home_red || 0) + (event.away_red || 0))],
        ["COTA", Math.round(Number(event.best_ask || 0) * 100) + "¢"]
      ];
      for (const [label, value] of values) {
        const cell = document.createElement("span");
        const small = document.createElement("small");
        small.textContent = label;
        const strong = document.createElement("strong");
        strong.textContent = value;
        cell.append(small, strong);
        data.append(cell);
      }
      const foot = document.createElement("div");
      foot.className = "synthetic-event-foot";
      const decision = document.createElement("span");
      decision.textContent = reasonLabels[event.decision_reason] || String(event.decision_reason || "—").replaceAll("_", " ").toUpperCase();
      if (!event.eligible) decision.classList.add("is-ineligible");
      const action = document.createElement("strong");
      action.textContent = event.action === "VIRTUAL_BUY" ? "BUY VIRTUAL" :
        (event.action === "blocked_global_position" ? "BLOCAT · POZIȚIE DESCHISĂ" :
        (event.action === "virtual_position_open" ? "POZIȚIE DESCHISĂ" : "FĂRĂ BUY"));
      foot.append(decision, action);
      card.append(head, data, foot);
      eventsRoot.append(card);
    }
    if (!eventsRoot.children.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "Apasă START PAPER · DATE SINTETICE pentru a încărca cele cinci scenarii.";
      eventsRoot.append(empty);
    }

    const logsRoot = $("syntheticLogs");
    logsRoot.replaceChildren();
    for (const item of (Array.isArray(status.logs) ? status.logs : []).slice().reverse()) {
      const line = document.createElement("div");
      line.className = "synthetic-log";
      const time = document.createElement("time");
      time.textContent = clock(Number(item.elapsed_seconds) || 0);
      const message = document.createElement("span");
      message.textContent = item.message || item.type || "Actualizare";
      line.append(time, message);
      logsRoot.append(line);
    }
    if (!logsRoot.children.length) {
      const empty = document.createElement("span");
      empty.className = "synthetic-log-empty";
      empty.textContent = "Așteaptă pornirea simulării.";
      logsRoot.append(empty);
    }
  }

  async function syntheticAction(action) {
    $("syntheticStart").disabled = true;
    $("syntheticStop").disabled = true;
    const feedback = $("syntheticFeedback");
    try {
      await paperRequest("/api/v1/synthetic-paper/" + action, "POST", {});
      const status = await paperRequest("/api/v1/synthetic-paper/status");
      renderSynthetic(status);
      feedback.textContent = action === "start"
        ? "START confirmat de API. Cele cinci scenarii evoluează automat."
        : action === "stop" ? "STOP confirmat de API. Rezultatele rămân vizibile pentru analiză."
        : "Închiderea virtuală a fost confirmată. Soldul și profitul au fost reconciliate.";
      feedback.classList.remove("is-error");
    } catch (error) {
      feedback.textContent = "Acțiune sintetică neconfirmată: " + error.message;
      feedback.classList.add("is-error");
      if (state.syntheticStatus) renderSynthetic(state.syntheticStatus);
    }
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
  $("syntheticStart").addEventListener("click", () => syntheticAction("start"));
  $("syntheticStop").addEventListener("click", () => syntheticAction("stop"));
  $("syntheticClose").addEventListener("click", () => syntheticAction("close"));
  refresh();
  connectSocket();
  window.setInterval(refresh, 15000);
})();
