(() => {
  if (window !== window.top) return;

  const SNAPSHOT_CHARS = 2000;
  const NAME_CHARS = 80;
  const WAIT_MS = 5000;
  const TICK_MS = 250;
  const ROLES = {
    a: "link",
    button: "button",
    select: "combobox",
    textarea: "textbox",
    h1: "heading",
    h2: "heading",
    h3: "heading",
    summary: "button",
    img: "img",
    nav: "navigation",
    main: "main",
    form: "form",
    label: "label",
    li: "listitem",
  };
  const INPUT_ROLES = {
    button: "button",
    submit: "button",
    reset: "button",
    checkbox: "checkbox",
    radio: "radio",
    search: "searchbox",
    range: "slider",
  };
  const SENSITIVE_AUTOCOMPLETE = /(^|\s)(current-password|new-password|one-time-code|cc-[a-z-]+)(\s|$)/i;
  const SENSITIVE_HINT = /pass(word|wd|code)|pwd|secret|otp|cvv|cvc|card.?number/i;
  const CLICKABLE = "a,button,input,select,textarea,summary,label,[role],[onclick],[tabindex]";

  let recording = false;
  let lastUrl = null;
  const sensitive = new WeakSet();

  function roleOf(el) {
    const explicit = el.getAttribute("role");
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === "input") return INPUT_ROLES[(el.type || "text").toLowerCase()] || "textbox";
    return ROLES[tag] || "";
  }

  function nameOf(el) {
    const tag = el.tagName.toLowerCase();
    let name = el.getAttribute("aria-label") || el.getAttribute("alt") || el.getAttribute("title") || "";
    if (!name && el.labels && el.labels.length) name = el.labels[0].textContent;
    if (!name && tag === "input" && ["button", "submit", "reset"].includes(el.type)) name = el.value;
    if (!name) name = el.getAttribute("placeholder") || "";
    if (!name && !["input", "textarea", "select"].includes(tag)) name = el.textContent || "";
    return name.replace(/\s+/g, " ").trim().slice(0, NAME_CHARS);
  }

  function isSensitive(el) {
    if (sensitive.has(el)) return true;
    if ((el.type || "").toLowerCase() === "password") return true;
    if (SENSITIVE_AUTOCOMPLETE.test(el.getAttribute("autocomplete") || "")) return true;
    return SENSITIVE_HINT.test([el.name, el.id, el.placeholder, el.getAttribute("aria-label")].filter(Boolean).join(" "));
  }

  function snapshot() {
    const lines = [];
    let size = 0;
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_ELEMENT);
    for (let node = walker.nextNode(); node && size < SNAPSHOT_CHARS; node = walker.nextNode()) {
      const role = roleOf(node);
      if (!role || node.hidden || node.getAttribute("aria-hidden") === "true") continue;
      const box = node.getBoundingClientRect();
      if (box.width < 1 || box.height < 1) continue;
      let depth = 0;
      for (let p = node.parentElement; p && depth < 6; p = p.parentElement) depth += roleOf(p) ? 1 : 0;
      const line = `${"  ".repeat(depth)}- ${role}${nameOf(node) ? ` "${nameOf(node)}"` : ""}`;
      lines.push(line);
      size += line.length + 1;
    }
    return lines.join("\n").slice(0, SNAPSHOT_CHARS);
  }

  function cssOf(el) {
    if (el.id && document.querySelectorAll(`#${CSS.escape(el.id)}`).length === 1) return `#${CSS.escape(el.id)}`;
    const parts = [];
    for (let node = el; node && node.nodeType === 1 && parts.length < 4; node = node.parentElement) {
      const tag = node.tagName.toLowerCase();
      if (node.id && document.querySelectorAll(`#${CSS.escape(node.id)}`).length === 1) {
        parts.unshift(`#${CSS.escape(node.id)}`);
        break;
      }
      const same = node.parentElement ? Array.from(node.parentElement.children).filter((c) => c.tagName === node.tagName) : [];
      parts.unshift(same.length > 1 ? `${tag}:nth-of-type(${same.indexOf(node) + 1})` : tag);
    }
    return parts.join(" > ");
  }

  function base(kind) {
    return { kind, url: location.href, title: document.title.slice(0, 120) };
  }

  function emit(step) {
    if (!recording) return;
    try {
      chrome.runtime.sendMessage({ type: "agnes-teach-step", step });
    } catch {}
  }

  function target(event) {
    const el = event.target instanceof Element ? event.target : null;
    return el ? el.closest(CLICKABLE) || el : null;
  }

  function describe(kind, el) {
    return {
      ...base(kind),
      snapshot: snapshot(),
      role: roleOf(el),
      name: nameOf(el),
      css: cssOf(el),
      aria: `${roleOf(el)}|${nameOf(el)}`,
    };
  }

  function noteNavigation() {
    if (location.href === lastUrl) return;
    lastUrl = location.href;
    emit({ ...base("navigate"), snapshot: snapshot() });
  }

  function onClick(event) {
    if (!recording || !event.isTrusted) return;
    const el = target(event);
    if (!el || isSensitive(el)) return;
    emit(describe("click", el));
  }

  function onFocus(event) {
    const el = event.target;
    if (el instanceof HTMLInputElement && isSensitive(el)) sensitive.add(el);
  }

  function onChange(event) {
    if (!recording || !event.isTrusted) return;
    const el = event.target;
    if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement)) return;
    if (isSensitive(el)) {
      emit(base("sign_in"));
      return;
    }
    if (el instanceof HTMLInputElement && ["checkbox", "radio", "file"].includes(el.type)) return;
    const text = el instanceof HTMLSelectElement ? el.selectedOptions[0]?.textContent || "" : el.value;
    emit({ ...describe("type", el), text });
  }

  function candidates(step) {
    const found = [];
    if (step.css) {
      try {
        found.push(...document.querySelectorAll(step.css));
      } catch {}
    }
    if (!found.length && step.aria) {
      const [role, ...rest] = step.aria.split("|");
      const name = rest.join("|");
      for (const el of document.querySelectorAll(CLICKABLE)) {
        if (roleOf(el) === role && nameOf(el) === name) found.push(el);
      }
    }
    return found;
  }

  async function locate(step) {
    const deadline = Date.now() + WAIT_MS;
    for (;;) {
      const el = candidates(step).find((c) => !isSensitive(c));
      if (el) return el;
      if (Date.now() > deadline) return null;
      await new Promise((resolve) => setTimeout(resolve, TICK_MS));
    }
  }

  function setValue(input, value) {
    input.focus();
    const proto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  async function perform(step) {
    if (location.origin !== step.origin) return { ok: false, error: "page_mismatch" };
    const el = await locate(step);
    if (!el) return { ok: false, error: "element_not_found" };
    el.scrollIntoView({ block: "center" });
    if (step.kind === "click") {
      el.click();
      return { ok: true };
    }
    if (step.kind === "type") {
      if (el instanceof HTMLSelectElement) {
        const option = Array.from(el.options).find((o) => o.textContent === step.text);
        if (!option) return { ok: false, error: "option_not_found" };
        el.value = option.value;
        el.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        setValue(el, step.text || "");
      }
      return { ok: true };
    }
    return { ok: false, error: "unknown_step" };
  }

  function setRecording(value) {
    recording = Boolean(value);
    lastUrl = null;
    if (recording) noteNavigation();
  }

  document.addEventListener("click", onClick, true);
  document.addEventListener("focusin", onFocus, true);
  document.addEventListener("input", onFocus, true);
  document.addEventListener("change", onChange, true);
  setInterval(() => {
    if (recording) noteNavigation();
  }, 1000);

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (sender.id !== chrome.runtime.id || sender.tab) return false;
    if (message?.type === "agnes-teach-state") setRecording(message.recording);
    else if (message?.type === "agnes-teach-do") {
      perform(message.step).then(sendResponse, () => sendResponse({ ok: false, error: "step_failed" }));
      return true;
    }
    return false;
  });

  try {
    chrome.runtime.sendMessage({ type: "agnes-teach-hello" }, (answer) => {
      if (chrome.runtime.lastError) return;
      setRecording(answer?.recording);
    });
  } catch {}
})();
