import { useEffect, useState, useSyncExternalStore } from 'react'

export interface MotionEnv {
  look: boolean
  reduced: boolean
  hidden: boolean
  dark: boolean
}

const SERVER_ENV: MotionEnv = { look: false, reduced: true, hidden: false, dark: false }

const reducedQuery = () =>
  typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : null

export function readMotionEnv(): MotionEnv {
  if (typeof document === 'undefined') return SERVER_ENV
  const root = document.documentElement
  return {
    look: root.dataset.look === 'next',
    reduced: reducedQuery()?.matches ?? false,
    hidden: document.visibilityState === 'hidden',
    dark: root.dataset.theme === 'dark',
  }
}

let snapshot: MotionEnv = readMotionEnv()
const listeners = new Set<() => void>()
let teardown: (() => void) | null = null

function refresh() {
  const next = readMotionEnv()
  if (
    next.look === snapshot.look &&
    next.reduced === snapshot.reduced &&
    next.hidden === snapshot.hidden &&
    next.dark === snapshot.dark
  )
    return
  snapshot = next
  listeners.forEach((fn) => fn())
}

function start() {
  const observer = new MutationObserver(refresh)
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-look', 'data-theme'],
  })
  const query = reducedQuery()
  if (typeof query?.addEventListener === 'function') query.addEventListener('change', refresh)
  else query?.addListener?.(refresh)
  document.addEventListener('visibilitychange', refresh)
  return () => {
    observer.disconnect()
    if (typeof query?.addEventListener === 'function')
      query.removeEventListener?.('change', refresh)
    else query?.removeListener?.(refresh)
    document.removeEventListener('visibilitychange', refresh)
  }
}

function subscribe(fn: () => void) {
  listeners.add(fn)
  if (!teardown) {
    teardown = start()
    refresh()
  }
  return () => {
    listeners.delete(fn)
    if (listeners.size === 0 && teardown) {
      teardown()
      teardown = null
    }
  }
}

export function useMotionEnv(): MotionEnv {
  return useSyncExternalStore(
    subscribe,
    () => snapshot,
    () => SERVER_ENV,
  )
}

export function cssColour(name: string, fallback: string): string {
  if (typeof document === 'undefined' || !document.body) return fallback
  if (!getComputedStyle(document.documentElement).getPropertyValue(name).trim()) return fallback
  const probe = document.createElement('span')
  probe.style.color = `var(${name})`
  document.body.appendChild(probe)
  const resolved = getComputedStyle(probe).color
  probe.remove()
  return resolved || fallback
}

export function useLazyModule<T>(load: () => Promise<T>, enabled: boolean): T | null {
  const [mod, setMod] = useState<T | null>(null)
  useEffect(() => {
    if (!enabled || mod) return
    let live = true
    load().then(
      (m) => live && setMod(() => m),
      () => {},
    )
    return () => {
      live = false
    }
  }, [enabled, load, mod])
  return enabled ? mod : null
}
