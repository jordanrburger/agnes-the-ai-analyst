import { useCallback, useEffect, useRef, useState } from 'react'

export type ToastKind = 'success' | 'error' | ''
interface Toast {
  id: number
  kind: ToastKind
  text: string
  show: boolean
}

export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([])
  const seq = useRef(0)
  const timers = useRef<number[]>([])
  useEffect(() => () => timers.current.forEach((t) => window.clearTimeout(t)), [])

  const toast = useCallback((text: string, kind: ToastKind = '') => {
    const id = ++seq.current
    setToasts((ts) => [...ts, { id, kind, text, show: false }])
    requestAnimationFrame(() =>
      setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, show: true } : t))),
    )
    timers.current.push(
      window.setTimeout(() => {
        setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, show: false } : t)))
        timers.current.push(
          window.setTimeout(() => setToasts((ts) => ts.filter((t) => t.id !== id)), 250),
        )
      }, 3500),
    )
  }, [])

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
