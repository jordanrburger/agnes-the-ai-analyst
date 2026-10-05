(function () {
  "use strict";

  function init(split) {
    var caret = split.querySelector(".pd-split__caret");
    var menu = split.querySelector(".pd-split__menu");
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

    function place() {
      var box = split.getBoundingClientRect();
      var below = box.bottom + 4;
      var top = below + menu.offsetHeight > window.innerHeight ? box.top - 4 - menu.offsetHeight : below;
      menu.style.top = Math.max(8, top) + "px";
      menu.style.left = Math.max(8, box.right - menu.offsetWidth) + "px";
    }

    function open() {
      menu.hidden = false;
      place();
      caret.setAttribute("aria-expanded", "true");
      var first = items()[0];
      if (first) first.focus({ preventScroll: true });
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

    window.addEventListener("resize", function () {
      close(false);
    });
    window.addEventListener("scroll", function () {
      close(false);
    }, true);

    document.addEventListener("click", function (evt) {
      if (!isOpen()) return;
      if (evt.target === caret || caret.contains(evt.target) || menu.contains(evt.target)) return;
      close(false);
    });
  }

  document.querySelectorAll(".pd-split").forEach(init);
})();
