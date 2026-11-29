import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useNarrow } from '../../patterns/useNarrow'
import { frameMessage, postToFrame } from './bridge'
import { wakePageScroll } from './pageWake'
import {
  PAGE_SCROLL_QUERY,
  fitFrom,
  frameView,
  heightReport,
  loopGuard,
  readerOffset,
  scrollIntoRequest,
  scrollTarget,
  type HeightReport,
  type PageViewport,
} from './pageScroll'

const RESTORE_WINDOW_MS = 2000
const RESUME_HOLD_MS = 1500
const RESUME_TRIES = 60

type FrameRef = (node: HTMLIFrameElement | null) => void

export interface PageScroll {
  active: boolean
  height: number | null
  track: (inner: FrameRef) => FrameRef
  restore: (y: number, target: HTMLIFrameElement | null, settle?: boolean) => void
  forgetResume: () => void
}

function reducedMotion(): boolean {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
}

function viewportOf(frame: HTMLIFrameElement): PageViewport {
  const bar = frame.closest('.viewer-page')?.querySelector('.record-bar')
  const height = window.innerHeight
  const barBottom = bar ? Math.min(height, Math.max(0, bar.getBoundingClientRect().bottom)) : 0
  return {
    scrollY: window.scrollY,
    frameTop: frame.getBoundingClientRect().top,
    barBottom,
    height,
  }
}

export function usePageScroll({
  eligible,
  holding,
  onOffset,
}: {
  eligible: boolean
  holding: boolean
  onOffset: (y: number) => void
}): PageScroll {
  const touch = useNarrow(PAGE_SCROLL_QUERY)
  const [frame, setFrame] = useState<HTMLIFrameElement | null>(null)
  const [report, setReport] = useState<HeightReport | null>(null)
  const [looping, setLooping] = useState(false)
  const [from, setFrom] = useState<number | null>(null)
  const wanted = touch && eligible && frame !== null && report?.fit === true && !looping
  const active = wanted && from !== null
  const wantedRef = useRef(wanted)
  const fromRef = useRef(from)
  fromRef.current = from
  wantedRef.current = wanted
  const activeRef = useRef(active)
  activeRef.current = active
  const touchRef = useRef(touch)
  touchRef.current = touch
  const reportRef = useRef(report)
  reportRef.current = report
  const guard = useMemo(() => loopGuard(), [])
  const pending = useRef<{ y: number; at: number } | null>(null)
  const onOffsetRef = useRef(onOffset)
  onOffsetRef.current = onOffset
  const lastY = useRef(0)
  const resume = useRef<number | null>(null)
  const resumeAt = useRef<{ y: number; held: boolean; at: number } | null>(null)
  const resumedAt = useRef(0)
  const holdingRef = useRef(holding)
  holdingRef.current = holding
  const shownIn = useRef<HTMLIFrameElement | null>(null)

  const latest = useRef<HTMLIFrameElement | null>(null)
  const wrappers = useRef(new WeakMap<FrameRef, FrameRef>())
  const track = useCallback((inner: FrameRef) => {
    const known = wrappers.current.get(inner)
    if (known) return known
    const wrapped: FrameRef = (node) => {
      inner(node)
      latest.current = node
      queueMicrotask(() => setFrame(latest.current))
    }
    wrappers.current.set(inner, wrapped)
    return wrapped
  }, [])

  useEffect(() => {
    setReport(null)
    setLooping(false)
    setFrom(null)
    resume.current = null
    resumeAt.current = null
    guard.reset()
  }, [frame, guard])

  useEffect(() => {
    if (touch && frame) postToFrame(frame, { type: 'pub-fit-ask' })
  }, [touch, frame])

  useEffect(() => {
    if (!wanted) setFrom(null)
    else if (from === null) postToFrame(frame, { type: 'pub-fit-prepare' })
  }, [wanted, from, frame])

  useEffect(() => {
    if (!frame) return
    const onMessage = (event: MessageEvent) => {
      const msg = frameMessage(event, frame)
      if (!msg) return
      if ((msg.type === 'pub-bridge' || msg.type === 'pub-ready') && touchRef.current) {
        postToFrame(frame, { type: 'pub-fit-ask' })
        return
      }
      const start = fitFrom(msg)
      if (start !== null) {
        if (wantedRef.current) setFrom(start)
        return
      }
      const next = heightReport(msg)
      if (next) {
        const shown = reportRef.current
        if (activeRef.current && shown && next.fit && guard.note(shown.height, next.height)) {
          setLooping(true)
          return
        }
        setReport(next)
        return
      }
      const request = scrollIntoRequest(msg)
      if (!request || !activeRef.current) return
      if (Date.now() - resumedAt.current < RESUME_HOLD_MS) return
      const target = scrollTarget(viewportOf(frame), request)
      if (target === null) return
      window.scrollTo({
        top: target,
        behavior: request.smooth && !reducedMotion() ? 'smooth' : 'instant',
      })
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [frame, guard])

  useLayoutEffect(() => {
    if (!active) {
      const left = shownIn.current
      shownIn.current = null
      if (!left || left !== frame) return
      const y = lastY.current
      if (holdingRef.current) {
        resume.current = y
        postToFrame(left, { type: 'pub-fit', on: false })
      } else {
        postToFrame(left, { type: 'pub-fit', on: false, y })
      }
      onOffsetRef.current(y)
      window.scrollTo({ top: 0, behavior: 'instant' })
      return
    }
    if (!frame) return
    shownIn.current = frame
    const held = pending.current
    pending.current = null
    const fresh = held && Date.now() - held.at < RESTORE_WINDOW_MS ? held.y : null
    const start = fromRef.current ?? 0
    const resumed = resume.current
    resume.current = null
    const y = resumed ?? (start > 0 ? start : (fresh ?? 0))
    resumeAt.current = y > 0 ? { y, held: resumed !== null, at: Date.now() } : null
    const view = viewportOf(frame)
    const top = scrollTarget(view, { top: y, bottom: y, block: 'start', smooth: false }) ?? 0
    window.scrollTo({ top: y > 0 ? top : 0, behavior: 'instant' })
    wakePageScroll()
    let pendingFrame = 0
    const tell = () => {
      pendingFrame = 0
      const now = viewportOf(frame)
      const offsetNow = readerOffset(now)
      lastY.current = offsetNow
      onOffsetRef.current(offsetNow)
      postToFrame(frame, { type: 'pub-fit', on: true, ...frameView(now) })
    }
    tell()
    const schedule = () => {
      if (!pendingFrame) pendingFrame = window.requestAnimationFrame(tell)
    }
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    return () => {
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      if (pendingFrame) window.cancelAnimationFrame(pendingFrame)
    }
  }, [active, frame])

  const height = active && report ? report.height : null
  useEffect(() => {
    if (height !== null) wakePageScroll()
  }, [height])
  useLayoutEffect(() => {
    const waiting = resumeAt.current
    if (waiting === null || height === null || !frame) return
    if (!waiting.held && Date.now() - waiting.at > RESTORE_WINDOW_MS) {
      resumeAt.current = null
      return
    }
    if (height < waiting.y) return
    resumeAt.current = null
    const target = waiting.y
    let tries = RESUME_TRIES
    let pending = 0
    const apply = () => {
      pending = 0
      if (waiting.held) resumedAt.current = Date.now()
      const top =
        scrollTarget(viewportOf(frame), {
          top: target,
          bottom: target,
          block: 'start',
          smooth: false,
        }) ?? 0
      window.scrollTo({ top, behavior: 'instant' })
      tries -= 1
      if (Math.abs(window.scrollY - top) > 2 && tries > 0)
        pending = window.requestAnimationFrame(apply)
    }
    apply()
    return () => {
      if (pending) window.cancelAnimationFrame(pending)
    }
  }, [height, frame])

  const restore = useCallback(
    (y: number, target: HTMLIFrameElement | null, settle = false) => {
      const message = settle ? { type: 'pub-scroll-to', y, settle } : { type: 'pub-scroll-to', y }
      if (target !== frame) {
        postToFrame(target, message)
        return
      }
      if (activeRef.current) {
        postToFrame(frame, message)
        return
      }
      if (touchRef.current && reportRef.current === null) pending.current = { y, at: Date.now() }
      postToFrame(frame, message)
    },
    [frame],
  )

  const forgetResume = useCallback(() => {
    resume.current = null
    resumeAt.current = null
  }, [])

  return { active, height, track, restore, forgetResume }
}
