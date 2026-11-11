import { FileText } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { ArtifactCover, SpaceStack } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import { useEffect, useRef, useState } from 'react'
import { T } from './styles'
import type { ArtifactRowData } from './types'
import { KEYS, type FiltersApi } from './api'

const FRAME_WIDTH = 1280
const FRAME_HEIGHT = 800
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
  cover_source?: 'author' | 'extracted' | 'generated'
  cover_url?: string
}

export function coverImageUrl(row: ArtifactRowData): string | null {
  const { cover_source, cover_url } = row as ArtifactRowData & CoverFields
  if (!cover_url) return null
  return cover_source === 'author' || cover_source === 'extracted' ? cover_url : null
}

type State = 'waiting' | 'loading' | 'ready' | 'unavailable'

export function ArtifactPreview({
  row,
  api,
  staticOnly = false,
}: {
  row: ArtifactRowData
  api: FiltersApi
  staticOnly?: boolean
}) {
  const next = useLookNext()
  if (row.is_space) return <SpaceCover row={row} api={api} />
  const cover = coverImageUrl(row)
  if (cover) return <CoverImage url={cover} title={row.title} next={next} />
  if (staticOnly) return <PlaceholderPreview row={row} next={next} />
  return <LivePreview row={row} api={api} next={next} />
}

function SpaceCover({
  row,
  api,
  ratio = PREVIEW_RATIO,
}: {
  row: ArtifactRowData
  api: FiltersApi
  ratio?: string
}) {
  const members = useQuery({
    queryKey: [...KEYS.all, 'space-stack', row.id],
    queryFn: () => api.spaceMembers(row.id),
    enabled: (row.space_member_count ?? 0) > 0,
    staleTime: 60_000,
  })
  const count = row.space_member_count ?? 0
  const loading = members.isPending && count > 0
  const covers = loading
    ? Array.from({ length: Math.min(count, 3) }, (_, index) => ({
        id: `pending-${index}`,
        title: '',
      }))
    : (members.data?.data ?? [])
        .slice(0, 3)
        .map((member) => ({ id: member.id, title: member.title }))
  return <SpaceStack covers={covers} ratio={ratio} loading={loading} />
}

const CLASSIC_FRAME = {
  className: 'tw:relative tw:overflow-hidden tw:rounded-md',
  style: { border: `1px solid ${T.border}`, background: T.surfaceDim },
}

function CoverImage({
  url,
  title,
  next,
}: {
  url: string
  title: string | null | undefined
  next: boolean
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
        srcSet={`${url}&w=480 480w, ${url} 1200w`}
        sizes="(max-width: 640px) 100vw, 33vw"
        alt={title || 'Artifact cover'}
        width={1200}
        height={630}
        loading="lazy"
        decoding="async"
        className={next ? 'artifact-cover-image' : undefined}
        style={
          next
            ? {
                display: 'block',
                width: '100%',
                height: '100%',
                objectFit: 'contain',
                objectPosition: 'center',
              }
            : { display: 'block', width: '100%', height: '100%', objectFit: 'cover' }
        }
      />
    </div>
  )
}

function PlaceholderPreview({ row, next }: { row: ArtifactRowData; next: boolean }) {
  return (
    <div
      aria-hidden
      data-preview="placeholder"
      className={next ? 'tw:relative tw:overflow-hidden' : CLASSIC_FRAME.className}
      style={
        next
          ? { aspectRatio: PREVIEW_RATIO, background: T.surfaceDim }
          : { aspectRatio: `${FRAME_WIDTH} / ${FRAME_HEIGHT}`, ...CLASSIC_FRAME.style }
      }
    >
      {next ? (
        <span className="tw:absolute tw:inset-0">
          <ArtifactCover title={row.title || 'Untitled artifact'} kind="page" seed={row.id} />
        </span>
      ) : (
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

function LivePreview({ row, api, next }: { row: ArtifactRowData; api: FiltersApi; next: boolean }) {
  const box = useRef<HTMLDivElement | null>(null)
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
          setSrc(`${row.url}/v/${version}/embed?c=${encodeURIComponent(code)}&inert=1`)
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
  }, [live, dead, previewable, version, row.id, row.url, api])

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
      {!shown &&
        (next ? (
          <span className="tw:absolute tw:inset-0">
            <ArtifactCover title={row.title || 'Untitled artifact'} kind="page" seed={row.id} />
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
