import { useEffect, useRef } from 'react'
import { EMBEDDED_UNAVAILABLE } from '../../embeddedUnavailable'

export interface FramedPageProps {
  src: string
  title: string
  onLocation: (href: string) => void
  onEscape: () => void
  onUnavailable: (confirmed: boolean) => void
  onLoaded?: () => void
  onChanged?: () => void
  onMessage?: (message: Record<string, unknown>, source: MessageEventSource | null) => void
}

const FRAME_STYLE = { border: 0, width: '100%', height: '100%', display: 'block' } as const

export function isEmbeddedPage(frame: HTMLIFrameElement | null): boolean {
  try {
    const doc = frame?.contentDocument
    if (!doc || doc.documentElement.dataset.embedded !== 'pane') return false
    return doc.querySelector('meta[name="agnes-page-error"]') === null
  } catch {
    return false
  }
}

function hasPageError(frame: HTMLIFrameElement | null): boolean {
  try {
    return frame?.contentDocument?.querySelector('meta[name="agnes-page-error"]') != null
  } catch {
    return false
  }
}

export function FramedPage({
  src,
  title,
  onLocation,
  onEscape,
  onUnavailable,
  onLoaded,
  onChanged,
  onMessage,
}: FramedPageProps) {
  const frame = useRef<HTMLIFrameElement>(null)
  useEffect(() => {
    const handle = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      if (!frame.current || event.source !== frame.current.contentWindow) return
      const data: unknown = event.data
      if (!data || typeof data !== 'object') return
      const message = data as { type?: unknown; url?: unknown }
      if (message.type === 'agnes:embedded-escape') onEscape()
      else if (message.type === 'agnes:embedded-changed') onChanged?.()
      else if (message.type === EMBEDDED_UNAVAILABLE) onUnavailable(true)
      else if (message.type === 'agnes:embedded-location' && typeof message.url === 'string') {
        const url = new URL(message.url, window.location.origin)
        if (url.origin === window.location.origin) onLocation(url.pathname + url.search + url.hash)
      } else onMessage?.(message as Record<string, unknown>, event.source)
    }
    const onBlur = () => {
      const current = frame.current
      if (!current || document.activeElement !== current) return
      if (current.closest('[aria-hidden="true"], [inert]')) return
      const init = { bubbles: true, cancelable: true, button: 0 }
      current.dispatchEvent(new PointerEvent('pointerdown', { ...init, pointerType: 'mouse' }))
      current.dispatchEvent(new MouseEvent('mousedown', init))
      current.dispatchEvent(new MouseEvent('click', init))
    }
    window.addEventListener('message', handle)
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('message', handle)
      window.removeEventListener('blur', onBlur)
    }
  }, [onEscape, onLocation, onChanged, onMessage, onUnavailable])
  return (
    <iframe
      ref={frame}
      src={src}
      title={title}
      style={FRAME_STYLE}
      onLoad={() => {
        if (!isEmbeddedPage(frame.current)) onUnavailable(hasPageError(frame.current))
        onLoaded?.()
      }}
    />
  )
}
