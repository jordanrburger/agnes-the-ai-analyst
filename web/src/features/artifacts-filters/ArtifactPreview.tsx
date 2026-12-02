import { FileText } from '@keboola/design/icons'
import { KindSketch, PageSheet, SpaceStack, type SketchKind } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import { useMotionEnv } from '../../patterns/motion/motionEnv'
import { useEffect, useRef, useState, type ReactNode, type Ref } from 'react'
import { T } from './styles'
import type { ArtifactRowData } from './types'
import type { FiltersApi } from './api'

const FRAME_WIDTH = 1280
const FRAME_HEIGHT = 800
const DOC_WIDTH = 480
export const PREVIEW_RATIO = '16 / 10'
const MAX_LOADING = 3
const MAX_LIVE = 16
const EMBED_GATE = 'agnes-artifact-embed-gate'

const SLOT_TIMEOUT_MS = 15_000
const REVEAL_DELAY_MS = 150

function createPool(max: number) {
  let busy = 0
  const waiting: (() => void)[] = []
  const acquire = (granted: (free: () => void) => void): (() => void) => {
    let state: 'waiting' | 'granted' | 'done' = 'waiting'
    const free = () => {
      if (state !== 'granted') return
      state = 'done'
      busy -= 1
      waiting.shift()?.()
    }
    const start = () => {
      state = 'granted'
      busy += 1
      granted(free)
    }
    if (busy < max) start()
    else waiting.push(start)
    return () => {
      if (state === 'waiting') {
        state = 'done'
        const i = waiting.indexOf(start)
        if (i >= 0) waiting.splice(i, 1)
      } else free()
    }
  }
  return { acquire, state: () => ({ busy, waiting: waiting.length }) }
}

const loadingPool = createPool(MAX_LOADING)
const livePool = createPool(MAX_LIVE)

export function acquireSlot(granted: (free: () => void) => void): () => void {
  return loadingPool.acquire(granted)
}

export function slotState(): { loading: number; waiting: number } {
  const { busy, waiting } = loadingPool.state()
  return { loading: busy, waiting }
}

export function liveState(): { live: number; waiting: number } {
  const { busy, waiting } = livePool.state()
  return { live: busy, waiting }
}

export function canPreview(row: ArtifactRowData): boolean {
  return Boolean(row.url) && row.status !== 'trashed' && Boolean(row.head_version)
}

export type CoverFields = {
  cover_source?: 'author' | 'extracted' | 'rendered' | 'generated'
  cover_url?: string
}

export function isScreenshot(row: ArtifactRowData): boolean {
  return (row as ArtifactRowData & CoverFields).cover_source === 'rendered'
}

export function coverImageUrl(row: ArtifactRowData): string | null {
  const { cover_source, cover_url } = row as ArtifactRowData & CoverFields
  if (!cover_url) return null
  return cover_source && cover_source !== 'generated' ? cover_url : null
}

export function isDocument(row: ArtifactRowData): boolean {
  return row.head_source_type === 'markdown'
}

type State = 'waiting' | 'loading' | 'ready' | 'unavailable'

export function ArtifactPreview({
  row,
  api,
  staticOnly = false,
  thumb = null,
}: {
  row: ArtifactRowData
  api: FiltersApi
  staticOnly?: boolean
  thumb?: string | null
}) {
  const next = useLookNext()
  const page = isScreenshot(row)
  if (row.is_space && page) return <SpaceCover row={row} />
  if (thumb) return <CoverImage url={thumb} title={row.title} next={next} page={page} />
  const cover = coverImageUrl(row)
  if (cover) return <CoverImage url={cover} title={row.title} next={next} page={page} />
  if (row.is_space) return <SpaceCover row={row} />
  if (staticOnly) return <PlaceholderPreview row={row} next={next} />
  return <LivePreview row={row} api={api} next={next} />
}

function SpaceCover({ row, ratio = PREVIEW_RATIO }: { row: ArtifactRowData; ratio?: string }) {
  const covers = row.space_preview_items
    ? row.space_preview_items.map((item) => ({ id: item.id, title: item.title }))
    : (row.space_preview ?? []).map((title, index) => ({ id: `${row.id}-${index}`, title }))
  return <SpaceStack covers={covers} ratio={ratio} />
}

const CLASSIC_FRAME = {
  className: 'tw:relative tw:overflow-hidden tw:rounded-md',
  style: { border: `1px solid ${T.border}`, background: T.surfaceDim },
}

function CoverImage({
  url,
  title,
  next,
  page = false,
}: {
  url: string
  title: string | null | undefined
  next: boolean
  page?: boolean
}) {
  return (
    <div
      data-preview="cover"
      className={next ? 'tw:relative tw:overflow-hidden' : CLASSIC_FRAME.className}
      style={
        next
          ? { aspectRatio: PREVIEW_RATIO, background: T.surfaceDim }
          : { aspectRatio: '1200 / 630', ...CLASSIC_FRAME.style }
      }
    >
      <img
        src={url}
        srcSet={url.startsWith('data:') ? undefined : `${url}&w=480 480w, ${url} 1200w`}
        sizes={url.startsWith('data:') ? undefined : '(max-width: 640px) 100vw, 33vw'}
        alt={title || 'Artifact cover'}
        width={page ? 1024 : 1200}
        height={page ? 768 : 630}
        loading="lazy"
        decoding="async"
        className={next ? 'artifact-cover-image' : undefined}
        style={
          next && page
            ? { display: 'block', width: '100%', height: 'auto' }
            : next
              ? {
                  display: 'block',
                  width: '100%',
                  height: '100%',
                  objectFit: 'cover',
                  objectPosition: 'top center',
                }
              : {
                  display: 'block',
                  width: '100%',
                  height: '100%',
                  objectFit: 'cover',
                  objectPosition: page ? 'top center' : undefined,
                }
        }
      />
    </div>
  )
}

function DocSheet({
  row,
  state,
  boxRef,
  sheetRef,
  children,
}: {
  row: ArtifactRowData
  state?: string
  boxRef?: Ref<HTMLDivElement>
  sheetRef?: Ref<HTMLSpanElement>
  children?: ReactNode
}) {
  return (
    <PageSheet
      ref={boxRef}
      aria-hidden
      inert
      data-preview={state}
      summary={row.head_summary}
      seed={row.id}
      layout={row.head_source_type === 'html' ? 'page' : 'text'}
      glyph={
        row.head_source_type === 'html' ? undefined : <FileText size={34} strokeWidth={1.25} />
      }
      sheetRef={sheetRef}
    >
      {children}
    </PageSheet>
  )
}

export function sketchKind(
  row: Partial<
    Pick<
      ArtifactRowData,
      'app' | 'content_kind' | 'presentation' | 'verifiable_numbers' | 'data_mode'
    >
  >,
): SketchKind {
  if (row.app) return 'app'
  if (row.content_kind === 'sheet') return 'sheet'
  if (row.presentation === 'start') return 'deck'
  if ((row.verifiable_numbers ?? 0) > 0 || (row.data_mode && row.data_mode !== 'none'))
    return 'report'
  return 'page'
}

function PlaceholderPreview({ row, next }: { row: ArtifactRowData; next: boolean }) {
  if (next)
    return (
      <div data-preview="placeholder" className="kind-sketch-frame">
        <KindSketch kind={sketchKind(row)} seed={row.id} title={row.title} />
      </div>
    )
  const generated = (row as ArtifactRowData & CoverFields).cover_url
  if (generated) return <CoverImage url={generated} title={row.title} next={false} />
  return (
    <div
      aria-hidden
      data-preview="placeholder"
      className={CLASSIC_FRAME.className}
      style={{ aspectRatio: `${FRAME_WIDTH} / ${FRAME_HEIGHT}`, ...CLASSIC_FRAME.style }}
    >
      <span
        className="tw:absolute tw:inset-0 tw:flex tw:items-center tw:justify-center"
        style={{ color: T.textMuted }}
      >
        <FileText size={28} strokeWidth={1.5} />
      </span>
    </div>
  )
}

function LivePreview({ row, api, next }: { row: ArtifactRowData; api: FiltersApi; next: boolean }) {
  const doc = next && isDocument(row)
  const frameWidth = doc ? DOC_WIDTH : FRAME_WIDTH
  const { dark } = useMotionEnv()
  const scheme = dark ? 'dark' : 'light'
  const box = useRef<HTMLDivElement | null>(null)
  const sheet = useRef<HTMLSpanElement | null>(null)
  const [frameHeight, setFrameHeight] = useState(FRAME_HEIGHT)
  const frame = useRef<HTMLIFrameElement | null>(null)
  const release = useRef<(() => void) | null>(null)
  const freeSlot = () => {
    release.current?.()
    release.current = null
  }
  const previewable = canPreview(row)
  const [near, setNear] = useState(false)
  const [live, setLive] = useState(false)
  const previewKey = `${row.id}@${row.head_version ?? ''}`
  const [deadKey, setDeadKey] = useState<string | null>(null)
  const dead = deadKey === previewKey
  const giveUpRef = useRef(() => {})
  giveUpRef.current = () => {
    setDeadKey(previewKey)
    setState('unavailable')
  }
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
      { rootMargin: '300px' },
    )
    load.observe(el)
    keep.observe(el)
    return () => {
      load.disconnect()
      keep.disconnect()
    }
  }, [previewable])

  useEffect(() => {
    if (!near || dead) return
    const leave = livePool.acquire(() => setLive(true))
    return () => {
      leave()
      setLive(false)
    }
  }, [near, dead])

  useEffect(() => {
    const el = doc ? sheet.current : box.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return
      const ratio = entry.contentRect.width / frameWidth
      setScale(ratio)
      if (doc && ratio > 0) setFrameHeight(Math.ceil(entry.contentRect.height / ratio))
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [doc, frameWidth])

  const version = row.head_version
  useEffect(() => {
    if (!previewable || dead) return
    if (!live || !version || !row.url) {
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
            giveUpRef.current()
            free()
            return
          }
          setSrc(
            `${row.url}/v/${version}/embed?c=${encodeURIComponent(code)}&inert=1&scheme=${scheme}`,
          )
        })
        .catch(() => {
          if (!cancelled) giveUpRef.current()
          free()
        })
    })
    return () => {
      cancelled = true
      window.clearTimeout(timer)
      release.current?.()
      release.current = null
    }
  }, [live, dead, previewable, version, row.id, row.url, api, scheme])

  useEffect(() => {
    if (!src) return
    const onMessage = (event: MessageEvent) => {
      if (event.source !== frame.current?.contentWindow) return
      if ((event.data as { type?: string } | null)?.type !== EMBED_GATE) return
      giveUpRef.current()
      freeSlot()
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [src])

  const shown = state === 'ready'
  const frameNode = src && state !== 'unavailable' && (
    <iframe
      ref={frame}
      src={src}
      title={`Preview of ${row.title || 'artifact'}`}
      tabIndex={-1}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      onLoad={() => {
        freeSlot()
        window.setTimeout(() => setState((s) => (s === 'loading' ? 'ready' : s)), REVEAL_DELAY_MS)
      }}
      style={{
        position: 'absolute',
        inset: 0,
        width: frameWidth,
        height: doc ? frameHeight : FRAME_HEIGHT,
        border: 0,
        transform: `scale(${scale})`,
        transformOrigin: '0 0',
        pointerEvents: 'none',
        opacity: shown ? 1 : 0,
        transition: 'opacity 200ms',
      }}
    />
  )
  if (doc)
    return (
      <div className="tw:relative tw:h-full">
        <DocSheet row={row} state={state} boxRef={box} sheetRef={sheet}>
          {frameNode}
        </DocSheet>
        {!shown && (
          <span aria-hidden className="tw:absolute tw:inset-0">
            <KindSketch kind={sketchKind(row)} seed={row.id} title={row.title} />
          </span>
        )}
      </div>
    )
  return (
    <div
      ref={box}
      aria-hidden
      inert
      data-preview={state}
      className={next ? 'tw:relative tw:overflow-hidden' : CLASSIC_FRAME.className}
      style={
        next
          ? { aspectRatio: PREVIEW_RATIO, background: T.surfaceDim }
          : { aspectRatio: `${FRAME_WIDTH} / ${FRAME_HEIGHT}`, ...CLASSIC_FRAME.style }
      }
    >
      {frameNode}
      {!shown &&
        (next ? (
          <span className="tw:absolute tw:inset-0">
            <KindSketch kind={sketchKind(row)} seed={row.id} title={row.title} />
          </span>
        ) : (
          <span
            className="tw:absolute tw:inset-0 tw:flex tw:items-center tw:justify-center"
            style={{ color: T.textMuted }}
          >
            <FileText size={28} strokeWidth={1.5} />
          </span>
        ))}
    </div>
  )
}
