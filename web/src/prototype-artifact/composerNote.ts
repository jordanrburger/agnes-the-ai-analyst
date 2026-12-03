const COMPOSERS =
  'textarea[aria-label="Message"], textarea[placeholder^="Ask" i], textarea[placeholder^="Reply" i]'
const LOCKED_NOTE =
  'In this prototype chat and agents cannot reply: they need a live server, so this box stays read-only.'

const explain = (root: ParentNode) => {
  for (const box of root.querySelectorAll<HTMLTextAreaElement>(COMPOSERS)) {
    const locked = box.disabled || box.readOnly || box.getAttribute('aria-disabled') === 'true'
    if (!locked) continue
    if (box.placeholder !== LOCKED_NOTE) box.placeholder = LOCKED_NOTE
    if (box.title !== LOCKED_NOTE) box.title = LOCKED_NOTE
  }
}

export const explainLockedComposers = (root: () => HTMLElement) => {
  const start = () => {
    explain(root())
    new MutationObserver(() => explain(root())).observe(root(), {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['disabled', 'readonly', 'aria-disabled', 'placeholder'],
    })
  }
  if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', start, { once: true })
  else start()
}
