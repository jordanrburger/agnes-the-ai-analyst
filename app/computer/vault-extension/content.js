(() => {
  const TEXT_TYPES = new Set(["text", "email", "tel", ""]);
  const USERNAME_HINT = /user|login|email|account|identifier/i;
  const MIN_FIELD_PX = 4;

  function visible(input) {
    if (input.type === "hidden" || input.disabled || input.readOnly) return false;
    const style = getComputedStyle(input);
    if (style.visibility !== "visible" || style.display === "none" || Number(style.opacity) < 0.1) return false;
    if (parseFloat(style.width) < MIN_FIELD_PX || parseFloat(style.height) < MIN_FIELD_PX) return false;
    const box = input.getBoundingClientRect();
    if (box.width < MIN_FIELD_PX || box.height < MIN_FIELD_PX) return false;
    const clip = style.clipPath && style.clipPath !== "none" ? style.clipPath : style.clip;
    return !/inset\(50%|rect\(0(px)?,? ?0(px)?,? ?0(px)?,? ?0(px)?\)/.test(clip || "");
  }

  function formTarget(input, origin) {
    const form = input.form;
    if (!form || !form.hasAttribute("action")) return true;
    let target;
    try {
      target = new URL(form.action, location.href);
    } catch {
      return false;
    }
    if (target.protocol === "javascript:") return true;
    return target.protocol === "https:" && target.origin === origin;
  }

  function hints(input) {
    return [input.name, input.id, input.placeholder, input.getAttribute("aria-label")].filter(Boolean).join(" ");
  }

  function detect() {
    const inputs = Array.from(document.querySelectorAll("input")).filter(visible);
    const password =
      inputs.find((i) => i.type === "password" && i.autocomplete !== "new-password") ||
      inputs.find((i) => i.type === "password");
    const texts = inputs.filter((i) => TEXT_TYPES.has(i.type));
    let username =
      texts.find((i) => /\b(username|email)\b/.test(i.autocomplete || "")) ||
      texts.find((i) => i.type === "email") ||
      texts.find((i) => USERNAME_HINT.test(hints(i)));
    if (!username && password) {
      const before = texts.filter((i) => i.compareDocumentPosition(password) & Node.DOCUMENT_POSITION_FOLLOWING);
      username = before[before.length - 1];
    }
    if (!username && !password && texts.length === 1) username = texts[0];
    const found = { username, password };
    return Object.fromEntries(Object.entries(found).filter(([, el]) => el));
  }

  function setValue(input, value) {
    input.focus();
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function guardPassword(input) {
    const observer = new MutationObserver(() => {
      if (input.type === "password") return;
      observer.disconnect();
      setValue(input, "");
    });
    observer.observe(input, { attributes: true, attributeFilter: ["type"] });
  }

  function fillHere(message) {
    if (location.origin !== message.origin) return { filled: [], refused: [{ code: "origin_mismatch" }] };
    const filled = [];
    const refused = [];
    for (const [label, input] of Object.entries(detect())) {
      const value = message.values?.[label];
      if (!value) continue;
      let code = null;
      if (label === "password" && input.type !== "password") code = "not_a_password_field";
      else if (!formTarget(input, message.origin)) code = "form_posts_elsewhere";
      if (code) {
        refused.push({ label, code });
        continue;
      }
      setValue(input, value);
      if (label === "password") guardPassword(input);
      filled.push(label);
    }
    return { filled, refused };
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (sender.id !== chrome.runtime.id || sender.tab) return false;
    if (message?.type === "agnes-logins-fill") sendResponse(fillHere(message));
    return false;
  });
})();
