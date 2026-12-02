import { useEffect, useSyncExternalStore, type ReactNode, type RefObject } from 'react'
import { toast as designToast, Toaster } from '@keboola/design'
import { CircleCheck, Info } from '@keboola/design/icons'

export type ToastKind = 'success' | 'warning' | 'error' | 'info' | ''

export interface ToastAction {
  label: string
  onClick: () => void
}

export interface ToastOptions {
  action?: ToastAction
  timeout?: number
  id?: string
  description?: ReactNode
  onClose?: () => void
}

type Dismiss = () => void
type KindToast = (text: string, options?: ToastOptions) => Dismiss

export interface Toast {
  (text: string, kind?: ToastKind, options?: ToastOptions): Dismiss
  success: KindToast
  error: KindToast
  warning: KindToast
  info: KindToast
}

const shownErrors = new Set<string | number>()

function dismissShownErrors(): void {
  shownErrors.forEach((id) => designToast.dismiss(id))
  shownErrors.clear()
}

const clearances = new Set<() => void>()
const BOTTOM_SLACK = 48

function show(text: string, kind: ToastKind = '', options: ToastOptions = {}): Dismiss {
  const { action, timeout, id, description, onClose } = options
  clearances.forEach((place) => place())
  if (kind === 'success' || kind === 'error') dismissShownErrors()
  const calm =
    (kind === 'success' || kind === 'info') &&
    typeof document !== 'undefined' &&
    document.documentElement.dataset.look === 'next'
  const shown = designToast({
    title: text,
    variant: calm ? 'default' : kind || 'default',
    ...(calm && kind === 'success'
      ? { icon: <CircleCheck className="toast-icon toast-icon--success" /> }
      : {}),
    ...(calm && kind === 'info' ? { icon: <Info className="toast-icon toast-icon--info" /> } : {}),
    ...(id !== undefined ? { id } : {}),
    ...(description !== undefined ? { description } : {}),
    ...(timeout !== undefined ? { duration: timeout } : {}),
    ...(action ? { action: { label: action.label, onClick: () => action.onClick() } } : {}),
    ...(onClose ? { onAutoClose: () => onClose(), onDismiss: () => onClose() } : {}),
  })
  if (kind === 'error') shownErrors.add(shown)
  return () => {
    shownErrors.delete(shown)
    designToast.dismiss(shown)
  }
}

export const toast: Toast = Object.assign(show, {
  success: (text: string, options?: ToastOptions) => show(text, 'success', options),
  error: (text: string, options?: ToastOptions) => show(text, 'error', options),
  warning: (text: string, options?: ToastOptions) => show(text, 'warning', options),
  info: (text: string, options?: ToastOptions) => show(text, 'info', options),
})

const FLASH_KEY = 'agnes.flash.toast'
const FLASH_KINDS: readonly ToastKind[] = ['success', 'warning', 'error', 'info']

export function flashToast(text: string, kind: ToastKind = 'success'): void {
  try {
    sessionStorage.setItem(FLASH_KEY, JSON.stringify({ kind, msg: text }))
  } catch {
    return
  }
}

function takeFlash(): { text: string; kind: ToastKind } | null {
  try {
    const raw = sessionStorage.getItem(FLASH_KEY)
    if (!raw) return null
    sessionStorage.removeItem(FLASH_KEY)
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return null
    const { kind, msg } = parsed as { kind?: unknown; msg?: unknown }
    if (typeof msg !== 'string' || !msg) return null
    const known = FLASH_KINDS.find((k) => k === kind)
    return { text: msg, kind: known ?? '' }
  } catch {
    return null
  }
}

let raised = false
const raisedListeners = new Set<() => void>()

function setRaised(next: boolean): void {
  if (raised === next) return
  raised = next
  raisedListeners.forEach((listener) => listener())
}

function subscribeRaised(listener: () => void): () => void {
  raisedListeners.add(listener)
  return () => {
    raisedListeners.delete(listener)
  }
}

export function useToastsAtTop(active: boolean): void {
  useEffect(() => {
    if (!active) return
    setRaised(true)
    return () => setRaised(false)
  }, [active])
}

export function ToastHost() {
  const atTop = useSyncExternalStore(subscribeRaised, () => raised)
  useEffect(() => {
    const flash = takeFlash()
    if (flash) show(flash.text, flash.kind)
  }, [])
  return <Toaster position={atTop ? 'top-right' : 'bottom-right'} />
}

export function useToastClearance(ref: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const element = ref.current
    if (!element) return
    const html = document.documentElement
    const place = () => {
      const { top, bottom } = element.getBoundingClientRect()
      const docked = top > 0 && bottom >= window.innerHeight - BOTTOM_SLACK
      const clearance = docked ? Math.min(window.innerHeight - top, window.innerHeight / 2) : 0
      html.style.setProperty('--toast-clearance', `${Math.max(0, clearance)}px`)
    }
    place()
    html.setAttribute('data-toast-clearance', '')
    clearances.add(place)
    const observer = new ResizeObserver(place)
    observer.observe(element)
    window.addEventListener('resize', place)
    return () => {
      clearances.delete(place)
      observer.disconnect()
      window.removeEventListener('resize', place)
      html.removeAttribute('data-toast-clearance')
      html.style.removeProperty('--toast-clearance')
    }
  }, [ref])
}
