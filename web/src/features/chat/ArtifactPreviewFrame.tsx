import { FileText } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink } from '../../patterns/AppLink'
import { LoadFailed } from '../../patterns/LoadFailed'
import { StateView } from '../../patterns/StateView'
import type { ArtifactsApi } from './artifactsApi'
import type { ArtifactResultItem } from './artifactResult'

const FRAME_WIDTH = 1280
const FRAME_HEIGHT = 720

type Preview = 'waiting' | 'loading' | 'ready' | 'unavailable' | 'failed'

export const ArtifactPreviewFrame = ({
  artifact,
  artifacts,
  onGone,
}: {
  artifact: ArtifactResultItem
  artifacts: ArtifactsApi
  onGone: () => void
}) => {
  const box = useRef<HTMLDivElement | null>(null)
  const frame = useRef<HTMLIFrameElement | null>(null)
  const [state, setState] = useState<Preview>('waiting')
  const [src, setSrc] = useState<string | null>(null)
  const [failure, setFailure] = useState<unknown>(null)
  const [round, setRound] = useState(0)

  useEffect(() => {
    const el = box.current
    if (!el) return
    let active = true
    const start = () => {
      setState('loading')
      artifacts.embedCode(artifact.id, artifact.version, 'embed').then(
        (minted) => {
          if (!active) return
          if (minted.ok && minted.code) {
            setSrc(
              `${artifact.url}/v/${artifact.version}/embed?c=${encodeURIComponent(minted.code)}&inert=1`,
            )
          } else if (!minted.ok && minted.status === 404) onGone()
          else if (!minted.ok && minted.status >= 500) {
            setFailure(new ApiError(`HTTP ${minted.status}`, minted.status))
            setState('failed')
          } else setState('unavailable')
        },
        (error: unknown) => {
          if (!active) return
          setFailure(error)
          setState('failed')
        },
      )
    }
    if (typeof IntersectionObserver === 'undefined') {
      start()
      return () => {
        active = false
      }
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return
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
  }, [artifact, artifacts, onGone, round])

  useEffect(() => {
    const el = box.current
    const inner = frame.current
    if (!el || !inner) return
    const fit = () => {
      inner.style.transform = `scale(${el.clientWidth / FRAME_WIDTH})`
    }
    fit()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(fit)
    observer.observe(el)
    return () => observer.disconnect()
  }, [src])

  return (
    <div
      ref={box}
      className="tw:relative tw:block tw:aspect-video tw:w-full tw:overflow-hidden tw:bg-muted"
    >
      {state === 'unavailable' && (
        <span className="tw:absolute tw:inset-0 tw:flex tw:items-center tw:justify-center tw:gap-2 tw:text-sm tw:text-muted-foreground">
          <FileText aria-hidden size={16} />
          Preview not available
        </span>
      )}
      {(state === 'waiting' || state === 'loading') && (
        <div className="tw:absolute tw:inset-0">
          <StateView state="loading" message="Loading the preview…" />
        </div>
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
          style={{ transformOrigin: 'top left', border: 0, pointerEvents: 'none' }}
          className="tw:absolute tw:left-0 tw:top-0"
          onLoad={() => setState('ready')}
        />
      )}
      <AppLink href={artifact.url} external externalMark={false} className="tw:absolute tw:inset-0">
        <span className="tw:sr-only">{`Open ${artifact.title}`}</span>
      </AppLink>
      {state === 'failed' && (
        <div className="tw:absolute tw:inset-0 tw:flex tw:items-center tw:justify-center tw:p-4">
          <LoadFailed
            what="the preview"
            query={{
              error: failure,
              refetch: () => {
                setFailure(null)
                setState('waiting')
                setRound((n) => n + 1)
              },
            }}
          />
        </div>
      )}
    </div>
  )
}
