import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { useMotionEnv } from './motionEnv'

export type AvatarMoment = 'hop' | 'blink' | 'flinch'

const MOMENT_MS: Record<AvatarMoment, number> = { hop: 520, blink: 700, flinch: 420 }
const LOOK_MS = 1800

export interface AvatarLifeInput {
  running?: boolean
  outcome?: 'success' | 'error' | null
  lookAt?: RefObject<HTMLElement | null>
  lookKey?: unknown
  dozeAfterMs?: number
}

export interface AvatarLife {
  ref: (el: HTMLElement | null) => void
  className: string
}

export function gazeToward(from: DOMRect, to: DOMRect): { gx: number; gy: number } {
  const dx = to.left + to.width / 2 - (from.left + from.width / 2)
  const dy = to.top + to.height / 2 - (from.top + from.height / 2)
  const dist = Math.hypot(dx, dy) || 1
  const reach = Math.min(1, dist / 260)
  return { gx: (dx / dist) * reach * 6, gy: (dy / dist) * reach * 5 }
}

export function useAvatarLife({
  running = false,
  outcome = null,
  lookAt,
  lookKey,
  dozeAfterMs = 90_000,
}: AvatarLifeInput = {}): AvatarLife {
  const env = useMotionEnv()
  const allowed = env.look && !env.reduced
  const node = useRef<HTMLElement | null>(null)
  const [moment, setMoment] = useState<AvatarMoment | null>(null)
  const [dozing, setDozing] = useState(false)
  const wasRunning = useRef(running)
  const lastOutcome = useRef(outcome)

  const play = useCallback((next: AvatarMoment) => {
    setDozing(false)
    setMoment(next)
  }, [])

  useEffect(() => {
    if (!moment) return
    const t = window.setTimeout(() => setMoment(null), MOMENT_MS[moment])
    return () => window.clearTimeout(t)
  }, [moment])

  useEffect(() => {
    const started = running && !wasRunning.current
    wasRunning.current = running
    if (started && allowed) play('hop')
  }, [running, allowed, play])

  useEffect(() => {
    if (outcome === lastOutcome.current) return
    lastOutcome.current = outcome
    if (!allowed || !outcome) return
    play(outcome === 'error' ? 'flinch' : 'blink')
  }, [outcome, allowed, play])

  useEffect(() => {
    setDozing(false)
    if (!allowed || running) return
    const t = window.setTimeout(() => setDozing(true), dozeAfterMs)
    return () => window.clearTimeout(t)
  }, [allowed, running, outcome, lookKey, dozeAfterMs])

  useEffect(() => {
    const el = node.current
    const target = lookAt?.current
    if (!allowed || !el || !target || lookKey === undefined) return
    const { gx, gy } = gazeToward(el.getBoundingClientRect(), target.getBoundingClientRect())
    el.style.setProperty('--life-gx', gx.toFixed(2))
    el.style.setProperty('--life-gy', gy.toFixed(2))
    const t = window.setTimeout(() => {
      el.style.setProperty('--life-gx', '0')
      el.style.setProperty('--life-gy', '0')
    }, LOOK_MS)
    return () => window.clearTimeout(t)
  }, [allowed, lookAt, lookKey])

  const ref = useCallback((el: HTMLElement | null) => {
    node.current = el
  }, [])

  const classes = ['avatar-life']
  if (allowed && moment) classes.push(`is-${moment}`)
  if (allowed && dozing && !moment) classes.push('is-dozing')
  return { ref, className: classes.join(' ') }
}
