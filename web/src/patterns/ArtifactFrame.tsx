import { Button } from '@keboola/design'
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { ArtifactCover } from './ArtifactCover'
import './ArtifactFrame.css'

const EMBED_GATE_MESSAGE = 'agnes-artifact-embed-gate'

export type ArtifactFrameState = 'loading' | 'ready' | 'blocked' | 'failed'

type GateReason = 'sign_in' | 'password' | 'no_access'

const GATE_TEXT: Record<GateReason, string> = {
  sign_in: 'Open it once to sign in on the reader, then the preview shows here.',
  password: 'It’s password-protected. Enter its password to read it.',
  no_access: 'It isn’t shared with you. Admin rights alone don’t open its content.',
}

export interface ArtifactFrameProps {
  title: string
  seed: string
  load: () => Promise<string | null>
  loadKey: string
  openHref?: string | null
  accessHref?: string | null
  note?: ReactNode
  className?: string
  bare?: boolean
  onFrame?: (frame: HTMLIFrameElement | null) => void
  style?: CSSProperties
  onState?: (state: ArtifactFrameState) => void
  sandbox?: string
}

const REVEAL_DELAY_MS = 150

export function ArtifactFrame({
  title,
  seed,
  load,
  loadKey,
  openHref,
  accessHref,
  note,
  className,
  bare = false,
  onFrame,
  style,
  onState,
  sandbox = 'allow-scripts',
}: ArtifactFrameProps) {
  const frame = useRef<HTMLIFrameElement | null>(null)
  const [src, setSrc] = useState<string | null>(null)
  const [state, setState] = useState<ArtifactFrameState>('loading')
  const [reason, setReason] = useState<GateReason>('sign_in')
  const loadRef = useRef(load)
  loadRef.current = load
  const onStateRef = useRef(onState)
  onStateRef.current = onState

  useEffect(() => {
    onStateRef.current?.(state)
  }, [state])

  useEffect(() => {
    let cancelled = false
    setSrc(null)
    setState('loading')
    loadRef
      .current()
      .then((next) => {
        if (cancelled) return
        if (next) setSrc(next)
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
      setReason(
        data.reason === 'password' || data.reason === 'no_access' ? data.reason : 'sign_in',
      )
      setState('blocked')
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [src])

  const shown = state === 'ready'
  const stopped = state === 'blocked' || state === 'failed'
  return (
    <div
      className={['artifact-frame', className].filter(Boolean).join(' ')}
      data-state={state}
      data-bare={bare ? '' : undefined}
      style={style}
    >
      {src && !stopped && (
        <iframe
          ref={(node) => {
            frame.current = node
            onFrame?.(node)
          }}
          key={src}
          src={src}
          title={title}
          className="artifact-frame__doc"
          sandbox={sandbox}
          referrerPolicy="no-referrer"
          data-shown={shown || undefined}
          onLoad={() =>
            window.setTimeout(
              () => setState((s) => (s === 'loading' ? 'ready' : s)),
              REVEAL_DELAY_MS,
            )
          }
        />
      )}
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
              : GATE_TEXT[reason]}
          </p>
          {state === 'blocked' && reason === 'no_access'
            ? accessHref && (
                <Button variant="secondary" size="small" asChild>
                  <AppLink href={accessHref}>Request access</AppLink>
                </Button>
              )
            : openHref &&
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
