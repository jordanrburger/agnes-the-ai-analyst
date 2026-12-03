const COMPOSERS =
  'textarea[aria-label="Message"], textarea[placeholder^="Ask" i], textarea[placeholder^="Reply" i], textarea[data-prototype-composer]'
const LOCKED_NOTE =
  'In this prototype chat and agents cannot reply: they need a live server, so this box stays read-only.'
const OPEN_NOTE =
  'Try typing: in this prototype a message is not sent, and chat and agents cannot reply.'

const explain = (root: ParentNode) => {
  for (const box of root.querySelectorAll<HTMLTextAreaElement>(COMPOSERS)) {
    const locked = box.disabled || box.readOnly || box.getAttribute('aria-disabled') === 'true'
    const note = locked ? LOCKED_NOTE : OPEN_NOTE
    box.dataset.prototypeComposer = ''
    if (box.placeholder !== note) box.placeholder = note
    if (box.title !== note) box.title = note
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
