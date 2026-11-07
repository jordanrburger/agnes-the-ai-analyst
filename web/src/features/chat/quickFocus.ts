const QUICK_CARD = '[data-quick-card]'

const FOCUS_TARGET = '[data-quick-focus], [data-testid="question-root"]'

const ARMING_MS = 600

const fieldWithText = (element: Element | null) =>
  (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) &&
  element.value !== ''

const overlayOpen = () =>
  [...document.querySelectorAll('dialog[open], [aria-modal="true"], [role="menu"]')].some(
    (element) => element.getClientRects().length > 0,
  )

export const mayTakeFocus = () => !fieldWithText(document.activeElement) && !overlayOpen()

export const focusCard = (card: HTMLElement, arm = true) => {
  if (arm) card.dataset.quickArmsAt = String(performance.now() + ARMING_MS)
  const target = card.querySelector<HTMLElement>(FOCUS_TARGET) ?? card
  target.focus({ preventScroll: true })
}

export const cardArmed = (card: HTMLElement) =>
  Number(card.dataset.quickArmsAt ?? 0) <= performance.now()

export const handFocusOn = (from: HTMLElement, fallback: () => void) => {
  const next = [...document.querySelectorAll<HTMLElement>(QUICK_CARD)].find(
    (card) => !from.contains(card),
  )
  if (next) focusCard(next)
  else fallback()
}
