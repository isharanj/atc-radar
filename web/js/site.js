/* web/js/site.js: what the pages do differently on the public website (SRS 10.4).
 *
 * In public mode the server marks <html> with data-public, whose value is the address
 * of the privacy text. Without the mark, request() is a plain fetch() and nothing on
 * the page changes.
 *
 *   request(), timeout()   fetch() that shows "Waking up…" while a sleeping server starts
 *   refusal()              the server's own words for a limit that was reached
 *   sessionId()            random id for the command log, never an address
 *   addPrivacyNotice()     the line near the command bar
 */
"use strict";
(function () {
  const C = ATC.config.SITE;
  const privacyUrl = document.documentElement.dataset.public; // undefined on a laptop
  const isPublic = privacyUrl !== undefined;

  // ---- Waking up (FR-PUB-11) ----------------------------------------------

  let answeredAt = -Infinity; // time of the server's latest answer
  let waiting = 0;
  let note = null;
  const mayBeAsleep = () => isPublic && Date.now() - answeredAt > C.SLEEPS_AFTER_MS;

  async function request(url, options) {
    if (!isPublic) return fetch(url, options);
    waiting++;
    const timer = setTimeout(() => {
      if (mayBeAsleep()) note.textContent = "Waking up… The free server sleeps when nobody uses it. This takes about a minute.";
    }, C.WAKING_NOTE_MS);
    try {
      const response = await fetch(url, options);
      if (response.status < 500) answeredAt = Date.now(); // a 5xx can come from the host, before our server runs
      return response;
    } finally {
      clearTimeout(timer);
      waiting--;
      if (!waiting || !mayBeAsleep()) note.textContent = "";
    }
  }

  /** How long to wait for an answer: longer if the server must wake up first. */
  const timeout = (ms) => (mayBeAsleep() ? Math.max(ms, C.WAKING_TIMEOUT_MS) : ms);

  /** The message of a 429 or 503 from our own server, or "". */
  async function refusal(response) {
    if (!isPublic || ![429, 503].includes(response.status)) return "";
    try {
      const { error } = await response.json();
      return typeof error === "string" ? error : "";
    } catch {
      return ""; // the host's own error page
    }
  }

  // ---- Privacy (FR-PUB-07, FR-PUB-10) ----------------------------------------

  let session; // undefined outside public mode, and then left out of the JSON

  function sessionId() {
    if (!isPublic || session) return session;
    try {
      session = localStorage.getItem(C.SESSION_KEY);
    } catch {
      // Storage is blocked: the id lasts until the page is closed.
    }
    if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(session)) {
      session = crypto.randomUUID();
      try {
        localStorage.setItem(C.SESSION_KEY, session);
      } catch {
        // As above.
      }
    }
    return session;
  }

  function addPrivacyNotice(after) {
    if (!isPublic) return;
    const p = document.createElement("p");
    p.className = "hint privacy";
    p.textContent = "Commands are sent to Google Gemini and logged anonymously. ";
    if (privacyUrl) {
      const a = document.createElement("a");
      a.href = privacyUrl;
      a.target = "_blank";
      a.rel = "noopener";
      a.textContent = "Privacy";
      p.append(a);
    }
    after.after(p);
  }

  if (isPublic) {
    note = document.createElement("p");
    note.className = "waking";
    note.setAttribute("role", "status");
    document.body.append(note);
  }

  ATC.site = { isPublic, request, timeout, refusal, sessionId, addPrivacyNotice };
})();
