import { useLayoutEffect } from 'react'

type Scroller = HTMLElement | Window

export function scrollerOf(element: HTMLElement): Scroller {
  for (let node = element.parentElement; node; node = node.parentElement) {
    const overflow = getComputedStyle(node).overflowY
    if ((overflow === 'auto' || overflow === 'scroll') && node.scrollHeight > node.clientHeight)
      return node
  }
  return window
}

function anchoringOff(scroller: Scroller): () => void {
  const boxes =
    scroller === window ? [document.documentElement, document.body] : [scroller as HTMLElement]
  const before = boxes.map((box) => box.style.getPropertyValue('overflow-anchor'))
  for (const box of boxes) box.style.setProperty('overflow-anchor', 'none')
  return () => {
    boxes.forEach((box, index) => {
      if (before[index]) box.style.setProperty('overflow-anchor', before[index])
      else box.style.removeProperty('overflow-anchor')
    })
  }
}

const positionOf = (scroller: Scroller): number =>
  scroller === window ? window.scrollY : (scroller as HTMLElement).scrollTop

export function useHoldBelow(above: HTMLElement | null): void {
  useLayoutEffect(() => {
    if (!above || typeof ResizeObserver === 'undefined') return
    let scroller = scrollerOf(above)
    let restore = anchoringOff(scroller)
    let height = above.getBoundingClientRect().height
    let at = positionOf(scroller)
    let own = false
    const note = () => {
      if (own) own = false
      else at = positionOf(scroller)
    }
    const watch = new ResizeObserver(() => {
      const next = above.getBoundingClientRect().height
      const grew = next - height
      height = next
      if (grew === 0) return
      const now = scrollerOf(above)
      if (now !== scroller) {
        restore()
        scroller = now
        restore = anchoringOff(scroller)
        at = positionOf(scroller)
      }
      const before = positionOf(scroller)
      const clamped = Math.max(0, at - before)
      const by = grew < 0 ? Math.min(0, grew + clamped) : grew
      if (by !== 0) scroller.scrollBy({ top: by, behavior: 'instant' })
      at = positionOf(scroller)
      own = at !== before
    })
    watch.observe(above)
    window.addEventListener('scroll', note, { capture: true, passive: true })
    return () => {
      watch.disconnect()
      window.removeEventListener('scroll', note, { capture: true })
      restore()
    }
  }, [above])
}
