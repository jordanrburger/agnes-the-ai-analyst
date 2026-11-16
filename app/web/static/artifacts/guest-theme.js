(function () {
  var el = document.documentElement;
  var server = el.dataset.theme || 'blue';
  if (server === 'dark') return;
  var mq = window.matchMedia('(prefers-color-scheme: dark)');
  function apply() {
    if (mq.matches) {
      el.dataset.theme = 'dark';
      if (server === 'blue' || server === 'paper') el.dataset.themeVariant = server;
      else delete el.dataset.themeVariant;
    } else {
      el.dataset.theme = server;
      delete el.dataset.themeVariant;
    }
  }
  apply();
  if (mq.addEventListener) mq.addEventListener('change', apply);
})();
