import { fireEvent, waitFor, within } from '@testing-library/react'
import { expect } from 'vitest'

export interface ShownToast {
  text: string
  kind: string
}

function toastElements(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-slot="toast-title"]'))
}

function toastKind(root: Element | null): string {
  const variant = root?.getAttribute('data-variant') ?? ''
  if (variant !== 'default') return variant
  if (root?.querySelector('.toast-icon--success')) return 'success'
  if (root?.querySelector('.toast-icon--info')) return 'info'
  return variant
}

export function shownToasts(): ShownToast[] {
  return toastElements().map((title) => ({
    text: title.textContent ?? '',
    kind: toastKind(title.closest('[data-variant]')),
  }))
}

export function shownToastTexts(): string[] {
  return shownToasts().map((t) => t.text)
}

export function toastShown(text: string | RegExp, kind?: string) {
  return waitFor(() =>
    expect(
      shownToasts().some(
        (t) =>
          (typeof text === 'string' ? t.text === text : text.test(t.text)) &&
          (kind === undefined || t.kind === kind),
      ),
    ).toBe(true),
  )
}

export function toastAction(text: string | RegExp, label: string): HTMLElement {
  const title = toastElements().find((t) =>
    typeof text === 'string' ? t.textContent === text : text.test(t.textContent ?? ''),
  )
  const root = title?.closest<HTMLElement>('[data-variant]')
  if (!root) throw new Error(`No toast ${String(text)}`)
  return within(root).getByRole('button', { name: label })
}

export function clickToastAction(text: string | RegExp, label: string) {
  fireEvent.click(toastAction(text, label))
}
