// Installability and push notifications. No caching: every request goes to Doorman so nothing stale is ever shown.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});

// Every push that waits for a yes or no has two buttons. The no acts right here; the yes too when the
// push says accept: "tap", otherwise it opens the app at the push's page, as a tap on the push always does.
// iOS shows no buttons; there a tap on the notification opens it.
// A send's approval carries { approval: { id, hash, accept } }.
// Several sends of one task share one push, { approval: { id, ids, accept, hashes } }, under one tag: a
// later one replaces it without buzzing again (no renotify). Deny all refuses them. Accept all approves
// them when each could be accepted from a push of its own; with a warning among them it is Review.
const APPROVAL_ACTIONS = [{ action: "accept", title: "Accept" }, { action: "decline", title: "Deny" }];
const GROUP_ACTIONS = [{ action: "accept", title: "Review" }, { action: "decline", title: "Deny all" }];
const GROUP_TAP_ACTIONS = [{ action: "accept", title: "Accept all" }, { action: "decline", title: "Deny all" }];

// Everything else that waits carries { ask: { kind, id, accept } } (Engine.push_ask): the buttons, the
// app's own call for each, and the line the notification turns into.
const ASKS = {
  network: {
    yes: "Allow once", no: "Deny",
    call: (id, yes) => [`/owner/egress/requests/${id}/decide`, { decision: yes ? "once" : "deny", via: "notification" }],
    done: (yes) => (yes ? ["Allowed once", "It gets through for an hour."] : ["Denied", "The agent hears it can't reach it."]),
  },
  changeset: {
    yes: "Apply all", no: "Deny",
    call: (id, yes) => [`/owner/changesets/${id}/${yes ? "apply" : "reject"}`, { via: "notification" }],
    done: (yes, data) => {
      if (!yes) return ["Denied", "Nothing in it ran."];
      if (data.status !== "applied") return ["Applied in part", "Open Doorman to see what didn't run.", true];
      return ["Applied", data.approval_id ? "What it sends asks you once more." : "See it in the journal."];
    },
  },
  ruling: {
    yes: "Confirm", no: "No",
    call: (id, yes) => [`/owner/rulings/${id}/${yes ? "confirm" : "decline"}`, {}],
    done: (yes) => (yes ? ["Ruling confirmed", "Your agent stops raising it, unless it reopens."] : ["Ruling declined", "Nothing changes."]),
  },
  quarantine: {
    yes: "Release", no: "Keep held back",
    call: (id, yes) => [`/owner/quarantine/${id}/${yes ? "release" : "keep"}`, {}],
    done: (yes) => (yes ? ["Released", "Agents can read it now."] : ["Kept held back", "No agent gets it."]),
  },
};

function actionsFor(approval, ask) {
  if (approval) return approval.ids ? (approval.accept === "tap" ? GROUP_TAP_ACTIONS : GROUP_ACTIONS) : APPROVAL_ACTIONS;
  if (ask) return [{ action: "accept", title: ASKS[ask.kind].yes }, { action: "decline", title: ASKS[ask.kind].no }];
  return [];
}

self.addEventListener("push", (event) => {
  let data;
  try { data = event.data ? event.data.json() : {}; } catch (err) { data = { body: event.data.text() }; }
  const approval = data.approval && data.approval.id ? data.approval : null;
  const ask = !approval && data.ask && data.ask.id && ASKS[data.ask.kind] ? data.ask : null;
  event.waitUntil(self.registration.showNotification(data.title || "Doorman", {
    body: data.body || "", tag: data.tag, icon: "icon-192.png", data: { url: data.url || "./", approval, ask },
    actions: actionsFor(approval, ask),
  }));
});

async function openApp(url) {
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of windows) {
    try { await client.navigate(url); return await client.focus(); } catch (err) { /* not ours to navigate */ }
  }
  return self.clients.openWindow(url);
}

// Replaces the notification with a short, silent line saying what happened. A tap on it opens the
// approval. Pure confirmations go away on their own after a few seconds.
async function report(tag, title, body, url, vanish) {
  await self.registration.showNotification(title, { body, tag, icon: "icon-192.png", silent: true, data: { url } });
  if (!vanish) return;
  await new Promise((resolve) => setTimeout(resolve, 4000));
  for (const n of await self.registration.getNotifications({ tag })) if (!n.data || !(n.data.approval || n.data.ask)) n.close();
}

// A call to Doorman with the same session cookie as the app (same origin, so it goes along) and the same
// CSRF header. Null when no whole answer came within 20 s: offline, Doorman out of reach, or too slow.
const TIMEOUT_MS = 20000;
async function ask(path, options = {}) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(path, { credentials: "same-origin", ...options, signal: abort.signal,
      headers: { "X-Requested-With": "doorman", ...(options.headers || {}) } });
    const text = await response.text();
    let data = {};
    try { data = JSON.parse(text); } catch (err) { /* not JSON: the status says enough */ }
    return { response, data };
  } catch (err) {
    return null;
  } finally { clearTimeout(timer); }
}

// The same call the app makes. "offline": the device has no network at all, so nothing was tried and
// nothing happened. "lost": no answer came, and the request may still have reached Doorman (approving
// holds the call open while the send runs), so nobody here may say "nothing was decided".
async function post(path, body) {
  if (self.navigator.onLine === false) return { outcome: "offline" };
  const got = await ask(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!got) return { outcome: "lost" };
  if (got.response.ok) return { outcome: "ok", data: got.data };
  if (got.response.status === 401) return { outcome: "login" };
  return { outcome: "refused", code: got.data.code, reason: got.data.reason || `HTTP ${got.response.status}` };
}

// Accept sends the payload hash the push carried: if the payload changed since, Doorman refuses it,
// exactly as for a tap in the app. When no answer comes, Doorman is asked where the approval stands (lookUp).
async function decide(approval, approve) {
  const answer = await post(`/owner/approvals/${encodeURIComponent(approval.id)}/decide`,
    approve ? { approve: true, payload_hash: approval.hash, via: "notification" } : { approve: false, via: "notification" });
  return answer.outcome === "lost" ? lookUp(approval.id, approve) : answer;
}

// After a decision without an answer: what Doorman has. Decided as the button said ("ok", for an approve
// with what its sends did; "approved" when that can't be read), "waiting" when the decision never arrived,
// refused when it ended another way, and still "lost" when Doorman can't be asked now either.
async function lookUp(id, approve) {
  const got = await ask(`/owner/approvals/${encodeURIComponent(id)}`);
  if (!got) return { outcome: "lost" };
  if (got.response.status === 401) return { outcome: "login" };
  if (!got.response.ok) return { outcome: "lost" };
  const status = got.data.status;
  if (status === "pending") return { outcome: "waiting" };
  if (status !== (approve ? "approved" : "denied")) {
    return { outcome: "refused", code: status === "expired" ? "expired" : "decided", reason: "It was decided or closed before this." };
  }
  if (!approve) return { outcome: "ok", data: {} };
  const now = await results(id);
  return now ? { outcome: "ok", data: { results: now.results }, looked: true } : { outcome: "approved" };
}

const NEEDS_APP = new Set(["open_app", "reauth", "unauthenticated", "csrf", "invalid"]);

// Where an approved send stands now (no waiting), or null when Doorman can't be asked.
async function results(id) {
  const got = await ask(`/owner/approvals/${encodeURIComponent(id)}/results`);
  return got && got.response.ok ? got.data : null;
}

const UNDER_WAY = ["sending", "running"];

// What the send did, once it ended: sent, or open Doorman to see why not.
function outcome(tag, list, url) {
  if (list.every((r) => r.status === "done")) return report(tag, "Approved", "Sent.", url, true);
  if (list.some((r) => r.status === "unknown")) {
    return report(tag, "Approved, but it may not have gone out", "Open Doorman before you send it again.", url, false);
  }
  return report(tag, "Approved, but not sent", "Open Doorman to see what happened.", url, false);
}

// No answer, and Doorman couldn't be asked either: the one thing to say is that nobody here knows.
const NO_ANSWER = ["No answer from Doorman", "It isn't clear whether this was decided. Tap to open Doorman and look."];

// Deny all or Accept all on a grouped push: each approval it named, one by one (Accept with that
// approval's own hash). One decided elsewhere in the meantime doesn't stop the others; no connection does,
// and the line then says what was decided before it, and whether the one it stopped at is known. Anything
// else (logged out, a payload that changed) opens the review screen with what is left.
async function decideAll(tag, approval, url, approve) {
  const did = approve ? "Approved" : "Denied";
  const results = [];
  let decided = 0, gone = 0, unseen = 0;
  for (const [i, id] of approval.ids.entries()) {
    const answer = await decide({ id, hash: (approval.hashes || [])[i] }, approve);
    if (answer.outcome === "ok") {
      decided += 1;
      results.push(...(answer.data.results || []));
      // looked up after a lost answer and still going out: whether a push follows for it isn't known here
      if (answer.looked && results.some((r) => UNDER_WAY.includes(r.status))) unseen += 1;
    } else if (answer.outcome === "approved") {  // approved, but what its sends did couldn't be read
      decided += 1;
      unseen += 1;
    } else if (answer.outcome === "refused" && ["decided", "expired", "approval"].includes(answer.code)) gone += 1;
    else if (["offline", "waiting", "lost"].includes(answer.outcome)) {
      const before = decided ? `${did} ${decided}. ` : "";
      const rest = answer.outcome === "lost" ? "It isn't clear whether the next one was decided; the rest weren't."
        : decided ? "The rest weren't decided." : "Nothing was decided.";
      return report(tag, answer.outcome === "lost" ? NO_ANSWER[0] : answer.outcome === "offline" ? "You're offline" : "Not all decided",
        `${before}${rest} Tap to open it.`, url, false);
    } else {
      try { return await openApp(url); } catch (err) {
        return report(tag, "Open Doorman to decide", "Log in to approve or decline these.", url, false);
      }
    }
  }
  if (!decided) return report(tag, "Already decided", "Nothing was changed from here.", url, true);
  const title = decided === 1 ? did : `${did} ${decided === approval.ids.length ? "all " : ""}${decided}`;
  const also = gone ? ` ${gone} had already been decided.` : "";
  if (!approve) return report(tag, title, `Nothing was sent.${also}`, url, !gone);
  if (unseen) return report(tag, title, `Open Doorman to see whether everything went out.${also}`, url, false);
  if (results.some((r) => r.status !== "done" && !UNDER_WAY.includes(r.status))) {
    return report(tag, `${title}, but not all went out`, "Open Doorman to see what happened.", url, false);
  }
  // one still under way reports by a push of its own, under its own approval's tag
  if (results.some((r) => UNDER_WAY.includes(r.status))) return report(tag, `${title}: sending`, `A notification follows for what is still going out.${also}`, url, !gone);
  return report(tag, title, `Sent.${also}`, url, !gone);
}

// Doorman didn't take the decision: say why, or open the app where that is what it takes.
async function notDone(tag, answer, url) {
  if (answer.outcome === "login" || (answer.outcome === "refused" && NEEDS_APP.has(answer.code))) {
    try { return await openApp(url); } catch (err) {
      return report(tag, "Open Doorman to decide", "Log in to approve or decline this.", url, false);
    }
  }
  // offline for certain: the call wasn't tried. Still waiting: Doorman was asked and has no decision.
  if (answer.outcome === "offline") return report(tag, "You're offline", "Nothing was decided. Tap to open it.", url, false);
  if (answer.outcome === "waiting") return report(tag, "Not decided", "It's still waiting for you. Tap to open it.", url, false);
  if (answer.outcome === "lost") return report(tag, ...NO_ANSWER, url, false);
  if (answer.outcome === "approved") return report(tag, "Approved", "Open Doorman to see whether it went out.", url, false);
  if (answer.code === "decided") return report(tag, "Already decided", answer.reason, url, true);
  if (answer.code === "expired") return report(tag, "Expired", "Nothing was sent.", url, true);
  if (answer.code === "payload_changed") return report(tag, "Changed since this notification", "Nothing was sent. Tap to look at it again.", url, false);
  return report(tag, "Not done", answer.reason, url, false);
}

async function act(notification, approve) {
  const { url = "./", approval } = notification.data || {};
  const tag = notification.tag || `approval-${approval.id}`;
  // A passkey, a payment, a warning: approve on the approval screen, not from here.
  if (approve && approval.accept !== "tap") return openApp(url);
  if (approval.ids) return decideAll(tag, approval, url, approve);
  const answer = await decide(approval, approve);
  if (answer.outcome !== "ok") return notDone(tag, answer, url);
  const list = answer.data.results || [];
  if (!approve) return report(tag, "Denied", "Nothing was sent.", url, true);
  if (!list.some((r) => UNDER_WAY.includes(r.status))) return outcome(tag, list, url);
  // looked up after a lost answer: whether Doorman will send a push for it isn't known here
  if (answer.looked) return report(tag, "Approved: sending", "Open Doorman to see when it's out.", url, false);
  // Doorman answered after about 3 s with the send still under way (a big upload): its outcome comes as a
  // push under this tag. Asked once more after this line is up, in case that push was quicker than it.
  await report(tag, "Approved: sending", "A notification follows when it's out.", url, false);
  const now = await results(approval.id);
  if (now && now.done) return outcome(tag, now.results, url);
  return undefined;
}

// A button on a push that isn't a send's approval (ASKS): a network request, a changeset, an item held back.
async function answerAsk(notification, yes) {
  const { url = "./", ask } = notification.data || {};
  const kind = ASKS[ask.kind];
  const tag = notification.tag || `${ask.kind}-${ask.id}`;
  if (yes && ask.accept !== "tap") return openApp(url);
  const answer = await post(...kind.call(encodeURIComponent(ask.id), yes));
  if (answer.outcome === "ok") {
    const [title, body, stay] = kind.done(yes, answer.data || {});
    return report(tag, title, body, url, !stay);
  }
  // decided in the app or on another device, or run out, since the push came
  if (answer.outcome === "refused" && (["not_found", "changeset"].includes(answer.code) || /already/.test(answer.reason))) {
    return report(tag, "No longer open", "It was decided or ran out before this. Nothing was changed.", url, true);
  }
  return notDone(tag, answer, url);
}

// A tap on the body (or on a platform without buttons, where event.action is empty or missing) opens
// the app at the notification's page, e.g. the approval it asks for.
self.addEventListener("notificationclick", (event) => {
  const notification = event.notification;
  const { url = "./", approval, ask } = notification.data || {};
  const action = event.action || "";
  notification.close();
  if ((approval || ask) && (action === "accept" || action === "decline")) {
    event.waitUntil((approval ? act : answerAsk)(notification, action === "accept"));
    return;
  }
  event.waitUntil(openApp(url));
});
