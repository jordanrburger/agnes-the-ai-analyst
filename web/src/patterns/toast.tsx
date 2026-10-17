import type { ReactNode } from 'react'
import { toast as designToast, Toaster } from '@keboola/design'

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

function show(text: string, kind: ToastKind = '', options: ToastOptions = {}): Dismiss {
  const { action, timeout, id, description } = options
  if (kind === 'success' || kind === 'error') dismissShownErrors()
  const shown = designToast({
    title: text,
    variant: kind || 'default',
    ...(id !== undefined ? { id } : {}),
    ...(description !== undefined ? { description } : {}),
    ...(timeout !== undefined ? { duration: timeout } : {}),
    ...(action ? { action: { label: action.label, onClick: () => action.onClick() } } : {}),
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

export function ToastHost() {
  return <Toaster />
}
