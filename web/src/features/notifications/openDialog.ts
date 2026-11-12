const DIALOGS = '[role="dialog"], [role="alertdialog"], dialog'

function isShown(element: HTMLElement): boolean {
  if (element instanceof HTMLDialogElement && !element.open) return false
  if (element.dataset.state === 'closed') return false
  for (let node: HTMLElement | null = element; node; node = node.parentElement) {
    if (node.hidden || node.getAttribute('aria-hidden') === 'true') return false
    const style = getComputedStyle(node)
    if (style.display === 'none' || style.visibility === 'hidden') return false
  }
  return true
}

export function hasOpenDialog(root: ParentNode = document): boolean {
  return Array.from(root.querySelectorAll<HTMLElement>(DIALOGS)).some(isShown)
}
