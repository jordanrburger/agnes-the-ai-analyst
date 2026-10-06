import { FileText } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { T } from '../artifacts-preview/styles'
import type { ArtifactRowData } from '../artifacts-preview/types'
import type { FiltersApi } from './api'

/** The page is drawn at a desktop width and scaled down to the card, so a
 *  preview shows the artifact's real layout rather than a squeezed one. */
const FRAME_WIDTH = 1280
const FRAME_HEIGHT = 800
/** A grid can hold dozens of cards: ask for this many codes at a time. */
const MAX_LOADING = 3
const EMBED_GATE = 'agnes-artifact-embed-gate'

let loading = 0
const waiting: (() => void)[] = []

function whenFree(): Promise<() => void> {
  return new Promise((resolve) => {
    const start = () => {
      loading += 1
      let done = false
      resolve(() => {
        if (done) return
        done = true
        loading -= 1
        waiting.shift()?.()
      })
    }
    if (loading < MAX_LOADING) start()
    else waiting.push(start)
  })
}

export function canPreview(row: ArtifactRowData): boolean {
  return Boolean(row.url) && row.status !== 'trashed' && Boolean(row.head_version)
}

type State = 'waiting' | 'loading' | 'ready' | 'unavailable'

/**
 * A read-only, scaled-down view of the artifact's current version for a grid
 * card. It loads only once the card is near the screen, through a one-time
 * embed code, in a sandboxed frame with no pointer events, so a click lands
 * on the card. The reader host renders it without live data or the reader
 * menu, as in the version compare view. Anything it cannot show — no reader
 * host, the trash, no access — leaves the quiet placeholder.
 */
export function ArtifactPreview({ row, api }: { row: ArtifactRowData; api: FiltersApi }) {
  const box = useRef<HTMLDivElement | null>(null)
  const frame = useRef<HTMLIFrameElement | null>(null)
  // The loading slot this card holds: freed once its frame has loaded (or
  // failed), so the next card can start.
  const slot = useRef<(() => void) | null>(null)
  const freeSlot = () => {
    slot.current?.()
    slot.current = null
  }
  const previewable = canPreview(row)
  const [near, setNear] = useState(false)
  const [scale, setScale] = useState(0.25)
  const [src, setSrc] = useState<string | null>(null)
  const [state, setState] = useState<State>(previewable ? 'waiting' : 'unavailable')

  useEffect(() => {
    const el = box.current
    if (!el || !previewable) return
    if (typeof IntersectionObserver === 'undefined') {
      setNear(true)
      return
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setNear(true)
          observer.disconnect()
        }
      },
      { rootMargin: '200px' },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [previewable])

  useEffect(() => {
    const el = box.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setScale(entry.contentRect.width / FRAME_WIDTH)
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const version = row.head_version
  useEffect(() => {
    if (!near || !previewable || !version || !row.url) return
    let cancelled = false
    setState('loading')
    void whenFree()
      .then((free) => {
        slot.current = free
        if (cancelled) return null
        return api.embedCode(row.id, version)
      })
      .then((code) => {
        if (cancelled) return
        if (!code) {
          setState('unavailable')
          freeSlot()
          return
        }
        setSrc(`${row.url}/v/${version}/embed?c=${encodeURIComponent(code)}`)
      })
      .catch(() => {
        if (!cancelled) setState('unavailable')
        freeSlot()
      })
    return () => {
      cancelled = true
      freeSlot()
    }
  }, [near, previewable, version, row.id, row.url, api])

  // The reader host answers a frame it may not show with a gate page that
  // says so by message; keep the placeholder instead of that page.
  useEffect(() => {
    if (!src) return
    const onMessage = (event: MessageEvent) => {
      if (event.source !== frame.current?.contentWindow) return
      if ((event.data as { type?: string } | null)?.type !== EMBED_GATE) return
      setState('unavailable')
      freeSlot()
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [src])

  const shown = state === 'ready'
  return (
    <div
      ref={box}
      aria-hidden
      data-preview={state}
      className="tw:relative tw:overflow-hidden tw:rounded-md"
      style={{
        aspectRatio: `${FRAME_WIDTH} / ${FRAME_HEIGHT}`,
        border: `1px solid ${T.border}`,
        background: T.surfaceDim,
      }}
    >
      {src && state !== 'unavailable' && (
        <iframe
          ref={frame}
          src={src}
          title={`Preview of ${row.title || 'artifact'}`}
          tabIndex={-1}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          onLoad={() => {
            freeSlot()
            setState((s) => (s === 'loading' ? 'ready' : s))
          }}
          style={{
            position: 'absolute',
            inset: 0,
            width: FRAME_WIDTH,
            height: FRAME_HEIGHT,
            border: 0,
            transform: `scale(${scale})`,
            transformOrigin: '0 0',
            pointerEvents: 'none',
            opacity: shown ? 1 : 0,
            transition: 'opacity 200ms',
          }}
        />
      )}
      {!shown && (
        <span
          className="tw:absolute tw:inset-0 tw:flex tw:items-center tw:justify-center"
          style={{ color: T.textMuted }}
        >
          <FileText size={28} strokeWidth={1.5} />
        </span>
      )}
    </div>
  )
}
