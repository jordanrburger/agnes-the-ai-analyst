import { useEffect, type RefObject } from 'react'

const EPSILON = 1

export function markTableEdges(box: HTMLElement) {
  const hiddenLeft = box.scrollLeft > EPSILON
  const hiddenRight = box.scrollWidth - box.clientWidth - box.scrollLeft > EPSILON
  box.toggleAttribute('data-cue-left', hiddenLeft)
  box.toggleAttribute('data-cue-right', hiddenRight)
}

function scrollBoxes(root: HTMLElement): HTMLElement[] {
  const boxes = new Set<HTMLElement>()
  root.querySelectorAll('table').forEach((table) => {
    const box = table.parentElement
    if (box && box !== root) boxes.add(box)
  })
  return [...boxes]
}

export function useTableEdgeCue(
  ref: RefObject<HTMLElement | null>,
  content: unknown,
  enabled = true,
) {
  useEffect(() => {
    const root = ref.current
    if (!root || !enabled) return
    const boxes = scrollBoxes(root)
    if (!boxes.length) return
    const onScroll = (event: Event) => markTableEdges(event.currentTarget as HTMLElement)
    const resize =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver((entries) => {
            for (const entry of entries) markTableEdges(entry.target as HTMLElement)
          })
    for (const box of boxes) {
      box.setAttribute('data-table-cue', '')
      markTableEdges(box)
      box.addEventListener('scroll', onScroll, { passive: true })
      resize?.observe(box)
    }
    return () => {
      resize?.disconnect()
      for (const box of boxes) box.removeEventListener('scroll', onScroll)
    }
  }, [ref, content, enabled])
}
