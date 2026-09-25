import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { DeckGoneError, type DeckPreview } from './api'
import { filesUrl, type DeckTarget } from './events'

type Props = {
  target: DeckTarget
  deck: DeckPreview | undefined
  error: Error | null
  onClose: () => void
}

declare global {
  interface Window {
    openFilePreview?: (opts: Record<string, unknown>) => void
  }
}

export function DeckPreviewPane({ target, deck, error, onClose }: Props) {
  const [current, setCurrent] = useState(0)
  const heading = useRef<HTMLHeadingElement>(null)
  // A failed refetch keeps the last good `deck` (React Query's behaviour).
  // Its slide URLs stay valid through a transient failure, but a deleted deck
  // drops them, so only that case hides the slides.
  const gone = error instanceof DeckGoneError
  const slides = !gone && deck?.status === 'ready' ? deck.slides : []
  useEffect(() => {
    setCurrent(0)
  }, [deck?.key])
  useEffect(() => {
    heading.current?.focus()
  }, [target.path])

  const go = (to: number) => setCurrent(Math.max(0, Math.min(slides.length - 1, to)))
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'ArrowRight' || e.key === 'PageDown') {
      e.preventDefault()
      go(current + 1)
    } else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {
      e.preventDefault()
      go(current - 1)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      onClose()
    }
  }
  const showText = () =>
    window.openFilePreview?.({
      previewUrl: filesUrl(target, 'preview'),
      filename: target.name,
      downloadHref: filesUrl(target, 'download'),
      downloadName: target.name,
    })

  const slide = slides[current]
  return (
    <aside className="deck-pane" aria-label="Deck preview" onKeyDown={onKeyDown}>
      <header className="deck-pane__head">
        <h2 className="deck-pane__title" ref={heading} tabIndex={-1} title={target.path}>
          {target.name}
        </h2>
        {slides.length > 0 && (
          <span className="deck-pane__count" aria-live="polite">
            {current + 1} / {slides.length}
          </span>
        )}
        <a className="deck-pane__action" href={filesUrl(target, 'download')} download={target.name}>
          Download
        </a>
        <button
          type="button"
          className="deck-pane__icon"
          aria-label="Close deck preview"
          onClick={onClose}
        >
          ×
        </button>
      </header>

      <div className="deck-pane__body">
        {error && (gone || slides.length === 0) && (
          <p className="deck-pane__note" role="alert">
            {error.message}
          </p>
        )}
        {!error && (!deck || deck.status === 'rendering') && (
          <div className="deck-pane__stage deck-pane__stage--loading" role="status">
            <span className="deck-pane__spinner" aria-hidden="true" />
            <span>Rendering slides…</span>
          </div>
        )}
        {!error && deck && (deck.status === 'failed' || deck.status === 'too_large') && (
          <div className="deck-pane__note">
            <p>{deck.reason ?? 'This deck could not be rendered.'}</p>
            <button type="button" className="deck-pane__action" onClick={showText}>
              Show slide text
            </button>
          </div>
        )}
        {slide && (
          <>
            <figure className="deck-pane__stage">
              <img
                className="deck-pane__slide"
                src={slide.image_url}
                width={slide.width}
                height={slide.height}
                alt={`Slide ${slide.index} of ${slides.length}`}
              />
            </figure>
            <nav className="deck-pane__nav" aria-label="Slides">
              <button
                type="button"
                className="deck-pane__icon"
                aria-label="Previous slide"
                disabled={current === 0}
                onClick={() => go(current - 1)}
              >
                ‹
              </button>
              <ol className="deck-pane__strip">
                {slides.map((s, i) => (
                  <li key={s.index}>
                    <button
                      type="button"
                      className="deck-pane__thumb"
                      aria-label={`Go to slide ${s.index}`}
                      aria-current={i === current ? 'true' : undefined}
                      onClick={() => go(i)}
                    >
                      <img
                        src={s.image_url}
                        alt=""
                        loading="lazy"
                        width={s.width}
                        height={s.height}
                      />
                    </button>
                  </li>
                ))}
              </ol>
              <button
                type="button"
                className="deck-pane__icon"
                aria-label="Next slide"
                disabled={current === slides.length - 1}
                onClick={() => go(current + 1)}
              >
                ›
              </button>
            </nav>
            {deck?.truncated && (
              <p className="deck-pane__note">
                Showing the first {slides.length} of {deck.slide_total} slides.
              </p>
            )}
          </>
        )}
      </div>
    </aside>
  )
}
