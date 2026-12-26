// Pull down at the top of the page to reload the whole app, as in AlohaScan. An app opened from
// the iPhone home screen has no reload button and no built-in gesture.
(() => {
  "use strict";
  const THRESHOLD = 70;
  const style = document.createElement("style");
  style.textContent = "html,body{overscroll-behavior-y:none}" +
    "#pullRefresh{position:fixed;left:50%;top:calc(env(safe-area-inset-top) + 14px);z-index:1100;width:38px;height:38px;margin-left:-19px;display:grid;place-items:center;border:1px solid #162035;border-radius:50%;background:#0c1322;opacity:0;pointer-events:none}" +
    "#pullRefresh i{width:18px;height:18px;border:2.5px solid rgba(0,212,168,.25);border-top-color:#00D4A8;border-radius:50%}" +
    "#pullRefresh.is-loading i{animation:pull-refresh .7s linear infinite}" +
    "@keyframes pull-refresh{to{transform:rotate(360deg)}}";
  document.head.append(style);
  const spinner = document.createElement("div");
  spinner.id = "pullRefresh";
  spinner.setAttribute("aria-hidden", "true");
  const ring = document.createElement("i");
  spinner.append(ring);
  document.body.append(spinner);

  // The new interface scrolls inside <main> on a phone; the old one scrolls the page.
  const main = document.querySelector("main");
  const atTop = () => window.scrollY <= 0 && (!main || main.scrollTop <= 0);

  let startX = 0, startY = 0, distance = 0, pulling = false, loading = false;

  function draw(dy) {
    const progress = Math.min(dy / THRESHOLD, 1);
    spinner.style.opacity = String(progress);
    spinner.style.transform = "translateY(" + Math.min(dy * 0.45, 46) + "px) scale(" + (0.4 + 0.6 * progress) + ")";
    if (!loading) ring.style.transform = "rotate(" + Math.round(dy * 3) + "deg)";
  }
  function cancel() { pulling = false; distance = 0; if (!loading) draw(0); }

  async function reload() {
    loading = true;
    ring.style.transform = "";
    spinner.classList.add("is-loading");
    draw(THRESHOLD);
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 9000);
    try {
      // Skips the saved copy, so a new version shows at once. Without a connection the app stays
      // open: reloading then would leave an error page with no way back.
      const response = await window.fetch(location.pathname, { cache: "reload", credentials: "same-origin", signal: controller.signal });
      if (!response.ok) throw new Error("HTTP " + response.status);
      location.reload();
    } catch (_) {
      loading = false;
      spinner.classList.remove("is-loading");
      draw(0);
      const toast = document.getElementById("toast");
      if (toast) {
        toast.textContent = "Nu s-a putut reîncărca. Verifică internetul.";
        toast.hidden = false;
        window.setTimeout(() => { toast.hidden = true; }, 4200);
      }
    } finally {
      window.clearTimeout(timeout);
    }
  }

  document.addEventListener("touchstart", event => {
    if (loading) return;
    pulling = event.touches.length === 1 && atTop() && !event.target.closest("input");
    if (!pulling) { cancel(); return; }
    startX = event.touches[0].clientX;
    startY = event.touches[0].clientY;
    distance = 0;
  }, { passive: true });
  document.addEventListener("touchmove", event => {
    if (!pulling || loading) return;
    const dx = event.touches[0].clientX - startX, dy = event.touches[0].clientY - startY;
    if (event.touches.length > 1 || !atTop() || (distance === 0 && Math.abs(dx) > Math.abs(dy))) { cancel(); return; }
    distance = Math.max(0, dy);
    draw(distance);
  }, { passive: true });
  document.addEventListener("touchend", () => {
    if (!pulling || loading) return;
    pulling = false;
    if (distance >= THRESHOLD) reload(); else cancel();
  }, { passive: true });
  document.addEventListener("touchcancel", cancel, { passive: true });
})();
