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

  window.suggestedQuestionChips = { render: render, clear: clear };
})();
