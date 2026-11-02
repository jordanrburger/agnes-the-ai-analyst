import { useLayoutEffect, type RefObject } from 'react'

const slots = new Set<HTMLElement>()
let footer: Element | null = null

function depth(node: Node): number {
  let count = 0
  for (let at: Node | null = node; at; at = at.parentNode) count += 1
  return count
}

function innermost(): HTMLElement | undefined {
  return [...slots]
    .filter((slot) => slot.isConnected)
    .reduce<HTMLElement | undefined>(
      (best, slot) => (best && depth(best) >= depth(slot) ? best : slot),
      undefined,
    )
}

function placeFooter() {
  footer ??= document.querySelector('footer.site-footer:not(.rail-help-foot)')
  if (!footer) return
  const slot = innermost()
  if (slot) {
    if (footer.parentElement !== slot) slot.appendChild(footer)
    return
  }
  const main = document
    .getElementById('agnes-spa')
    ?.closest('.container')
    ?.querySelector(':scope > main')
  if (main && main.nextElementSibling !== footer) main.after(footer)
}

export function useFooterSlot(ref: RefObject<HTMLElement | null>) {
  useLayoutEffect(() => {
    const slot = ref.current
    if (!slot) return
    slots.add(slot)
    placeFooter()
    return () => {
      slots.delete(slot)
      placeFooter()
    }
  }, [ref])
}
