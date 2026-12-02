import { useLayoutEffect, useRef, type RefObject } from 'react'

const MOVE_MS = 420
const ENTER_MS = 320
const ENTER_DELAY_MS = 120
const STAGGER_MS = 22
const EASE = 'cubic-bezier(0.2, 0.8, 0.2, 1)'

type Rects = Map<string, DOMRect>

function measure(stage: HTMLElement): Rects {
  const origin = stage.getBoundingClientRect()
  const rects: Rects = new Map()
  stage.querySelectorAll<HTMLElement>('[data-team-id]').forEach((element) => {
    const rect = element.getBoundingClientRect()
    rects.set(
      element.dataset.teamId ?? '',
      new DOMRect(rect.left - origin.left, rect.top - origin.top, rect.width, rect.height),
    )
  })
  return rects
}

const calm = (): boolean => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true

export function useTeamGlide(stageRef: RefObject<HTMLElement | null>, key: string): void {
  const before = useRef<Rects | null>(null)
  useLayoutEffect(() => {
    const stage = stageRef.current
    if (!stage) return
    const now = measure(stage)
    const was = before.current
    before.current = now
    if (!was || calm() || typeof stage.animate !== 'function') return
    let entering = 0
    stage.querySelectorAll<HTMLElement>('[data-team-id]').forEach((element) => {
      const id = element.dataset.teamId ?? ''
      const from = was.get(id)
      const to = now.get(id)
      if (!to || to.width === 0 || to.height === 0) return
      if (from) {
        const dx = from.left - to.left
        const dy = from.top - to.top
        const sx = from.width / to.width
        const sy = from.height / to.height
        if (Math.abs(dx) < 1 && Math.abs(dy) < 1 && Math.abs(sx - 1) < 0.01) return
        element.animate(
          [
            {
              transformOrigin: 'top left',
              transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`,
            },
            { transformOrigin: 'top left', transform: 'none' },
          ],
          { duration: MOVE_MS, easing: EASE },
        )
        return
      }
      element.animate(
        [
          { opacity: 0, transform: 'translateY(10px) scale(0.97)' },
          { opacity: 1, transform: 'none' },
        ],
        {
          duration: ENTER_MS,
          delay: ENTER_DELAY_MS + entering * STAGGER_MS,
          easing: EASE,
          fill: 'backwards',
        },
      )
      entering += 1
    })
  }, [stageRef, key])
}
