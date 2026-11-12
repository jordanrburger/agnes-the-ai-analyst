import type { JourneySample } from './api'

export type JourneyName = 'chat_load' | 'chat_new' | 'chat_open' | 'chat_first_token'

const BATCH = 10
const MAX_PER_POST = 20
const QUEUE_MAX = 100
const IDLE_MS = 15_000
const MAX_MS = 600_000
const GONE_STATUSES: ReadonlySet<number> = new Set([404, 501])

interface Journey {
  start: number
  markedAt: number | null
  longTasks: number
  longTaskMs: number
  layoutShift: number
  observer: PerformanceObserver | null
}

const round = (value: number, step: number) => Math.round(value / step) * step

const shiftValue = (entry: PerformanceEntry): number => {
  if (!('value' in entry) || typeof entry.value !== 'number') return 0
  return 'hadRecentInput' in entry && entry.hadRecentInput === true ? 0 : entry.value
}

const observe = (journey: Journey): PerformanceObserver | null => {
  if (typeof PerformanceObserver === 'undefined') return null
  const supported = PerformanceObserver.supportedEntryTypes ?? []
  const types = ['longtask', 'layout-shift'].filter((t) => supported.includes(t))
  if (types.length === 0) return null
  const observer = new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      if (entry.entryType === 'longtask' && entry.startTime + entry.duration > journey.start) {
        journey.longTasks += 1
        journey.longTaskMs += entry.duration
      }
      if (entry.entryType === 'layout-shift' && entry.startTime >= journey.start) {
        journey.layoutShift += shiftValue(entry)
      }
    }
  })
  for (const type of types) observer.observe({ type, buffered: true })
  return observer
}

const afterPaint = (fn: () => void) => requestAnimationFrame(() => setTimeout(fn, 0))

export const createJourneys = (
  post: (samples: JourneySample[], keepalive: boolean) => Promise<number>,
  enabled: boolean,
) => {
  const pending = new Map<JourneyName, Journey>()
  let queue: JourneySample[] = []
  let idle: ReturnType<typeof setTimeout> | null = null
  let off = !enabled

  const drop = (name: JourneyName) => {
    pending.get(name)?.observer?.disconnect()
    pending.delete(name)
  }

  const flush = (keepalive = false) => {
    if (idle !== null) clearTimeout(idle)
    idle = null
    if (off || queue.length === 0) return
    const batches: JourneySample[][] = []
    for (let i = 0; i < queue.length; i += MAX_PER_POST)
      batches.push(queue.slice(i, i + MAX_PER_POST))
    queue = []
    for (const samples of batches) {
      post(samples, keepalive).then(
        (status) => {
          if (GONE_STATUSES.has(status)) off = true
        },
        () => {},
      )
    }
  }

  const start = (name: JourneyName, at?: number) => {
    if (off || document.hidden) return
    drop(name)
    const journey: Journey = {
      start: at ?? performance.now(),
      markedAt: null,
      longTasks: 0,
      longTaskMs: 0,
      layoutShift: 0,
      observer: null,
    }
    journey.observer = observe(journey)
    pending.set(name, journey)
  }

  const mark = (name: JourneyName) => {
    const journey = pending.get(name)
    if (journey && journey.markedAt === null) journey.markedAt = performance.now()
  }

  const has = (name: JourneyName) => pending.has(name)

  const end = (name: JourneyName) => {
    const journey = pending.get(name)
    if (!journey) return
    afterPaint(() => {
      if (pending.get(name) !== journey) return
      drop(name)
      const duration = (journey.markedAt ?? performance.now()) - journey.start
      if (duration < 0 || duration > MAX_MS) return
      queue = [
        ...queue,
        {
          journey: name,
          duration_ms: round(duration, 0.1),
          long_tasks: Math.min(10_000, journey.longTasks),
          long_task_ms: Math.min(MAX_MS, round(journey.longTaskMs, 0.1)),
          layout_shift: Math.min(100, round(journey.layoutShift, 0.0001)),
        },
      ].slice(-QUEUE_MAX)
      if (queue.length >= BATCH) flush()
      else if (idle === null) idle = setTimeout(() => flush(), IDLE_MS)
    })
  }

  const cancel = (name: JourneyName) => drop(name)

  const abandon = () => {
    for (const name of [...pending.keys()]) drop(name)
    flush(true)
  }

  return { start, mark, end, cancel, has, abandon, flush: () => flush() }
}

export type Journeys = ReturnType<typeof createJourneys>
