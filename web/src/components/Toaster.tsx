import { useCallback, useEffect, useRef, useState } from 'react'

export type ToastKind = 'success' | 'warning' | 'error' | ''
export interface ToastAction {
  label: string
  onClick: () => void
}
export interface ToastOptions {
  action?: ToastAction
  timeout?: number
}
interface Toast {
  id: number
  kind: ToastKind
  text: string
  show: boolean
}

/** How long a toast stays up, and how long it then takes to fade away. */
export const TOAST_VISIBLE_MS = 3500
export const TOAST_FADE_MS = 250

export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([])
  const seq = useRef(0)
  // What is still scheduled, and nothing else: every callback drops its own
  // handle as it runs. Unmounting then cancels exactly the work left over,
  // rather than walking a list that has grown one dead handle per toast the
  // page has ever shown.
  const timers = useRef(new Set<number>())
  const frames = useRef(new Set<number>())
  useEffect(
    () => () => {
      timers.current.forEach((t) => window.clearTimeout(t))
      timers.current.clear()
      frames.current.forEach((f) => window.cancelAnimationFrame(f))
      frames.current.clear()
    },
    [],
  )

  const later = useCallback((ms: number, run: () => void) => {
    const handle = window.setTimeout(() => {
      timers.current.delete(handle)
      run()
    }, ms)
    timers.current.add(handle)
  }, [])

  const toast = useCallback(
    (text: string, kind: ToastKind = '') => {
      const id = ++seq.current
      setToasts((ts) => [...ts, { id, kind, text, show: false }])
      // One frame later, so the browser has painted the toast in its hidden
      // state and the class change animates instead of appearing done.
      const frame = window.requestAnimationFrame(() => {
        frames.current.delete(frame)
        setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, show: true } : t)))
      })
      frames.current.add(frame)
      later(TOAST_VISIBLE_MS, () => {
        setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, show: false } : t)))
        later(TOAST_FADE_MS, () => setToasts((ts) => ts.filter((t) => t.id !== id)))
      })
    },
    [later],
  )

  return { toasts, toast }
}

export function ToastStack({ toasts }: { toasts: Toast[] }) {
  return (
    <div className="toast-stack" id="toast-stack" aria-live="polite">
      {toasts.map((t) => (
        <div
          key={t.id}
          className={['toast', t.kind, t.show ? 'show' : ''].filter(Boolean).join(' ')}
        >
          {t.text}
        </div>
      ))}
    </div>
  )
}

declare global {
  interface Window {
    /** app/web/static/app.js — the instance-wide floating toast (icon,
        message, dismiss control) every Jinja page without its own stack uses. */
    appToast?: (opts: {
      msg: string
      kind?: string
      timeout?: number
      action?: ToastAction
    }) => unknown
  }
}

/** For a page whose Jinja twin reports through `window.appToast` rather than
    its own `.toast-stack`: the same global toast, so both twins read alike.
    app.js is loaded by base_ds.html under the SPA shell too; outside it the
    call is a no-op. */
export function useAppToast() {
  return useCallback((text: string, kind: ToastKind = '', options: ToastOptions = {}) => {
    const shown = window.appToast?.({
      msg: text,
      kind: kind || 'info',
      ...(options.action ? { action: options.action } : {}),
      ...(options.timeout !== undefined ? { timeout: options.timeout } : {}),
    })
    return () => {
      if (shown && typeof (shown as { remove?: unknown }).remove === 'function')
        (shown as { remove: () => void }).remove()
    }
  }, [])
}
