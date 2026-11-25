export type FrameTick = (now: number) => void

const SLOT_MS = 1000 / 30

interface Subscriber {
  every: number
  slot: number
}

const subscribers = new Map<FrameTick, Subscriber>()
let timer: ReturnType<typeof setTimeout> | 0 = 0
let frame = 0

const slotOf = (now: number, every: number) => Math.floor(now / (SLOT_MS * every))

const canRun = () =>
  typeof requestAnimationFrame === 'function' && typeof performance !== 'undefined'

function run() {
  frame = 0
  const now = performance.now()
  let fired = false
  for (const [tick, sub] of [...subscribers]) {
    if (!subscribers.has(tick)) continue
    const slot = slotOf(now, sub.every)
    if (slot === sub.slot) continue
    sub.slot = slot
    fired = true
    tick(now)
  }
  if (fired) wait()
  else nextFrame()
}

function nextFrame() {
  if (frame || timer || subscribers.size === 0) return
  frame = requestAnimationFrame(run)
}

function wait() {
  if (frame || timer || subscribers.size === 0) return
  const now = performance.now()
  const delay = SLOT_MS - (now % SLOT_MS) + 1
  timer = setTimeout(() => {
    timer = 0
    nextFrame()
  }, delay)
}

function halt() {
  if (timer) clearTimeout(timer)
  if (frame) cancelAnimationFrame(frame)
  timer = 0
  frame = 0
}

export function onFrame(tick: FrameTick, every = 1): () => void {
  if (!canRun()) return () => undefined
  if (!subscribers.has(tick)) subscribers.set(tick, { every: Math.max(1, every), slot: -1 })
  nextFrame()
  return () => {
    subscribers.delete(tick)
    if (subscribers.size === 0) halt()
  }
}
