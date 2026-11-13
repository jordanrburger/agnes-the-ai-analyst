const API = "/api/v1/computers/";
const NAV_WAIT_MS = 20000;
const FLUSH_MS = 1000;
const FLUSH_AT = 10;
const MAX_QUEUE = 400;
const HELLO_RETRIES = 6;
const STORE_KEY = "agnesStore";
const SNAPSHOT_KEY = "agnesLocalSnapshot";
const MAX_SNAPSHOT_BYTES = 400000;
const CAPTURE_BACKOFF_MS = [0, 2000, 5000, 10000, 20000, 40000];
const VISITED_KEY = "agnesVisited";
const MAX_VISITED = 200;
const MAX_CAPTURED_SITES = 100;
const STORE_SYNC_MS = 10000;
const STORE_WAIT_MS = 5000;
let teaching = false;
let teachQueue = [];
let flushTimer = null;
let sending = false;
let recordingKey = "";
const replayed = new Set();
const WAKE_ALARM = "agnes-logins-wake";
const RETRY_MS = 3000;
const LABEL_ORDER = ["username", "password"];
const handled = new Set();
let polling = false;
let storeSync = null;
let storeSyncedAt = 0;
let markReady;
const storeReady = new Promise((resolve) => {
  markReady = resolve;
});

class FillRefused extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

async function settings() {
  const response = await fetch(chrome.runtime.getURL("config.json"), { cache: "no-store" });
  const config = await response.json();
  if (!config.agnesUrl || !config.computerId || !config.token) throw new FillRefused("extension_not_configured");
  return config;
}

function endpoint(config, path) {
  return `${config.agnesUrl.replace(/\/+$/, "")}${API}${encodeURIComponent(config.computerId)}/logins/extension/${path}`;
}

function headers(config) {
  const result = { "Content-Type": "application/json", "X-Agnes-Computer-Token": config.token };
  if (config.profile) result["X-Agnes-Profile"] = config.profile;
  return result;
}

function httpsOrigin(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" ? parsed.origin : null;
  } catch {
    return null;
  }
}

async function fillTab(origin) {
  const matching = (tabs) => tabs.filter((tab) => httpsOrigin(tab.url) === origin);
  const active = matching(await chrome.tabs.query({ active: true }));
  if (active.length === 1) return active[0];
  const all = matching(await chrome.tabs.query({}));
  if (all.length === 1) return all[0];
  if (active.length === 0 && all.length === 0) throw new FillRefused("origin_mismatch");
  throw new FillRefused("tab_mismatch");
}

async function redeem(config, grant, pageOrigin) {
  let response;
  try {
    response = await fetch(endpoint(config, "redeem"), {
      method: "POST",
      headers: headers(config),
      body: JSON.stringify({ grant, page_origin: pageOrigin }),
      credentials: "omit",
      cache: "no-store",
    });
  } catch {
    throw new FillRefused("agnes_unreachable");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new FillRefused(body?.detail?.code || `redeem_http_${response.status}`);
  return body;
}

async function sendToFrame(tabId, frameId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message, { frameId });
  } catch {
    return null;
  }
}

async function fill(config, request) {
  const origin = httpsOrigin(request.origin);
  if (!origin) throw new FillRefused("origin_mismatch");
  const tab = await fillTab(origin);
  const frames = await chrome.webNavigation.getAllFrames({ tabId: tab.id });
  const released = await redeem(config, request.grant, httpsOrigin(tab.url));
  const values = { username: released.username, password: released.password };
  const filled = new Map();
  const refused = [];
  try {
    for (const frame of frames) {
      if (httpsOrigin(frame.url) !== released.origin) continue;
      const answer = await sendToFrame(tab.id, frame.frameId, {
        type: "agnes-logins-fill",
        nonce: released.nonce,
        values,
        origin: released.origin,
      });
      for (const label of answer?.filled || []) if (!filled.has(label)) filled.set(label, frame.frameId);
      for (const item of answer?.refused || []) refused.push(item);
    }
  } finally {
    values.username = values.password = null;
    released.username = released.password = null;
  }
  const done = LABEL_ORDER.filter((label) => filled.has(label));
  const refusedPassword = refused.find((item) => item.label === "password");
  if (refusedPassword && !filled.has("password")) throw new FillRefused(refusedPassword.code);
  if (!done.length) throw new FillRefused(refused[0]?.code || "no_login_fields");
  return done;
}

async function report(config, nonce, filled, error) {
  try {
    await fetch(endpoint(config, "result"), {
      method: "POST",
      headers: headers(config),
      body: JSON.stringify({ nonce, filled, error }),
      credentials: "omit",
      cache: "no-store",
    });
  } catch {}
}

async function handle(config, request) {
  try {
    const filled = await fill(config, request);
    await report(config, request.nonce, filled, null);
  } catch (error) {
    await report(config, request.nonce, [], error instanceof FillRefused ? error.code : "extension_error");
  }
}

async function pollOnce(config) {
  const response = await fetch(endpoint(config, "poll"), {
    method: "GET",
    headers: headers(config),
    credentials: "omit",
    cache: "no-store",
  });
  if (!response.ok) throw new FillRefused(`poll_http_${response.status}`);
  const request = await response.json();
  if (request?.grant && request?.nonce && !handled.has(request.nonce)) {
    handled.add(request.nonce);
    if (handled.size > 50) handled.delete(handled.values().next().value);
    await handle(config, request);
  }
}

function storeEndpoint(config, path) {
  return `${config.agnesUrl.replace(/\/+$/, "")}${API}${encodeURIComponent(config.computerId)}/login-store/${path}`;
}

async function injectCookies(sites) {
  for (const site of sites || []) {
    for (const cookie of site.cookies || []) {
      const host = String(cookie.domain || "").replace(/^\./, "") || new URL(site.origin).hostname;
      const path = cookie.path || "/";
      const details = {
        url: `https://${host}${path}`,
        name: cookie.name,
        value: cookie.value,
        path,
        secure: Boolean(cookie.secure),
        httpOnly: Boolean(cookie.httpOnly),
      };
      if (!cookie.hostOnly && cookie.domain) details.domain = cookie.domain;
      if (cookie.sameSite) details.sameSite = cookie.sameSite;
      if (cookie.expirationDate) details.expirationDate = cookie.expirationDate;
      try {
        await chrome.cookies.set(details);
      } catch {}
    }
  }
}

function syncStore(config) {
  if (storeSync) return storeSync;
  storeSyncedAt = Date.now();
  storeSync = (async () => {
    try {
      const have = (await chrome.storage.session.get(STORE_KEY))[STORE_KEY];
      const since = encodeURIComponent(have?.capturedAt || "");
      const response = await fetch(`${storeEndpoint(config, "extension/values")}?since=${since}`, {
        method: "GET",
        headers: headers(config),
        credentials: "omit",
        cache: "no-store",
      });
      if (!response.ok) return;
      const body = await response.json();
      if (body.unchanged) return;
      await injectCookies(body.sites);
      const local = {};
      for (const site of body.sites || []) local[site.origin] = site.local || {};
      await chrome.storage.session.set({ [STORE_KEY]: { capturedAt: body.captured_at || "", local } });
    } catch {
    } finally {
      storeSync = null;
      markReady();
    }
  })();
  return storeSync;
}

async function wakeStore() {
  if (Date.now() - storeSyncedAt < STORE_SYNC_MS) return;
  try {
    const config = await settings();
    if (config.store && config.role === "agent") await syncStore(config);
  } catch {}
}

async function localFor(origin) {
  try {
    const config = await settings();
    if (!config.store || config.role !== "agent") return {};
    await Promise.race([storeReady, new Promise((resolve) => setTimeout(resolve, STORE_WAIT_MS))]);
    const have = (await chrome.storage.session.get(STORE_KEY))[STORE_KEY];
    return have?.local?.[httpsOrigin(origin)] || {};
  } catch {
    return {};
  }
}

function cookieScopes(host) {
  const labels = host.split(".");
  const scopes = [];
  for (let index = 0; index <= labels.length - 2; index += 1) scopes.push(labels.slice(index).join("."));
  return scopes;
}

function cookieAppliesTo(cookie, host) {
  const domain = String(cookie.domain || "").replace(/^\./, "");
  return cookie.hostOnly ? domain === host : host === domain || host.endsWith(`.${domain}`);
}

async function cookiesFor(origin) {
  const host = new URL(origin).hostname;
  const found = new Map();
  for (const scope of cookieScopes(host)) {
    for (const cookie of await chrome.cookies.getAll({ domain: scope })) {
      if (!cookieAppliesTo(cookie, host)) continue;
      found.set(`${cookie.name}|${cookie.domain}|${cookie.path}|${cookie.storeId}`, cookie);
    }
  }
  return [...found.values()];
}

async function rememberLocal(origin, local) {
  const have = (await chrome.storage.session.get(SNAPSHOT_KEY))[SNAPSHOT_KEY] || {};
  delete have[origin];
  have[origin] = local;
  let origins = Object.keys(have);
  while (origins.length > MAX_VISITED || JSON.stringify(have).length > MAX_SNAPSHOT_BYTES) {
    delete have[origins.shift()];
    if (!origins.length) break;
  }
  await chrome.storage.session.set({ [SNAPSHOT_KEY]: have });
}

async function capture(config, nonce) {
  const visited = (await chrome.storage.local.get(VISITED_KEY))[VISITED_KEY] || [];
  const remembered = (await chrome.storage.session.get(SNAPSHOT_KEY))[SNAPSHOT_KEY] || {};
  const locals = new Map();
  for (const tab of await chrome.tabs.query({})) {
    const origin = httpsOrigin(tab.url);
    if (!origin || locals.has(origin)) continue;
    try {
      const answer = await chrome.tabs.sendMessage(tab.id, { type: "agnes-store-dump" }, { frameId: 0 });
      if (answer?.local) locals.set(origin, answer.local);
    } catch {}
  }
  const sites = [];
  for (const origin of new Set([...visited, ...locals.keys(), ...Object.keys(remembered)])) {
    const cookies = await cookiesFor(origin);
    sites.push({
      origin,
      cookies: cookies.map((cookie) => ({
        name: cookie.name,
        value: cookie.value,
        domain: cookie.domain,
        path: cookie.path,
        secure: cookie.secure,
        httpOnly: cookie.httpOnly,
        sameSite: cookie.sameSite,
        hostOnly: cookie.hostOnly,
        expirationDate: cookie.expirationDate,
      })),
      local: locals.get(origin) || remembered[origin] || {},
    });
  }
  const response = await fetch(storeEndpoint(config, "capture"), {
    method: "POST",
    headers: headers(config),
    body: JSON.stringify({ nonce, sites: sites.slice(0, MAX_CAPTURED_SITES) }),
    credentials: "omit",
    cache: "no-store",
  });
  if (!response.ok) throw new Error(`capture_http_${response.status}`);
}

async function captureWithRetry(config, nonce) {
  for (const wait of CAPTURE_BACKOFF_MS) {
    try {
      await capture(config, nonce);
      return;
    } catch {
      await new Promise((resolve) => setTimeout(resolve, wait));
    }
  }
}

async function captureLoop(config) {
  for (;;) {
    try {
      const response = await fetch(storeEndpoint(config, "extension/poll"), {
        method: "GET",
        headers: headers(config),
        credentials: "omit",
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`store_poll_http_${response.status}`);
      const state = await response.json();
      if (state.capture && state.nonce) await captureWithRetry(config, state.nonce);
    } catch {
      await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
    }
  }
}

function startStore(config) {
  if (config.role === "owner") captureLoop(config);
  else if (config.role === "agent") {
    captureLoop(config);
    syncStore(config);
  }
  else markReady();
}

async function pollLoop() {
  if (polling) return;
  polling = true;
  try {
    const config = await settings();
    if (config.teach) teachLoop(config);
    if (config.store) startStore(config);
    else markReady();
    if (!config.logins) return;
    for (;;) {
      try {
        await pollOnce(config);
      } catch {
        await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
      }
    }
  } catch {
    polling = false;
  }
}

function teachEndpoint(config, path) {
  return `${config.agnesUrl.replace(/\/+$/, "")}${API}${encodeURIComponent(config.computerId)}/teach/extension/${path}`;
}

async function broadcastTeach() {
  const tabs = await chrome.tabs.query({});
  for (const tab of tabs) {
    chrome.tabs.sendMessage(tab.id, { type: "agnes-teach-state", recording: teaching }).catch(() => {});
  }
}

function setTeaching(value) {
  if (teaching === value) return;
  teaching = value;
  if (!value) {
    teachQueue = [];
    recordingKey = "";
    chrome.storage.session.remove("recordingKey").catch(() => {});
  }
  broadcastTeach();
}

async function flushSteps(config) {
  clearTimeout(flushTimer);
  flushTimer = null;
  if (sending || !teachQueue.length) return;
  sending = true;
  const batch = teachQueue.splice(0, 50);
  try {
    const response = await fetch(teachEndpoint(config, "steps"), {
      method: "POST",
      headers: { ...headers(config), "X-Agnes-Recording-Key": recordingKey },
      body: JSON.stringify({ steps: batch }),
      credentials: "omit",
      cache: "no-store",
    });
    if (response.status === 403 || response.status === 409) setTeaching(false);
    else if (!response.ok) throw new Error(`steps_http_${response.status}`);
    else if (!(await response.json()).recording) setTeaching(false);
  } catch {
    teachQueue = batch.concat(teachQueue).slice(0, MAX_QUEUE);
  } finally {
    sending = false;
  }
  if (teachQueue.length) flushTimer = setTimeout(() => flushSteps(config), FLUSH_MS);
}

function queueStep(config, step) {
  if (!teaching) return;
  teachQueue.push(step);
  if (teachQueue.length >= FLUSH_AT) flushSteps(config);
  else if (!flushTimer) flushTimer = setTimeout(() => flushSteps(config), FLUSH_MS);
}

async function replayTab() {
  const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (active) return active;
  const [any] = await chrome.tabs.query({});
  return any || chrome.tabs.create({ url: "about:blank" });
}

function loaded(tabId) {
  return new Promise((resolve) => {
    const done = (ok) => {
      chrome.tabs.onUpdated.removeListener(listener);
      clearTimeout(timer);
      resolve(ok);
    };
    const listener = (id, info) => {
      if (id === tabId && info.status === "complete") done(true);
    };
    const timer = setTimeout(() => done(false), NAV_WAIT_MS);
    chrome.tabs.onUpdated.addListener(listener);
  });
}

async function replayStep(step) {
  const tab = await replayTab();
  if (step.kind === "navigate") {
    const wait = loaded(tab.id);
    await chrome.tabs.update(tab.id, { url: step.url });
    if (!(await wait)) return "navigation_failed";
    const after = await chrome.tabs.get(tab.id);
    return new URL(after.url).origin === new URL(step.url).origin ? null : "page_mismatch";
  }
  for (let attempt = 0; attempt < HELLO_RETRIES; attempt += 1) {
    try {
      const answer = await chrome.tabs.sendMessage(tab.id, { type: "agnes-teach-do", step });
      return answer?.ok ? null : answer?.error || "step_failed";
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }
  return "no_recorder_in_page";
}

async function handleReplay(config, command) {
  const id = `${command.recording_id}:${command.nonce}:${command.index}`;
  if (replayed.has(id)) return;
  replayed.add(id);
  if (replayed.size > 400) replayed.delete(replayed.values().next().value);
  let error = null;
  try {
    error = await replayStep(command.step);
  } catch {
    error = "extension_error";
  }
  try {
    await fetch(teachEndpoint(config, "result"), {
      method: "POST",
      headers: headers(config),
      body: JSON.stringify({
        recording_id: command.recording_id,
        nonce: command.nonce,
        index: command.index,
        ok: !error,
        error,
      }),
      credentials: "omit",
      cache: "no-store",
    });
  } catch {}
}

async function teachLoop(config) {
  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (sender.id !== chrome.runtime.id) return false;
    if (message?.type === "agnes-teach-hello") sendResponse({ recording: teaching });
    else if (message?.type === "agnes-teach-step" && message.step) queueStep(config, message.step);
    return false;
  });
  recordingKey = (await chrome.storage.session.get("recordingKey").catch(() => ({}))).recordingKey || "";
  for (;;) {
    try {
      const response = await fetch(`${teachEndpoint(config, "poll")}?recording=${teaching ? "true" : "false"}`, {
        method: "GET",
        headers: headers(config),
        credentials: "omit",
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`teach_poll_http_${response.status}`);
      const state = await response.json();
      if (state.recording_key) {
        recordingKey = state.recording_key;
        chrome.storage.session.set({ recordingKey }).catch(() => {});
      }
      if (state.recording !== teaching) {
        setTeaching(Boolean(state.recording));
      }
      if (state.command) await handleReplay(config, state.command);
    } catch {
      await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
    }
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (message?.type === "agnes-store-snapshot") {
    settings()
      .then((config) => {
        if (config.store && config.role === "owner" && message.origin === httpsOrigin(message.origin)) {
          return rememberLocal(message.origin, message.local || {});
        }
      })
      .catch(() => {});
    return false;
  }
  if (message?.type !== "agnes-store-local") return false;
  localFor(message.origin).then((items) => sendResponse({ items }));
  return true;
});

chrome.webNavigation.onCompleted.addListener(async (details) => {
  if (details.frameId !== 0) return;
  const origin = httpsOrigin(details.url);
  if (!origin) return;
  try {
    const config = await settings();
    if (!config.store || config.role !== "owner") return;
    const visited = (await chrome.storage.local.get(VISITED_KEY))[VISITED_KEY] || [];
    if (visited.includes(origin)) return;
    visited.push(origin);
    await chrome.storage.local.set({ [VISITED_KEY]: visited.slice(-MAX_VISITED) });
  } catch {}
});

chrome.webNavigation.onBeforeNavigate.addListener((details) => {
  if (details.frameId === 0) wakeStore();
});

function start() {
  chrome.alarms.create(WAKE_ALARM, { periodInMinutes: 0.5 });
  pollLoop();
}

chrome.runtime.onInstalled.addListener(start);
chrome.runtime.onStartup.addListener(start);
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name !== WAKE_ALARM) return;
  pollLoop();
  wakeStore();
});
pollLoop();
