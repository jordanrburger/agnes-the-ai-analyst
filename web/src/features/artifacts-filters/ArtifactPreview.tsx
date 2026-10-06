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

/** Past this, a frame that has not finished loading gives its slot back, so
 *  one slow artifact cannot hold up the rest of the grid. */
const SLOT_TIMEOUT_MS = 15_000
/** After a frame loads, wait this long for the reader host's "may not show
 *  this" message before revealing it, so its gate page never flashes. */
const REVEAL_DELAY_MS = 150

let loading = 0
const waiting: (() => void)[] = []

/**
 * Ask for one of the {@link MAX_LOADING} loading slots. `granted` runs with a
 * `free` callback once a slot is this caller's. The returned function gives
 * the request up: a waiting one leaves the queue, a granted one frees its
 * slot. Either is safe to call more than once.
 */
export function acquireSlot(granted: (free: () => void) => void): () => void {
  let state: 'waiting' | 'granted' | 'done' = 'waiting'
  const free = () => {
    if (state !== 'granted') return
    state = 'done'
    loading -= 1
    waiting.shift()?.()
  }
  const start = () => {
    state = 'granted'
    loading += 1
    granted(free)
  }
  if (loading < MAX_LOADING) start()
  else waiting.push(start)
  return () => {
    if (state === 'waiting') {
      state = 'done'
      const i = waiting.indexOf(start)
      if (i >= 0) waiting.splice(i, 1)
    } else free()
  }
}

/** For tests: how many slots are taken and how many requests wait. */
export function slotState(): { loading: number; waiting: number } {
  return { loading, waiting: waiting.length }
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
  const release = useRef<(() => void) | null>(null)
  const freeSlot = () => {
    release.current?.()
    release.current = null
  }
  const previewable = canPreview(row)
  const [near, setNear] = useState(false)
  const [scale, setScale] = useState(0.25)
  const [src, setSrc] = useState<string | null>(null)
  const [state, setState] = useState<State>(previewable ? 'waiting' : 'unavailable')

  // Load once the card comes within 200px of the screen; unload once it is
  // more than ~two screens away, so a long grid does not keep every page
  // running. Coming back loads it again.
  useEffect(() => {
    const el = box.current
    if (!el || !previewable) return
    if (typeof IntersectionObserver === 'undefined') {
      setNear(true)
      return
    }
    const load = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) setNear(true)
      },
      { rootMargin: '200px' },
    )
    const keep = new IntersectionObserver(
      (entries) => {
        if (entries.every((e) => !e.isIntersecting)) setNear(false)
      },
      { rootMargin: '1600px' },
    )
    load.observe(el)
    keep.observe(el)
    return () => {
      load.disconnect()
      keep.disconnect()
    }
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
    if (!previewable) return
    if (!near || !version || !row.url) {
      setSrc(null)
      setState('waiting')
      return
    }
    let cancelled = false
    let timer = 0
    setState('loading')
    release.current = acquireSlot((free) => {
      if (cancelled) {
        free()
        return
      }
      timer = window.setTimeout(free, SLOT_TIMEOUT_MS)
      api
        .embedCode(row.id, version)
        .then((code) => {
          if (cancelled) return
          if (!code) {
            setState('unavailable')
            free()
            return
          }
          setSrc(`${row.url}/v/${version}/embed?c=${encodeURIComponent(code)}`)
        })
        .catch(() => {
          if (!cancelled) setState('unavailable')
          free()
        })
    })
    return () => {
      cancelled = true
      window.clearTimeout(timer)
      release.current?.()
      release.current = null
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
      // A picture of the page, not part of this one: nothing inside it takes
      // focus or clicks (tabIndex alone leaves the frame's own links in the
      // Tab order).
      inert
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
            window.setTimeout(
              () => setState((s) => (s === 'loading' ? 'ready' : s)),
              REVEAL_DELAY_MS,
            )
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
