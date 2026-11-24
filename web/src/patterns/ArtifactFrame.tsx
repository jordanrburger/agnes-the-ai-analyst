import { Button } from '@keboola/design'
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { AppLink } from './AppLink'
import { ArtifactCover } from './ArtifactCover'
import './ArtifactFrame.css'

const EMBED_GATE_MESSAGE = 'agnes-artifact-embed-gate'

export type ArtifactFrameState = 'loading' | 'ready' | 'blocked' | 'failed'

export interface PreparedFrame {
  adopt: (slot: HTMLElement) => HTMLIFrameElement | null
  src: () => string | null
}

type GateReason = 'sign_in' | 'password' | 'no_access'

const GATE_TEXT: Record<GateReason, string> = {
  sign_in: 'Open it once to sign in on the reader, then the preview shows here.',
  password: 'It’s password-protected. Enter its password to read it.',
  no_access: 'It isn’t shared with you. Only people it’s shared with can read it.',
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
  prepared?: PreparedFrame | null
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
  prepared = null,
}: ArtifactFrameProps) {
  const frame = useRef<HTMLIFrameElement | null>(null)
  const [src, setSrc] = useState<string | null>(null)
  const [state, setState] = useState<ArtifactFrameState>('loading')
  const [reason, setReason] = useState<GateReason>('sign_in')
  const loadRef = useRef(load)
  loadRef.current = load
  const onStateRef = useRef(onState)
  onStateRef.current = onState
  const slot = useRef<HTMLDivElement | null>(null)
  const preparedRef = useRef(prepared)
  preparedRef.current = prepared
  const onFrameRef = useRef(onFrame)
  onFrameRef.current = onFrame
  const adoptedKey = useRef<string | null>(null)
  const fromPrepared = useRef(false)
  const spare = useRef<{ key: string; src: string } | null>(null)
  const [adopted, setAdopted] = useState(false)
  const [retry, setRetry] = useState(0)

  useLayoutEffect(() => {
    const node = slot.current ? preparedRef.current?.adopt(slot.current) : null
    if (!node) {
      slot.current?.replaceChildren()
      adoptedKey.current = null
      setAdopted(false)
      return
    }
    adoptedKey.current = loadKey
    fromPrepared.current = true
    frame.current = node
    onFrameRef.current?.(node)
    setSrc(null)
    setAdopted(true)
    setState('ready')
    return () => {
      frame.current = null
      onFrameRef.current?.(null)
    }
  }, [loadKey])

  useLayoutEffect(() => {
    if (adopted && frame.current) frame.current.title = title
  }, [adopted, title])

  useEffect(() => {
    onStateRef.current?.(state)
  }, [state])

  useEffect(() => {
    if (adoptedKey.current === loadKey) return
    let cancelled = false
    setState('loading')
    if (retry > 0) spare.current = null
    else if (spare.current?.key !== loadKey) {
      const ready = preparedRef.current?.src() ?? null
      spare.current = ready === null ? null : { key: loadKey, src: ready }
    }
    fromPrepared.current = spare.current !== null
    setSrc(spare.current?.src ?? null)
    if (spare.current) return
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
  }, [loadKey, retry])

  useLayoutEffect(() => {
    if (!src && !adopted) return
    const onMessage = (event: MessageEvent) => {
      if (event.source !== frame.current?.contentWindow) return
      const data = event.data as { type?: string; reason?: string } | null
      if (data?.type !== EMBED_GATE_MESSAGE) return
      if (fromPrepared.current) {
        fromPrepared.current = false
        adoptedKey.current = null
        frame.current = null
        slot.current?.replaceChildren()
        setAdopted(false)
        setRetry((n) => n + 1)
        return
      }
      if (data.reason === 'unavailable') {
        setState('failed')
        return
      }
      setReason(data.reason === 'password' || data.reason === 'no_access' ? data.reason : 'sign_in')
      setState('blocked')
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [src, adopted])

  const shown = state === 'ready'
  const stopped = state === 'blocked' || state === 'failed'
  return (
    <div
      className={['artifact-frame', className].filter(Boolean).join(' ')}
      data-state={state}
      data-bare={bare ? '' : undefined}
      style={style}
    >
      {prepared && !stopped && <div ref={slot} className="artifact-frame__slot" />}
      {src && !adopted && !stopped && (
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
            {state === 'failed' ? 'The preview couldn’t load here.' : GATE_TEXT[reason]}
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
