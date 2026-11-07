const QUICK_CARD = '[data-quick-card]'

const QUESTION_ROOT = '[data-testid="question-root"]'

const fieldWithText = (element: Element | null) =>
  (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) &&
  element.value !== ''

const overlayOpen = () =>
  [...document.querySelectorAll('dialog[open], [aria-modal="true"], [role="menu"]')].some(
    (element) => element.getClientRects().length > 0,
  )

export const mayTakeFocus = () => !fieldWithText(document.activeElement) && !overlayOpen()

export const focusCard = (card: HTMLElement) =>
  (card.querySelector<HTMLElement>(QUESTION_ROOT) ?? card).focus({ preventScroll: true })

export const handFocusOn = (from: HTMLElement, fallback: () => void) => {
  const next = [...document.querySelectorAll<HTMLElement>(QUICK_CARD)].find(
    (card) => !from.contains(card),
  )
  if (next) focusCard(next)
  else fallback()
}
