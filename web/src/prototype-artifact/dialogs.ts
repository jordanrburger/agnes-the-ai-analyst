const STAGE_ID = 'agnes-prototype-stage'
const MODAL = 'data-prototype-modal'
const BACKDROP = 'agnes-prototype-backdrop'
const LAYER = 2147482000
const STYLE = `
[${MODAL}] { position: fixed; inset-block: 0; z-index: ${LAYER}; }
.${BACKDROP} { position: fixed; inset: 0; z-index: ${LAYER - 1}; background: color-mix(in srgb, black 32%, transparent); backdrop-filter: blur(4px); }
`
const BACKDROP_EVENTS = ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'] as const

const nativeShowModal = HTMLDialogElement.prototype.showModal
const nativeClose = HTMLDialogElement.prototype.close
const releases = new WeakMap<HTMLDialogElement, () => void>()

const settle = (dialog: HTMLDialogElement) => {
  releases.get(dialog)?.()
  releases.delete(dialog)
}

const shelter = (dialog: HTMLDialogElement, stage: HTMLElement, backdrop: HTMLElement) => {
  const covered = [...stage.children].filter(
    (child): child is HTMLElement =>
      child instanceof HTMLElement && child !== backdrop && !child.contains(dialog) && !child.inert,
  )
  for (const child of covered) child.inert = true
  return () => {
    for (const child of covered) child.inert = false
  }
}

const cancelOnEscape = (dialog: HTMLDialogElement) => (event: KeyboardEvent) => {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  event.preventDefault()
  if (dialog.dispatchEvent(new Event('cancel', { cancelable: true }))) dialog.close()
}

const forwardToDialog = (dialog: HTMLDialogElement) => (event: Event) => {
  if (!(event instanceof MouseEvent)) return
  const Kind = event instanceof PointerEvent ? PointerEvent : MouseEvent
  dialog.dispatchEvent(new Kind(event.type, event))
}

const showInStage = (dialog: HTMLDialogElement, stage: HTMLElement) => {
  const backdrop = document.createElement('div')
  backdrop.className = BACKDROP
  stage.append(backdrop)
  dialog.show()
  dialog.setAttribute(MODAL, '')
  const release = shelter(dialog, stage, backdrop)
  const escape = cancelOnEscape(dialog)
  const forward = forwardToDialog(dialog)
  dialog.addEventListener('keydown', escape)
  for (const type of BACKDROP_EVENTS) backdrop.addEventListener(type, forward)
  releases.set(dialog, () => {
    dialog.removeAttribute(MODAL)
    dialog.removeEventListener('keydown', escape)
    backdrop.remove()
    release()
  })
}

export const keepDialogsInStage = () => {
  const style = document.createElement('style')
  style.textContent = STYLE
  document.head.append(style)
  HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
    const stage = document.getElementById(STAGE_ID)
    if (!stage || !stage.contains(this)) return nativeShowModal.call(this)
    if (this.open) return
    showInStage(this, stage)
  }
  HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement, value?: string) {
    settle(this)
    nativeClose.call(this, value)
  }
}
