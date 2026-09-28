/* Suggested questions — the one-click chips an artifact's Editor writes for
 * readers (issue #2983), shared by the Ask Agnes page (js/artifact_ask.js)
 * and the web chat's Discuss conversation (js/chat.js).
 *
 *   window.AgnesSuggestedQuestions.render(container, questions, onPick) -> n
 *   window.AgnesSuggestedQuestions.clear(container)
 *
 * `render` fills `container` with one <button> per question and un-hides it;
 * with nothing to show it empties and hides the container instead (and
 * returns 0), so a caller never has to special-case the empty list. Clicking
 * a chip calls `onPick(text)` — the page owns what "pick" means (both
 * pages put it in the composer for the reader to send; a click never sends).
 * The chips are meant for an EMPTY conversation: the page clears them once
 * the first message exists.
 *
 * The text is author-written and untrusted: every chip is built with
 * createElement + textContent, never innerHTML. Classic script, no module,
 * no dependencies — it must load on the Ask page (a strict CSP, no inline
 * script) and on the chat page alike. Styles: css/suggested_questions.css.
 */
(function () {
  "use strict";

  function usable(questions) {
    if (!Array.isArray(questions)) return [];
    return questions.filter(function (q) { return typeof q === "string" && q.trim() !== ""; });
  }

  function clear(container) {
    if (!container) return;
    container.replaceChildren();
    container.hidden = true;
  }

  function render(container, questions, onPick) {
    if (!container) return 0;
    var list = usable(questions);
    if (!list.length) { clear(container); return 0; }
    container.replaceChildren();
    list.forEach(function (question) {
      var chip = document.createElement("button");
      chip.type = "button";
      chip.className = "sq-chip";
      chip.textContent = question;
      chip.addEventListener("click", function () {
        if (typeof onPick === "function") onPick(question);
      });
      container.appendChild(chip);
    });
    container.hidden = false;
    return list.length;
  }

  window.AgnesSuggestedQuestions = { render: render, clear: clear };
})();
