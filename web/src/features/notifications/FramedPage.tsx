import { useEffect, useRef } from 'react'

export interface FramedPageProps {
  src: string
  title: string
  onLocation: (href: string) => void
  onEscape: () => void
  onUnavailable: () => void
}

const FRAME_STYLE = { border: 0, width: '100%', height: '100%', display: 'block' } as const

export function isEmbeddedPage(frame: HTMLIFrameElement | null): boolean {
  try {
    return frame?.contentDocument?.documentElement.dataset.embedded === 'pane'
  } catch {
    return false
  }
}

export function FramedPage({ src, title, onLocation, onEscape, onUnavailable }: FramedPageProps) {
  const frame = useRef<HTMLIFrameElement>(null)
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      if (!frame.current || event.source !== frame.current.contentWindow) return
      const data: unknown = event.data
      if (!data || typeof data !== 'object') return
      const message = data as { type?: unknown; url?: unknown }
      if (message.type === 'agnes:embedded-escape') onEscape()
      else if (message.type === 'agnes:embedded-location' && typeof message.url === 'string') {
        const url = new URL(message.url, window.location.origin)
        if (url.origin === window.location.origin) onLocation(url.pathname + url.search + url.hash)
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [onEscape, onLocation])
  return (
    <iframe
      ref={frame}
      src={src}
      title={title}
      style={FRAME_STYLE}
      onLoad={() => {
        if (!isEmbeddedPage(frame.current)) onUnavailable()
      }}
    />
  )
}
