import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'

const STEPS = Array.from({ length: 21 }, (_, i) => i / 20)

export const useSeenTo = (rootRef: RefObject<HTMLElement | null>, lastSeq: number) => {
  const supported = typeof IntersectionObserver === 'function'
  const [seen, setSeen] = useState(0)
  const nodes = useRef(new Map<Element, number>())
  const observer = useRef<IntersectionObserver | null>(null)

  useEffect(() => {
    if (!supported) return
    const io = new IntersectionObserver(
      (entries) => {
        let top = 0
        for (const entry of entries) {
          if (!entry.isIntersecting) continue
          const reachedEnd = entry.intersectionRect.bottom >= entry.boundingClientRect.bottom - 2
          if (entry.intersectionRatio < 0.5 && !reachedEnd) continue
          top = Math.max(top, nodes.current.get(entry.target) ?? 0)
        }
        if (top > 0) setSeen((prev) => Math.max(prev, top))
      },
      { root: rootRef.current, threshold: STEPS },
    )
    observer.current = io
    for (const node of nodes.current.keys()) io.observe(node)
    return () => {
      io.disconnect()
      observer.current = null
    }
  }, [rootRef, supported])

  const callbacks = useRef(new Map<number, (node: HTMLElement | null) => void | (() => void)>())
  const register = useCallback((seq: number) => {
    const known = callbacks.current.get(seq)
    if (known) return known
    const callback = (node: HTMLElement | null) => {
      if (!node) return undefined
      nodes.current.set(node, seq)
      observer.current?.observe(node)
      return () => {
        nodes.current.delete(node)
        observer.current?.unobserve(node)
      }
    }
    callbacks.current.set(seq, callback)
    return callback
  }, [])

  return { seenTo: supported ? seen : lastSeq, register }
}
