import { useLayoutEffect, useRef, type RefObject } from 'react'

const NEAR_BOTTOM_PX = 80

export const useScrollAnchor = (
  ref: RefObject<HTMLElement | null>,
  firstSeq: number,
  lastSeq: number,
) => {
  const previous = useRef({ first: 0, last: 0, height: 0, stuck: true })

  useLayoutEffect(() => {
    const box = ref.current
    if (!box) return
    const before = previous.current
    if (before.first === 0 && lastSeq > 0) box.scrollTop = box.scrollHeight
    else if (firstSeq > 0 && firstSeq < before.first)
      box.scrollTop += box.scrollHeight - before.height
    else if (lastSeq > before.last && before.stuck) box.scrollTop = box.scrollHeight
    previous.current = {
      first: firstSeq,
      last: lastSeq,
      height: box.scrollHeight,
      stuck: box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_BOTTOM_PX,
    }
  }, [ref, firstSeq, lastSeq])

  return () => {
    const box = ref.current
    if (!box) return
    previous.current.stuck = box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_BOTTOM_PX
    previous.current.height = box.scrollHeight
  }
}
