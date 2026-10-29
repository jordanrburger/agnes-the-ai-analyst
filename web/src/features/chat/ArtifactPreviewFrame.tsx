import { Skeleton } from '@keboola/design'
import { FileText } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { AppLink } from '../../patterns/AppLink'
import type { ArtifactsApi } from './artifactsApi'
import type { ArtifactResultItem } from './artifactResult'

const FRAME_WIDTH = 1280
const FRAME_HEIGHT = 720

type Preview = 'waiting' | 'loading' | 'ready' | 'unavailable'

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
              `${artifact.url}/v/${artifact.version}/embed?c=${encodeURIComponent(minted.code)}`,
            )
          } else if (!minted.ok && minted.status === 404) onGone()
          else setState('unavailable')
        },
        () => {
          if (active) setState('unavailable')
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
  }, [artifact, artifacts, onGone])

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
      {state !== 'ready' && state !== 'unavailable' && (
        <Skeleton className="tw:absolute tw:inset-0 tw:h-full tw:w-full" />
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
      <AppLink
        href={artifact.url}
        target="_blank"
        rel="noopener"
        className="tw:absolute tw:inset-0"
      >
        <span className="tw:sr-only">{`Open ${artifact.title}`}</span>
      </AppLink>
    </div>
  )
}
