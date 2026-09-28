import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { DeckGoneError, type DeckPreview } from './api'
import { filesUrl, type DeckTarget } from './events'

type Props = {
  target: DeckTarget
  deck: DeckPreview | undefined
  error: Error | null
  onClose: () => void
  /** A slide image failed to load: the server's cache no longer holds it. */
  onSlideMissing: () => void
}

/** At most one reload per this long, so a slide that keeps failing cannot
 *  loop the fetch and re-render. */
export const SLIDE_RELOAD_THROTTLE_MS = 30_000

declare global {
  interface Window {
    openFilePreview?: (opts: Record<string, unknown>) => void
  }
}

export function DeckPreviewPane({ target, deck, error, onClose, onSlideMissing }: Props) {
  const [current, setCurrent] = useState(0)
  // Expanded = the pane covers the whole browser viewport, so a slide is read
  // at the size of the screen instead of the side column's. Full screen (the
  // Fullscreen API) is offered on top of it where the browser allows it.
  const [expanded, setExpanded] = useState(false)
  const [fullscreen, setFullscreen] = useState(false)
  const pane = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const expandButton = useRef<HTMLButtonElement>(null)
  // A failed refetch keeps the last good `deck` (React Query's behaviour).
  // Its slide URLs stay valid through a transient failure, but a deleted deck
  // drops them, so only that case hides the slides.
  const gone = error instanceof DeckGoneError
  const slides = !gone && deck?.status === 'ready' ? deck.slides : []
  // Back to slide 1 for another file or different content. A reload of the
  // same deck passes through `undefined` while it fetches and must keep the
  // place. The key alone is not enough: it hashes the bytes, so two files
  // with the same bytes share it.
  const shown = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (!deck?.key) return
    const identity = JSON.stringify([target.chatId, target.path, deck.key])
    if (identity === shown.current) return
    shown.current = identity
    setCurrent(0)
  }, [target.chatId, target.path, deck?.key])
  useEffect(() => {
    setExpanded(false)
  }, [target.path])
  // An automatic open (a turn just saved the deck) leaves focus where the user
  // is, which may be the composer mid-sentence. Only an explicit open moves it.
  useEffect(() => {
    if (!target.auto) heading.current?.focus()
  }, [target.path, target.auto])
  // The cache can evict an open deck to make room for others while the pane
  // still holds its slide URLs, which then 404. A fresh fetch re-renders it.
  const lastReload = useRef(0)
  const slideMissing = () => {
    const now = Date.now()
    if (now - lastReload.current < SLIDE_RELOAD_THROTTLE_MS) return
    lastReload.current = now
    onSlideMissing()
  }
  useEffect(() => {
    const sync = () => setFullscreen(document.fullscreenElement === pane.current)
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  // Nothing to enlarge without slides (still rendering, failed, or gone).
  const canExpand = slides.length > 0
  const isExpanded = expanded && canExpand

  const collapse = () => {
    if (document.fullscreenElement === pane.current) void document.exitFullscreen()
    setExpanded(false)
    // Same button, collapsed label: focus lands where the reader can undo it.
    expandButton.current?.focus()
  }
  const toggleExpanded = () => (isExpanded ? collapse() : setExpanded(true))
  const toggleFullscreen = () => {
    if (document.fullscreenElement === pane.current) void document.exitFullscreen()
    else void pane.current?.requestFullscreen()
  }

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
      // Esc steps back one level: an expanded pane shrinks before it closes.
      if (isExpanded) collapse()
      else onClose()
    } else if (e.key === 'Tab' && isExpanded) {
      // The expanded pane covers the page, so focus must not wander behind it.
      const focusable = pane.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not(:disabled), [tabindex="0"]',
      )
      const first = focusable?.[0]
      const last = focusable?.[focusable.length - 1]
      if (!first || !last) return
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault()
        first.focus()
      }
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
    <aside
      ref={pane}
      className={isExpanded ? 'deck-pane deck-pane--expanded' : 'deck-pane'}
      aria-label="Deck preview"
      role={isExpanded ? 'dialog' : undefined}
      aria-modal={isExpanded ? true : undefined}
      onKeyDown={onKeyDown}
    >
      <header className="deck-pane__head">
        <h2 className="deck-pane__title" ref={heading} tabIndex={-1} title={target.path}>
          {target.name}
        </h2>
        {slides.length > 0 && (
          <span className="deck-pane__count" aria-live="polite">
            {current + 1} / {slides.length}
          </span>
        )}
        {isExpanded && typeof document.documentElement.requestFullscreen === 'function' && (
          <button type="button" className="deck-pane__action" onClick={toggleFullscreen}>
            {fullscreen ? 'Exit full screen' : 'Full screen'}
          </button>
        )}
        <a className="deck-pane__action" href={filesUrl(target, 'download')} download={target.name}>
          Download
        </a>
        {canExpand && (
          <button
            type="button"
            ref={expandButton}
            className="deck-pane__icon"
            aria-label={isExpanded ? 'Shrink deck preview' : 'Enlarge deck preview'}
            aria-pressed={isExpanded}
            title={isExpanded ? 'Shrink (Esc)' : 'Enlarge'}
            onClick={toggleExpanded}
          >
            <span aria-hidden="true">{isExpanded ? '⤡' : '⤢'}</span>
          </button>
        )}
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
            <figure className="deck-pane__stage" onDoubleClick={toggleExpanded}>
              <img
                className="deck-pane__slide"
                src={slide.image_url}
                width={slide.width}
                height={slide.height}
                alt={`Slide ${slide.index} of ${slides.length}`}
                onError={slideMissing}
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
                        onError={slideMissing}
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
