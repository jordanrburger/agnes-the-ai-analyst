import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from './toast'

export interface CopyMessages {
  copied?: string | null
  failed?: string | null
}

export const COPIED = 'Copied'
export const COPY_BLOCKED =
  'Your browser blocked the clipboard. Select the text and copy it yourself.'

function writeClipboard(text: string): Promise<void> {
  const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
  if (!clipboard?.writeText) return copyWithSelection(text)
  return clipboard.writeText(text).catch(() => copyWithSelection(text))
}

function copyWithSelection(text: string): Promise<void> {
  if (typeof document === 'undefined') return Promise.reject(new Error('copy_unavailable'))
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const host = active?.closest('[role="dialog"]') ?? document.body
  return new Promise((resolve, reject) => {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    host.appendChild(area)
    area.select()
    try {
      if (document.execCommand('copy')) resolve()
      else reject(new Error('copy_failed'))
    } catch (error) {
      reject(error)
    } finally {
      host.removeChild(area)
      active?.focus()
    }
  })
}

function writeObtainedClipboard(obtained: Promise<string>): Promise<void> {
  const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
  const writeText = () => obtained.then(writeClipboard)
  if (!clipboard || typeof ClipboardItem === 'undefined' || typeof clipboard.write !== 'function') {
    return writeText()
  }
  try {
    const blob = obtained.then((text) => new Blob([text], { type: 'text/plain' }))
    blob.catch(() => undefined)
    return clipboard.write([new ClipboardItem({ 'text/plain': blob })]).catch(writeText)
  } catch {
    return writeText()
  }
}

const SHOWN_ON_FAILURE = 300

function settle(
  written: Promise<void>,
  { copied = COPIED, failed = COPY_BLOCKED }: CopyMessages,
  text?: string,
) {
  return written.then(
    () => {
      if (copied) toast.success(copied)
      return true
    },
    () => {
      if (failed) {
        const shown = text !== undefined && text.length <= SHOWN_ON_FAILURE
        toast.error(failed, shown ? { description: text } : {})
      }
      return false
    },
  )
}

export function copyText(text: string, messages: CopyMessages = {}): Promise<boolean> {
  return settle(writeClipboard(text), messages, text)
}

export function copyObtained(
  obtained: Promise<string>,
  messages: CopyMessages = {},
): Promise<boolean> {
  return settle(writeObtainedClipboard(obtained), messages)
}

export function publishedText(link: string, copied: boolean): string {
  if (!link) return 'Published to your Artifacts'
  return copied
    ? `Published, link copied — ${link}`
    : `Published — ${link}. The browser blocked the clipboard, so copy the link from here.`
}

export function readClipboardText(): Promise<string> {
  const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
  if (!clipboard?.readText) return Promise.reject(new Error('clipboard_unavailable'))
  return clipboard.readText()
}

export function useCopy(resetAfter = 2000) {
  const [copied, setCopied] = useState(false)
  const timer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(timer.current), [])
  const copy = useCallback(
    async (text: string, messages: CopyMessages = {}) => {
      const ok = await copyText(text, { copied: null, ...messages })
      window.clearTimeout(timer.current)
      setCopied(ok)
      if (ok) timer.current = window.setTimeout(() => setCopied(false), resetAfter)
      return ok
    },
    [resetAfter],
  )
  return { copy, copied }
}
