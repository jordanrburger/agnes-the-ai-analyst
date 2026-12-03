const STAGE_ID = 'agnes-prototype-stage'
const MODAL = 'data-prototype-modal'
const DIM = `[${MODAL}] { box-shadow: 0 0 0 100vmax var(--ds-scrim, rgba(0, 0, 0, 0.32)); }`

const nativeShowModal = HTMLDialogElement.prototype.showModal

const shelter = (dialog: HTMLDialogElement, stage: HTMLElement) => {
  const covered = [...stage.children].filter(
    (child): child is HTMLElement =>
      child instanceof HTMLElement && !child.contains(dialog) && !child.inert,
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

const BACKDROP_EVENTS = ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'] as const

const pressOnBackdrop = (dialog: HTMLDialogElement) => (event: Event) => {
  if (!(event instanceof MouseEvent) || event.target !== event.currentTarget) return
  const Kind = event instanceof PointerEvent ? PointerEvent : MouseEvent
  dialog.dispatchEvent(new Kind(event.type, event))
}

const showInStage = (dialog: HTMLDialogElement, stage: HTMLElement) => {
  dialog.show()
  dialog.setAttribute(MODAL, '')
  const release = shelter(dialog, stage)
  const escape = cancelOnEscape(dialog)
  const backdrop = pressOnBackdrop(dialog)
  dialog.addEventListener('keydown', escape)
  for (const type of BACKDROP_EVENTS) stage.addEventListener(type, backdrop)
  dialog.addEventListener(
    'close',
    () => {
      dialog.removeAttribute(MODAL)
      dialog.removeEventListener('keydown', escape)
      for (const type of BACKDROP_EVENTS) stage.removeEventListener(type, backdrop)
      release()
    },
    { once: true },
  )
}

export const keepDialogsInStage = () => {
  const style = document.createElement('style')
  style.textContent = DIM
  document.head.append(style)
  HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
    const stage = document.getElementById(STAGE_ID)
    if (!stage || !stage.contains(this)) return nativeShowModal.call(this)
    if (this.open) return
    showInStage(this, stage)
  }
}
