import { useSyncExternalStore } from 'react'
import './artifactOpen'

export type FrameBatch = 1 | 2

const CAP_MS = 4_000
const BATCH_GAP_MS = 300

const listeners = new Set<() => void>()
let reached: 0 | FrameBatch = 2

function reach(next: FrameBatch) {
  if (next <= reached) return
  reached = next
  for (const listener of [...listeners]) listener()
}

export function settleFrame(): void {
  if (reached !== 0) return
  window.removeEventListener('pointerdown', settleFrame, true)
  window.removeEventListener('keydown', settleFrame, true)
  reach(1)
  window.setTimeout(() => reach(2), BATCH_GAP_MS)
}

export function holdForFrame(): void {
  reached = 0
  window.setTimeout(settleFrame, CAP_MS)
  window.addEventListener('pointerdown', settleFrame, true)
  window.addEventListener('keydown', settleFrame, true)
}

if (typeof window !== 'undefined' && window.__agnesArtifactOpen?.reading) holdForFrame()

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}

export function useAfterFrame(batch: FrameBatch): boolean {
  return useSyncExternalStore(subscribe, () => reached >= batch)
}

export function afterFrame(batch: FrameBatch): Promise<void> {
  if (reached >= batch) return Promise.resolve()
  return new Promise((resolve) => {
    const unsubscribe = subscribe(() => {
      if (reached < batch) return
      unsubscribe()
      resolve()
    })
  })
}
