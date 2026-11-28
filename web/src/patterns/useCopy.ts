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

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

export function titledLinkHtml(href: string, title: string): string {
  return `<a href="${escapeHtml(href)}">${escapeHtml(title)}</a>`
}

function writeTitledLink(href: string, title: string): Promise<void> {
  const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
  const label = title.trim()
  if (
    !label ||
    !clipboard ||
    typeof ClipboardItem === 'undefined' ||
    typeof clipboard.write !== 'function'
  ) {
    return writeClipboard(href)
  }
  try {
    const item = new ClipboardItem({
      'text/html': new Blob([titledLinkHtml(href, label)], { type: 'text/html' }),
      'text/plain': new Blob([href], { type: 'text/plain' }),
    })
    return clipboard.write([item]).catch(() => writeClipboard(href))
  } catch {
    return writeClipboard(href)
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

function writeLinkList(
  links: readonly { href: string; title: string }[],
  plain: string,
): Promise<void> {
  const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
  if (!clipboard || typeof ClipboardItem === 'undefined' || typeof clipboard.write !== 'function') {
    return writeClipboard(plain)
  }
  const html = `<ul>${links.map((link) => `<li>${titledLinkHtml(link.href, link.title)}</li>`).join('')}</ul>`
  try {
    const item = new ClipboardItem({
      'text/html': new Blob([html], { type: 'text/html' }),
      'text/plain': new Blob([plain], { type: 'text/plain' }),
    })
    return clipboard.write([item]).catch(() => writeClipboard(plain))
  } catch {
    return writeClipboard(plain)
  }
}

export function copyTitledLinks(
  links: readonly { href: string; title: string }[],
  plain: string,
  messages: CopyMessages = {},
): Promise<boolean> {
  return settle(writeLinkList(links, plain), messages, plain)
}

export function copyTitledLink(
  href: string,
  title: string | null | undefined,
  messages: CopyMessages = {},
): Promise<boolean> {
  return settle(writeTitledLink(href, title ?? ''), messages, href)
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
