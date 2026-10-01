(function () {
  "use strict";

  var caret = document.getElementById("pd-copy-caret");
  var menu = document.getElementById("pd-copy-menu");
  if (!caret || !menu) return;

  function items() {
    return Array.prototype.slice.call(menu.querySelectorAll("[role=menuitem]"));
  }

  function isOpen() {
    return !menu.hidden;
  }

  function close(returnFocus) {
    if (!isOpen()) return;
    menu.hidden = true;
    caret.setAttribute("aria-expanded", "false");
    if (returnFocus) caret.focus();
  }

  function open() {
    menu.hidden = false;
    caret.setAttribute("aria-expanded", "true");
    var first = items()[0];
    if (first) first.focus();
  }

  caret.addEventListener("click", function () {
    if (isOpen()) close(false);
    else open();
  });

  menu.addEventListener("click", function () {
    close(true);
  });

  menu.addEventListener("keydown", function (evt) {
    var list = items();
    var at = list.indexOf(document.activeElement);
    if (evt.key === "ArrowDown") {
      evt.preventDefault();
      list[(at + 1) % list.length].focus();
    } else if (evt.key === "ArrowUp") {
      evt.preventDefault();
      list[(at - 1 + list.length) % list.length].focus();
    } else if (evt.key === "Home") {
      evt.preventDefault();
      list[0].focus();
    } else if (evt.key === "End") {
      evt.preventDefault();
      list[list.length - 1].focus();
    } else if (evt.key === "Escape") {
      evt.preventDefault();
      close(true);
    } else if (evt.key === "Tab") {
      close(false);
    }
  });

  caret.addEventListener("keydown", function (evt) {
    if (evt.key === "ArrowDown" && !isOpen()) {
      evt.preventDefault();
      open();
    }
  });

  document.addEventListener("click", function (evt) {
    if (!isOpen()) return;
    if (evt.target === caret || caret.contains(evt.target) || menu.contains(evt.target)) return;
    close(false);
  });
})();
