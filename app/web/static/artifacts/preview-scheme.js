;(function () {
  var script = document.currentScript
  var scheme = script && script.getAttribute('data-scheme')
  if (scheme !== 'light' && scheme !== 'dark') return
  var feature = /\(\s*prefers-color-scheme\s*:\s*(light|dark)\s*\)/gi
  var always = '(min-width: 0px)'
  var never = '(max-width: 0px) and (min-width: 1px)'

  function pin(text) {
    return text.replace(feature, function (_, value) {
      return value.toLowerCase() === scheme ? always : never
    })
  }

  var nativeMatchMedia = window.matchMedia
  if (typeof nativeMatchMedia === 'function') {
    window.matchMedia = function (query) {
      return nativeMatchMedia.call(window, pin(String(query)))
    }
  }

  function pinList(list) {
    if (list && /prefers-color-scheme/i.test(list.mediaText)) list.mediaText = pin(list.mediaText)
  }

  function walk(rules) {
    if (!rules) return
    for (var i = 0; i < rules.length; i++) {
      var rule = rules[i]
      if (rule.media) pinList(rule.media)
      var inner
      try {
        inner = rule.cssRules
      } catch (e) {
        inner = null
      }
      walk(inner)
    }
  }

  function supportsScheme() {
    var root = document.documentElement
    var declared = ''
    try {
      declared = window.getComputedStyle(root).colorScheme || ''
    } catch (e) {
      declared = ''
    }
    var meta = document.querySelector('meta[name="color-scheme"]')
    if (meta) declared += ' ' + (meta.getAttribute('content') || '')
    return /\blight\b/.test(declared) && /\bdark\b/.test(declared)
  }

  function apply() {
    var sheets = document.styleSheets || []
    for (var i = 0; i < sheets.length; i++) {
      var sheet = sheets[i]
      pinList(sheet.media)
      var rules
      try {
        rules = sheet.cssRules
      } catch (e) {
        rules = null
      }
      walk(rules)
    }
    if (supportsScheme()) document.documentElement.style.colorScheme = scheme
  }

  apply()
  document.addEventListener('DOMContentLoaded', apply)
  window.addEventListener('load', apply)
  if (typeof MutationObserver === 'function') {
    new MutationObserver(function (changes) {
      for (var i = 0; i < changes.length; i++) {
        var added = changes[i].addedNodes
        for (var j = 0; j < added.length; j++) {
          var name = added[j].nodeName
          if (name === 'STYLE' || name === 'LINK') {
            if (name === 'LINK') added[j].addEventListener('load', apply)
            apply()
            return
          }
        }
      }
    }).observe(document.documentElement, { childList: true, subtree: true })
  }
})()
