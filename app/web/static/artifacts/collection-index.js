(function () {
  "use strict";

  var input = document.getElementById("pubindex-query");
  if (!input) return;
  var empty = document.querySelector("[data-index-empty]");
  var groups = document.querySelectorAll("[data-index-group]");
  var clear = document.querySelector("[data-index-clear]");

  function normalize(value) {
    return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  function filter() {
    var terms = normalize(input.value).trim().split(/\s+/).filter(Boolean);
    var visible = 0;
    groups.forEach(function (group) {
      var groupVisible = 0;
      group.querySelectorAll("[data-index-item]").forEach(function (item) {
        var text = normalize(item.textContent);
        item.hidden = !terms.every(function (term) { return text.indexOf(term) !== -1; });
        if (!item.hidden) groupVisible += 1;
      });
      group.hidden = groupVisible === 0;
      visible += groupVisible;
    });
    empty.hidden = visible !== 0;
  }

  input.addEventListener("input", filter);
  clear.addEventListener("click", function () {
    input.value = "";
    filter();
    input.focus();
  });
})();
