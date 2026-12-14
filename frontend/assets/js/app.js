(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const API_BASE = "";
  const state = { connected: false, snapshot: null, socket: null, toastTimer: null };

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
      $("startButton").disabled = true;
      $("stopButton").disabled = true;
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
    text("connectivitySummary", online + " / 4 ACTIVE");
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

  function renderNextMatch(match, selectedMatches) {
    const matches = safeArray(selectedMatches);
    const queue = matches.length ? matches : (match ? [match] : []);
    const empty = queue.length === 0;
    $("nextMatchEmpty").hidden = !empty;
    $("nextMatchDetails").hidden = empty;
    text("selectedMatchCount", queue.length + (queue.length === 1 ? " SELECTAT" : " SELECTATE"));
    const root = $("nextMatchDetails");
    root.replaceChildren();

    const addTeam = (parent, team, fallbackLabel) => {
      const node = document.createElement("div");
      node.className = "match-team";
      const logoUrl = team && (team.logo || team.logo_url);
      if (logoUrl) {
        const logo = document.createElement("img");
        logo.className = "match-team-logo";
        logo.src = logoUrl;
        logo.alt = (team.name || fallbackLabel) + " logo";
        logo.loading = "lazy";
        logo.referrerPolicy = "no-referrer";
        logo.addEventListener("error", () => {
          const fallback = document.createElement("span");
          fallback.className = "team-logo-fallback";
          fallback.textContent = String(team.name || fallbackLabel).trim().slice(0, 3).toUpperCase();
          logo.replaceWith(fallback);
        }, { once: true });
        node.append(logo);
      } else {
        const fallback = document.createElement("span");
        fallback.className = "team-logo-fallback";
        fallback.textContent = String(team && team.name || fallbackLabel).trim().slice(0, 3).toUpperCase();
        node.append(fallback);
      }
      const name = document.createElement("strong");
      name.textContent = team && team.name ? team.name : team || "—";
      node.append(name);
      parent.append(node);
    };

    for (const item of queue) {
      const card = document.createElement("div");
      card.className = "next-match";
      const teams = document.createElement("div");
      teams.className = "match-teams";
      addTeam(teams, item.home, "Gazde");
      const versus = document.createElement("span");
      versus.className = "versus";
      versus.textContent = "VS";
      teams.append(versus);
      addTeam(teams, item.away, "Oaspeți");

      const foot = document.createElement("div");
      foot.className = "match-foot";
      const competition = document.createElement("span");
      competition.textContent = item.competition || "Competiție necunoscută";
      const stateLabel = document.createElement("span");
      const score = item.score && item.score.home != null && item.score.away != null
        ? " · " + item.score.home + "-" + item.score.away : "";
      const minute = item.elapsed_minute == null ? "" : " · " + item.elapsed_minute + "'";
      stateLabel.textContent = (item.status_label || item.status || "NECUNOSCUT").toString().replaceAll("_", " ").toUpperCase() + minute + score;
      foot.append(competition, stateLabel);

      const matchCards = document.createElement("div");
      matchCards.className = "match-card-counts";
      const yellow = item.yellow_cards || {};
      const red = item.red_cards || {};
      const count = (value) => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;
      const homeCards = document.createElement("span");
      homeCards.className = "team-card-count";
      homeCards.innerHTML = '<i class="card-symbol yellow" aria-hidden="true"></i><b>' + count(yellow.home) + '</b><i class="card-symbol red" aria-hidden="true"></i><b>' + count(red.home) + '</b>';
      const cardCaption = document.createElement("span");
      cardCaption.className = "cards-caption";
      cardCaption.textContent = "CARTONAȘE";
      const awayCards = document.createElement("span");
      awayCards.className = "team-card-count";
      awayCards.innerHTML = '<i class="card-symbol yellow" aria-hidden="true"></i><b>' + count(yellow.away) + '</b><i class="card-symbol red" aria-hidden="true"></i><b>' + count(red.away) + '</b>';
      matchCards.append(homeCards, cardCaption, awayCards);

      const lambda = document.createElement("div");
      lambda.className = "match-lambda";
      const lambdaValue = item.lambda_total;
      lambda.textContent = lambdaValue !== null && lambdaValue !== undefined && Number.isFinite(Number(lambdaValue))
        ? "Lambda Total: " + Number(lambdaValue).toFixed(2)
        : "Lambda Total: —";
      const lambdaV2 = document.createElement("div");
      lambdaV2.className = "match-lambda match-lambda-v2";
      const lambdaV2Value = item.lambda_v2_total;
      lambdaV2.textContent = lambdaV2Value !== null && lambdaV2Value !== undefined && Number.isFinite(Number(lambdaV2Value))
        ? "Lambda V2 Total: " + Number(lambdaV2Value).toFixed(2)
        : "Lambda V2 Total: —";
      card.append(teams, foot, matchCards, lambda, lambdaV2);
      root.append(card);
    }
  }

  function renderHistory(operations) {
    const list = safeArray(operations);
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
    const bot = snapshot.bot || {};
    const capital = snapshot.capital || {};
    const currency = capital.currency || "USDC";
    text("currencyLabel", currency);
    text("capitalAvailable", money(capital.available, currency));
    text("capitalLocked", money(capital.locked, currency));
    text("capitalProfit", money(capital.net_profit, currency));
    text("botState", String(bot.state || "NECONFIGURAT").replaceAll("_", " ").toUpperCase());
    $("botState").className = "status-pill " + (String(bot.state).toLowerCase() === "running" ? "running" : "");
    $("startButton").disabled = !(state.connected && bot.can_start === true);
    $("stopButton").disabled = !(state.connected && bot.can_stop === true);
    text("controlNote", bot.message || "Comenzile sunt controlate exclusiv de backend.");
    renderPosition(snapshot.active_position || null, currency);
    renderNextMatch(snapshot.next_match || null, snapshot.selected_matches);
    renderHistory(snapshot.operations);
    renderConnections(snapshot.connectivity || {});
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
      text("controlNote", "Backend-ul nu răspunde. Nicio comandă de tranzacționare nu este disponibilă.");
    }
  }

  async function command(action) {
    const button = action === "start" ? $("startButton") : $("stopButton");
    if (button.disabled) return;
    button.disabled = true;
    try {
      const response = await fetch(API_BASE + "/api/v1/bot/" + action, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({})
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || result.message || "HTTP " + response.status);
      toast(result.message || (action === "start" ? "Comanda START a fost transmisă." : "Comanda STOP a fost transmisă."));
      await refresh();
    } catch (error) {
      toast("Comanda nu a fost confirmată: " + error.message);
      await refresh();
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

  $("startButton").addEventListener("click", () => command("start"));
  $("stopButton").addEventListener("click", () => command("stop"));
  refresh();
  connectSocket();
  window.setInterval(refresh, 15000);
})();
