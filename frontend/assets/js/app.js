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

  const countryCodes = {
    indonesia:"ID", indonezia:"ID", usa:"US", "united states":"US", "statele unite":"US", sua:"US",
    england:"GB", "united kingdom":"GB", "great britain":"GB", scotland:"GB", wales:"GB",
    germany:"DE", germania:"DE", france:"FR", franta:"FR", italy:"IT", italia:"IT",
    spain:"ES", spania:"ES", portugal:"PT", portugalia:"PT", netherlands:"NL", olanda:"NL",
    belgium:"BE", belgia:"BE", austria:"AT", switzerland:"CH", elvetia:"CH",
    czechia:"CZ", "czech republic":"CZ", cehia:"CZ", croatia:"HR", croatiaa:"HR",
    turkey:"TR", turkiye:"TR", turcia:"TR", greece:"GR", grecia:"GR", poland:"PL", polonia:"PL",
    sweden:"SE", suedia:"SE", norway:"NO", norvegia:"NO", denmark:"DK", danemarca:"DK",
    finland:"FI", finlanda:"FI", romania:"RO", canada:"CA", mexico:"MX", brazil:"BR", brazilia:"BR",
    argentina:"AR", japan:"JP", india:"IN", egypt:"EG", nigeria:"NG", "south korea":"KR",
    "saudi arabia":"SA", "united arab emirates":"AE", australia:"AU", ireland:"IE",
    ukraine:"UA", russia:"RU", serbia:"RS", slovenia:"SI", slovakia:"SK", hungary:"HU",
    bulgaria:"BG", cyprus:"CY", israel:"IL", qatar:"QA", morocco:"MA", tunisia:"TN",
    "south africa":"ZA", chile:"CL", colombia:"CO", peru:"PE", paraguay:"PY", uruguay:"UY"
  };

  function countryFlag(country, countryCode) {
    const direct = String(countryCode || "").trim().toUpperCase();
    const normalized = String(country || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
    const code = /^[A-Z]{2}$/.test(direct) ? direct : countryCodes[normalized];
    return code ? String.fromCodePoint(...[...code].map(char => 127397 + char.charCodeAt(0))) : "";
  }

  function updateMatchCountdown(node) {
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
    $("nextMatchEmpty").hidden = !empty;
    $("nextMatchDetails").hidden = empty;
    text("selectedMatchCount", queue.length + (queue.length === 1 ? " SELECTAT" : " SELECTATE"));
    const root = $("nextMatchDetails");
    root.replaceChildren();

    const make = (tag, className) => {
      const node = document.createElement(tag);
      node.className = className;
      return node;
    };

    const formatKickoff = (date) => {
      if (!date || Number.isNaN(date.getTime())) return "DATĂ NESTABILITĂ";
      const parts = new Intl.DateTimeFormat("ro-RO", {
        day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"
      }).formatToParts(date);
      const get = type => (parts.find(part => part.type === type) || {}).value || "";
      return get("day") + " " + get("month").replace(".", "").toUpperCase() + " · " + get("hour") + ":" + get("minute");
    };

    const addTeam = (card, teamValue, sideName, redCount) => {
      const team = teamValue && typeof teamValue === "object" ? teamValue : { name: teamValue };
      const side = make("div", "match-side " + sideName);
      const crestRow = make("div", "match-crest-row");
      const addRedCard = () => {
        if (redCount <= 0) return;
        const marker = make("span", "red-card-marker");
        marker.setAttribute("role", "img");
        marker.setAttribute("aria-label", redCount + (redCount === 1 ? " cartonaș roșu" : " cartonașe roșii"));
        if (redCount > 1) {
          const count = make("span", "red-card-count");
          count.textContent = String(redCount);
          marker.append(count);
        }
        crestRow.append(marker);
      };
      const logo = make("img", "match-team-logo");
      const logoUrl = team.logo || team.logo_url || "";
      if (logoUrl) {
        logo.src = logoUrl;
        logo.alt = "";
        logo.loading = "lazy";
        logo.referrerPolicy = "no-referrer";
        logo.addEventListener("error", () => {
          const fallback = make("span", "team-logo-fallback");
          fallback.textContent = String(team.name || "—").trim().slice(0, 3).toUpperCase();
          logo.replaceWith(fallback);
        }, { once: true });
      } else {
        const fallback = make("span", "team-logo-fallback");
        fallback.textContent = String(team.name || "—").trim().slice(0, 3).toUpperCase();
        crestRow.append(fallback);
      }
      if (sideName === "home") {
        if (logoUrl) crestRow.append(logo);
        addRedCard();
      } else {
        addRedCard();
        if (logoUrl) crestRow.append(logo);
      }
      const name = make("strong", "match-team-name");
      name.textContent = team.name || "—";
      side.append(crestRow, name);
      card.append(side);
    };

    const liveCodes = new Set(["1H", "2H", "LIVE", "ET", "P"]);
    const pausedCodes = new Set(["HT", "BT"]);
    for (const item of queue) {
      const card = make("article", "next-match");
      const meta = make("div", "match-meta");
      const competition = make("strong", "match-competition");
      const country = String(item.competition_country || "").trim();
      const flag = countryFlag(country, item.competition_country_code);
      competition.textContent = [flag, country.toUpperCase(), item.competition].filter(Boolean).join(" ").replace(country && item.competition ? country.toUpperCase() + " " + item.competition : "", country.toUpperCase() + " · " + item.competition) || "COMPETIȚIE NECUNOSCUTĂ";
      const lambda = make("strong", "match-lambda");
      const lambdaValue = item.lambda_v2_total;
      lambda.textContent = lambdaValue !== null && lambdaValue !== undefined && Number.isFinite(Number(lambdaValue))
        ? "λ " + Number(lambdaValue).toFixed(2) : "λ —";
      const date = make("span", "match-date");
      const kickoff = item.kickoff_utc ? new Date(item.kickoff_utc) : null;
      date.textContent = formatKickoff(kickoff);
      meta.append(competition, lambda, date);

      const teams = make("div", "match-teams");
      const red = item.red_cards || {};
      addTeam(teams, item.home, "home", Number(red.home) || 0);
      const center = make("div", "match-center");
      const countdown = make("span", "match-countdown");
      const short = String(item.status_short || "").toUpperCase();
      countdown.dataset.kickoff = kickoff && !Number.isNaN(kickoff.getTime()) ? String(kickoff.getTime()) : "";
      countdown.dataset.live = liveCodes.has(short) ? "true" : "false";
      countdown.dataset.paused = pausedCodes.has(short) ? "true" : "false";
      updateMatchCountdown(countdown);
      const score = make("strong", "match-score");
      score.textContent = item.score && item.score.home != null && item.score.away != null
        ? item.score.home + " – " + item.score.away : "VS";
      center.append(countdown, score);
      teams.append(center);
      addTeam(teams, item.away, "away", Number(red.away) || 0);
      card.append(meta, teams);
      root.append(card);
    }

    if (!window.__alohaMatchCountdownTimer) {
      window.__alohaMatchCountdownTimer = window.setInterval(() => {
        document.querySelectorAll(".match-countdown[data-kickoff]").forEach(updateMatchCountdown);
      }, 1000);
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
