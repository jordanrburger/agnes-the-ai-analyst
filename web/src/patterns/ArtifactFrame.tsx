import { Button } from '@keboola/design'
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { ArtifactCover } from './ArtifactCover'
import './ArtifactFrame.css'

const EMBED_GATE_MESSAGE = 'agnes-artifact-embed-gate'

export type ArtifactFrameState = 'loading' | 'ready' | 'blocked' | 'failed'

export interface ArtifactFrameProps {
  title: string
  seed: string
  load: () => Promise<string | null>
  loadKey: string
  openHref?: string | null
  note?: ReactNode
  className?: string
  bare?: boolean
  onFrame?: (frame: HTMLIFrameElement | null) => void
  style?: CSSProperties
  onState?: (state: ArtifactFrameState) => void
  sandbox?: string
  swap?: boolean
}

const REVEAL_DELAY_MS = 150

export function ArtifactFrame({
  title,
  seed,
  load,
  loadKey,
  openHref,
  note,
  className,
  bare = false,
  onFrame,
  style,
  onState,
  sandbox = 'allow-scripts',
  swap = false,
}: ArtifactFrameProps) {
  const frame = useRef<HTMLIFrameElement | null>(null)
  const box = useRef<HTMLDivElement | null>(null)
  const [src, setSrc] = useState<string | null>(null)
  const [next, setNext] = useState<string | null>(null)
  const [state, setState] = useState<ArtifactFrameState>('loading')
  const keep = useRef(false)
  keep.current = swap && src !== null && state === 'ready'
  const [reason, setReason] = useState<'sign_in' | 'password'>('sign_in')
  const loadRef = useRef(load)
  loadRef.current = load
  const onStateRef = useRef(onState)
  onStateRef.current = onState

  useEffect(() => {
    onStateRef.current?.(state)
  }, [state])

  useEffect(() => {
    let cancelled = false
    if (keep.current) {
      loadRef
        .current()
        .then((url) => {
          if (!cancelled) setNext(url)
        })
        .catch(() => {
          if (!cancelled) setNext(null)
        })
      return () => {
        cancelled = true
      }
    }
    setSrc(null)
    setNext(null)
    setState('loading')
    loadRef
      .current()
      .then((url) => {
        if (cancelled) return
        if (url) setSrc(url)
        else setState('failed')
      })
      .catch(() => {
        if (!cancelled) setState('failed')
      })
    return () => {
      cancelled = true
    }
  }, [loadKey])

  useEffect(() => {
    if (!src) return
    const onMessage = (event: MessageEvent) => {
      if (event.source !== frame.current?.contentWindow) return
      const data = event.data as { type?: string; reason?: string } | null
      if (data?.type !== EMBED_GATE_MESSAGE) return
      if (data.reason === 'unavailable') {
        setState('failed')
        return
      }
      setReason(data.reason === 'password' ? 'password' : 'sign_in')
      setState('blocked')
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [src])

  const shown = state === 'ready'
  const stopped = state === 'blocked' || state === 'failed'
  const active = next ?? src
  const docs = [src, next !== src ? next : null].filter((url): url is string => !!url)
  return (
    <div
      ref={box}
      className={['artifact-frame', className].filter(Boolean).join(' ')}
      data-state={state}
      data-bare={bare ? '' : undefined}
      style={style}
    >
      {!stopped &&
        docs.map((url) => {
          const leaving = next !== null && url !== next
          return (
            <iframe
              ref={(node) => {
                if (url !== active) return
                frame.current = node
                onFrame?.(node)
              }}
              key={url}
              src={url}
              title={title}
              className="artifact-frame__doc"
              sandbox={sandbox}
              referrerPolicy="no-referrer"
              data-shown={(shown && (url === src || !next)) || undefined}
              data-leaving={leaving || undefined}
              aria-hidden={url !== active || undefined}
              tabIndex={url !== active ? -1 : undefined}
              onLoad={() =>
                window.setTimeout(() => {
                  if (url === next) {
                    const held = document.activeElement
                    const focused =
                      held instanceof HTMLIFrameElement && !!box.current?.contains(held)
                    setSrc(url)
                    setNext(null)
                    if (focused) window.requestAnimationFrame(() => frame.current?.focus())
                  }
                  setState((s) => (s === 'loading' ? 'ready' : s))
                }, REVEAL_DELAY_MS)
              }
            />
          )
        })}
      {!shown && (
        <div className="artifact-frame__cover" aria-hidden={!stopped || undefined}>
          <ArtifactCover title={title} kind="page" seed={seed} />
        </div>
      )}
      {stopped && (
        <div className="artifact-frame__stop" role="status">
          <p className="artifact-frame__stop-text">
            {state === 'failed'
              ? 'The preview couldn’t load here.'
              : reason === 'password'
                ? 'It’s password-protected. Enter its password to read it.'
                : 'Open it once to sign in on the reader, then the preview shows here.'}
          </p>
          {openHref &&
            (state !== 'failed' && reason === 'password' ? (
              <Button variant="secondary" size="small" asChild>
                <a href={openHref}>Enter password</a>
              </Button>
            ) : (
              <Button variant="secondary" size="small" asChild>
                <a href={openHref} target="_blank" rel="noopener noreferrer">
                  Open
                </a>
              </Button>
            ))}
        </div>
      )}
      {note && shown && <div className="artifact-frame__note">{note}</div>}
    </div>
  )
}
