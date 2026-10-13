import { Button } from '@keboola/design'
import { ExternalLink, FileText } from '@keboola/design/icons'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { ArtifactItem } from './events'

const FRAME_WIDTH = 1280
const FRAME_HEIGHT = 720

type Preview = 'waiting' | 'loading' | 'ready' | 'unavailable'
type Lifecycle = 'live' | 'undone' | 'gone'

async function call(path: string, method: string, body?: unknown) {
  const res = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw Object.assign(new Error(String(res.status)), { status: res.status })
  const payload = await res.text()
  return payload ? JSON.parse(payload) : null
}

function audienceLabel(a: ArtifactItem) {
  if (a.visibility === 'public') return 'Anyone with the link'
  if (a.created && a.audience !== 'everyone') return 'Only you'
  return ''
}

function PreviewFrame({ artifact, onGone }: { artifact: ArtifactItem; onGone: () => void }) {
  const box = useRef<HTMLAnchorElement>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const [state, setState] = useState<Preview>('waiting')
  const [src, setSrc] = useState<string | null>(null)

  useEffect(() => {
    const el = box.current
    if (!el) return
    let active = true
    const start = () => {
      setState('loading')
      call(`/api/artifacts/${encodeURIComponent(artifact.id)}/embed-codes`, 'POST', {
        versions: [artifact.version],
      })
        .then((res: { codes?: Record<string, string> } | null) => {
          if (!active) return
          const code = res?.codes?.[String(artifact.version)]
          if (code)
            setSrc(`${artifact.url}/v/${artifact.version}/embed?c=${encodeURIComponent(code)}`)
          else setState('unavailable')
        })
        .catch((err: { status?: number }) => {
          if (!active) return
          if (err.status === 404) onGone()
          else setState('unavailable')
        })
    }
    if (typeof IntersectionObserver === 'undefined') {
      start()
      return () => {
        active = false
      }
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return
        observer.disconnect()
        start()
      },
      { rootMargin: '400px 0px' },
    )
    observer.observe(el)
    return () => {
      active = false
      observer.disconnect()
    }
  }, [artifact, onGone])

  useEffect(() => {
    const fit = () => {
      if (!box.current || !frame.current) return
      frame.current.style.transform = `scale(${box.current.clientWidth / FRAME_WIDTH})`
    }
    fit()
    if (typeof ResizeObserver === 'undefined' || !box.current) return
    const observer = new ResizeObserver(fit)
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [src])

  return (
    <a
      ref={box}
      className="artifact-result__frame"
      href={artifact.url}
      target="_blank"
      rel="noopener"
      aria-label={`Open ${artifact.title}`}
      data-state={state}
    >
      {state !== 'ready' && (
        <span className="artifact-result__placeholder">
          <FileText aria-hidden />
          {state === 'unavailable' ? 'Preview not available' : 'Loading preview…'}
        </span>
      )}
      {src && (
        <iframe
          ref={frame}
          src={src}
          title={`Preview of ${artifact.title}`}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          tabIndex={-1}
          aria-hidden
          width={FRAME_WIDTH}
          height={FRAME_HEIGHT}
          onLoad={() => setState('ready')}
        />
      )}
    </a>
  )
}

type Props = { artifact: ArtifactItem; undoable: boolean }

export function ArtifactResult({ artifact, undoable }: Props) {
  const [lifecycle, setLifecycle] = useState<Lifecycle>('live')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [mount, setMount] = useState(0)
  const markGone = useCallback(() => setLifecycle('gone'), [])

  const undo = async () => {
    setBusy(true)
    setError(null)
    try {
      await call(`/api/artifacts/${encodeURIComponent(artifact.id)}`, 'DELETE')
      setLifecycle('undone')
    } catch {
      setError('Could not move it to the trash. Try again, or delete it from Artifacts.')
    } finally {
      setBusy(false)
    }
  }

  const restore = async () => {
    setBusy(true)
    setError(null)
    try {
      await call(`/api/artifacts/${encodeURIComponent(artifact.id)}/restore`, 'POST')
      setLifecycle('live')
      setMount((m) => m + 1)
    } catch {
      setError('Could not restore it. Try again from Artifacts, Trash.')
    } finally {
      setBusy(false)
    }
  }

  const meta =
    lifecycle === 'undone'
      ? 'Moved to the trash'
      : lifecycle === 'gone'
        ? 'No longer available'
        : [
            artifact.created ? 'New artifact' : `Version ${artifact.version}`,
            audienceLabel(artifact),
          ]
            .filter(Boolean)
            .join(' · ')

  return (
    <section
      className={`artifact-result${artifact.created ? '' : ' artifact-result--compact'}`}
      data-lifecycle={lifecycle}
    >
      {artifact.created && lifecycle === 'live' && (
        <PreviewFrame key={mount} artifact={artifact} onGone={markGone} />
      )}
      <div className="artifact-result__bar">
        <div className="artifact-result__text">
          {lifecycle === 'gone' ? (
            <span className="artifact-result__title">{artifact.title}</span>
          ) : (
            <a
              className="artifact-result__title"
              href={artifact.url}
              target="_blank"
              rel="noopener"
            >
              {artifact.title}
            </a>
          )}
          <span className="artifact-result__meta">{meta}</span>
          {error && <span className="artifact-result__error">{error}</span>}
        </div>
        <div className="artifact-result__actions">
          {lifecycle === 'live' && (
            <Button asChild variant="secondary" size="small">
              <a href={artifact.url} target="_blank" rel="noopener">
                <ExternalLink aria-hidden />
                Open
              </a>
            </Button>
          )}
          {lifecycle === 'live' && artifact.created && undoable && (
            <Button
              variant="invisible"
              size="small"
              onClick={undo}
              disabled={busy}
              title="Move it to the trash. You can restore it."
            >
              Undo
            </Button>
          )}
          {lifecycle === 'live' && !artifact.created && (
            <Button asChild variant="invisible" size="small">
              <a
                href={`/artifacts/${encodeURIComponent(artifact.id)}#pd-versions`}
                target="_blank"
                rel="noopener"
              >
                Versions
              </a>
            </Button>
          )}
          {lifecycle === 'undone' && (
            <Button variant="secondary" size="small" onClick={restore} disabled={busy}>
              Restore
            </Button>
          )}
        </div>
      </div>
    </section>
  )
}
