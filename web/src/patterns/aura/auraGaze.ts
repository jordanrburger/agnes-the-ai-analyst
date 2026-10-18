const tracked = new Set<HTMLElement>()
let pointer: { x: number; y: number } | null = null
let frame = 0
let idleTimer = 0

const reduced = () =>
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

function detachIfIdle(): void {
  if (tracked.size > 0) return
  document.removeEventListener('pointermove', onMove)
  document.documentElement.removeEventListener('pointerleave', onLeave)
  if (frame) cancelAnimationFrame(frame)
  frame = 0
  window.clearTimeout(idleTimer)
  pointer = null
}

function update(): void {
  frame = 0
  for (const el of tracked) {
    if (!el.isConnected) {
      tracked.delete(el)
      continue
    }
    if (!pointer) {
      el.style.setProperty('--gx', '0')
      el.style.setProperty('--gy', '0')
      el.style.setProperty('--near', '0')
      el.classList.remove('is-tracking')
      continue
    }
    const r = el.getBoundingClientRect()
    const dx = pointer.x - (r.left + r.width / 2)
    const dy = pointer.y - (r.top + r.height / 2)
    const dist = Math.hypot(dx, dy) || 1
    const reach = Math.min(1, dist / 260)
    el.style.setProperty('--gx', ((dx / dist) * reach * 6).toFixed(2))
    el.style.setProperty('--gy', ((dy / dist) * reach * 5).toFixed(2))
    el.style.setProperty('--near', Math.max(0, 1 - dist / 200).toFixed(2))
    el.classList.add('is-tracking')
  }
  detachIfIdle()
}

function schedule(): void {
  if (!frame) frame = requestAnimationFrame(update)
}

function onMove(e: PointerEvent): void {
  pointer = { x: e.clientX, y: e.clientY }
  schedule()
  window.clearTimeout(idleTimer)
  idleTimer = window.setTimeout(() => {
    pointer = null
    schedule()
  }, 4000)
}

function onLeave(): void {
  pointer = null
  schedule()
}

export function followCursor(el: HTMLElement): () => void {
  if (reduced()) return () => {}
  if (tracked.size === 0) {
    document.addEventListener('pointermove', onMove, { passive: true })
    document.documentElement.addEventListener('pointerleave', onLeave)
  }
  tracked.add(el)
  return () => {
    tracked.delete(el)
    detachIfIdle()
  }
}
