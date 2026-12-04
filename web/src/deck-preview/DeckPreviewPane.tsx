import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { DeckGoneError, type DeckPreview } from './api'
import { FILE_PREVIEW, filesUrl, type DeckRef, type DeckTarget } from './events'
import { pluralize } from '../patterns/pluralize'
import { useBrand } from '../brand'

/** Below this width the pane is already a full-screen sheet (chat.css). */
export const SMALL_SCREEN_QUERY = '(max-width: 768px)'

export function smallScreen(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia(SMALL_SCREEN_QUERY).matches
}

type Props = {
  target: DeckTarget
  deck: DeckPreview | undefined
  error: Error | null
  onClose: () => void
  /** A slide image failed to load: the server's cache no longer holds it. */
  onSlideMissing: () => void
  /** Ask the server to render the deck again after a failure of its own. */
  onRetry: () => void
  /** Show another deck of the same chat (the header's deck switcher). */
  onSwitch: (deck: DeckRef) => void
  active?: boolean
}

/** At most one reload per this long, so a slide that keeps failing cannot
 *  loop the fetch and re-render. */
export const SLIDE_RELOAD_THROTTLE_MS = 30_000
/** How long a render may run before the pane says it is taking a while. */
export const SLOW_RENDER_MS = 8_000

// Lucide paths (the icon set the rest of the chat uses, see chat_icons.js),
// inline because the page's sprite has no maximize/minimize/presentation.
const ICONS = {
  x: (
    <>
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </>
  ),
  expand: (
    <>
      <path d="M15 3h6v6" />
      <path d="M9 21H3v-6" />
      <path d="m21 3-7 7" />
      <path d="m3 21 7-7" />
    </>
  ),
  shrink: (
    <>
      <path d="M4 14h6v6" />
      <path d="M20 10h-6V4" />
      <path d="m14 10 7-7" />
      <path d="m3 21 7-7" />
    </>
  ),
  present: (
    <>
      <path d="M2 3h20" />
      <path d="M21 3v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3" />
      <path d="m7 21 5-5 5 5" />
    </>
  ),
  download: (
    <>
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <path d="m7 10 5 5 5-5" />
      <path d="M12 15V3" />
    </>
  ),
  left: <path d="m15 18-6-6 6-6" />,
  right: <path d="m9 18 6-6-6-6" />,
  down: <path d="m6 9 6 6 6-6" />,
  alert: (
    <>
      <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
      <path d="M12 9v4" />
      <path d="M12 17h.01" />
    </>
  ),
} satisfies Record<string, ReactNode>

function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg
      className="deck-pane__svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {ICONS[name]}
    </svg>
  )
}

// Hints use the page's shared fast tooltip (`data-tip`, js/components/
// tooltip.js), not `title`: the native bubble arrives after the OS delay
// (600ms+) in the OS's own style, and it is the only label an icon button has.

/** Keys typed here belong to the field, never to the slides. */
function isTypingTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false
  return el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)
}

/** Inside something the reader scrolls sideways (a wide result table, a code
 *  block)? The browser gives ←/→ to the last-clicked scroll area, and an
 *  analysis chat is full of those, so the arrows stay theirs. */
function inSideScroller(el: Element | null): boolean {
  for (let n = el; n && n !== document.body; n = n.parentElement) {
    if (n.scrollWidth > n.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(n).overflowX))
      return true
  }
  return false
}

function popupListbox(list: HTMLElement): boolean {
  if (list.closest('[data-radix-popper-content-wrapper]')) return true
  if (!list.id) return false
  const owner = document.querySelector(`[aria-controls="${CSS.escape(list.id)}"]`)
  return owner?.getAttribute('aria-expanded') === 'true'
}

/** Open dialogs and menus keep their keys. The page keeps its overlays in the
 *  DOM, hidden, so only a visible one counts. */
function overlayOpen(except: Element): boolean {
  const open = document.querySelectorAll<HTMLElement>(
    '[aria-modal="true"], dialog[open], [role="menu"], [role="listbox"]',
  )
  for (const o of open) {
    if (o.getAttribute('role') === 'listbox' && !popupListbox(o)) continue
    if (!except.contains(o) && o.getClientRects().length > 0) return true
  }
  return false
}

export function DeckPreviewPane({
  target,
  deck,
  error,
  onClose,
  onSlideMissing,
  onRetry,
  onSwitch,
  active = true,
}: Props) {
  const brand = useBrand()
  const [current, setCurrent] = useState(0)
  // Expanded = the pane covers the whole browser viewport, so a slide is read
  // at the size of the screen instead of the side column's. Full screen (the
  // Fullscreen API) goes one step further, from either size.
  const [expanded, setExpanded] = useState(false)
  const [fullscreen, setFullscreen] = useState(false)
  const [slow, setSlow] = useState(false)
  const pane = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const expandButton = useRef<HTMLButtonElement>(null)
  const thumbs = useRef<HTMLOListElement>(null)
  // A failed refetch keeps the last good `deck` (React Query's behaviour).
  // Its slide URLs stay valid through a transient failure, but a deleted deck
  // drops them, so only that case hides the slides.
  const gone = error instanceof DeckGoneError
  const slides = !gone && deck?.status === 'ready' ? deck.slides : []
  // The deck's real length: the counter must not say 60 of a 72-slide deck.
  const total = Math.max(deck?.slide_total ?? 0, slides.length)
  const hidden = total - slides.length
  const rendering = !error && (!deck || deck.status === 'rendering')
  const failed = !error && deck && (deck.status === 'failed' || deck.status === 'too_large')
  // Every way the slides can be missing gets the same shape: what happened, in
  // the reader's words, and the next step that can actually work there.
  const problem: {
    title: string
    text: string
    download: boolean
    retry: boolean
    showText: boolean
  } | null = gone
    ? {
        title: 'This deck is no longer in the chat',
        text: `The file was removed from the session. Ask ${brand.full} to create it again.`,
        download: false,
        retry: false,
        showText: false,
      }
    : error && slides.length === 0
      ? {
          title: "Couldn't load the preview",
          text: 'Something went wrong on the way. Try again, or download the file and open it in PowerPoint.',
          download: true,
          retry: true,
          showText: false,
        }
      : failed
        ? {
            title: "Couldn't show the slides",
            text: `${deck.reason ?? `${brand.full} couldn't read this file.`} ${
              deck.can_retry
                ? 'Try again, or download it and open it in PowerPoint.'
                : deck.status === 'too_large'
                  ? 'Download it to open it in PowerPoint.'
                  : deck.text_preview
                    ? 'You can read the slide text here, or download it and open it in PowerPoint.'
                    : `Download it to check it in PowerPoint, or ask ${brand.full} to save it again.`
            }`,
            download: true,
            retry: !!deck.can_retry,
            showText: !!deck.text_preview,
          }
        : null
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
  // A new open starts in the side pane. Switching decks inside the pane is
  // not a new open: the reader keeps the view (and the switcher keeps focus,
  // which matters where arrow keys on a closed <select> change its value).
  useEffect(() => {
    setExpanded(false)
  }, [target.openId])
  // An automatic open (a turn just saved the deck) leaves focus where the user
  // is, which may be the composer mid-sentence. Only an explicit open moves it.
  // Keyed on the open alone; `auto` is read from the open that set it.
  const autoOpen = useRef(target.auto)
  autoOpen.current = target.auto
  useEffect(() => {
    if (!autoOpen.current) heading.current?.focus()
  }, [target.openId])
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
  // A render that runs long says so, instead of spinning with no end in sight.
  useEffect(() => {
    setSlow(false)
    if (!rendering) return
    const timer = window.setTimeout(() => setSlow(true), SLOW_RENDER_MS)
    return () => window.clearTimeout(timer)
  }, [rendering, target.path])
  // Paging keeps the current thumbnail in view, in the grid and in the strip.
  // Only the thumbnails' own box scrolls: scrollIntoView would also scroll
  // every ancestor, the page included, and slide the app bar out of view.
  useEffect(() => {
    const el = thumbs.current?.querySelector<HTMLElement>('[aria-current="true"]')
    const box = thumbs.current?.parentElement
    if (!el || !box) return
    const t = el.getBoundingClientRect()
    const b = box.getBoundingClientRect()
    if (t.top < b.top) box.scrollTop -= b.top - t.top
    else if (t.bottom > b.bottom) box.scrollTop += t.bottom - b.bottom
    if (t.left < b.left) box.scrollLeft -= b.left - t.left
    else if (t.right > b.right) box.scrollLeft += t.right - b.right
  }, [current, expanded])

  // Nothing to enlarge without slides (still rendering, failed, or gone).
  const canExpand = slides.length > 0
  const isExpanded = expanded && canExpand
  const canFullscreen =
    canExpand && typeof document.documentElement.requestFullscreen === 'function'

  // After shrinking, focus lands on Enlarge, where the reader can undo it. The
  // button only exists in the side pane, so this waits for that render.
  const refocusExpand = useRef(false)
  useEffect(() => {
    if (isExpanded || !refocusExpand.current) return
    refocusExpand.current = false
    expandButton.current?.focus()
  }, [isExpanded])
  const collapse = () => {
    if (document.fullscreenElement === pane.current) void document.exitFullscreen()
    refocusExpand.current = true
    setExpanded(false)
  }
  const expand = () => {
    // On a phone the sheet is already the whole screen; the enlarged layout
    // would only shrink the slide into a bigger mat.
    if (smallScreen()) return
    setExpanded(true)
    // Keys go to the pane from here on, wherever the pointer left focus.
    pane.current?.focus()
  }
  const toggleFullscreen = () => {
    if (document.fullscreenElement === pane.current) {
      void document.exitFullscreen()
      return
    }
    // Present from the side pane as well: full screen shows the expanded
    // layout, and leaving it lands on the expanded view, one Esc from the pane.
    setExpanded(true)
    pane.current?.requestFullscreen?.()?.catch(() => undefined)
  }

  const go = (to: number) => setCurrent(Math.max(0, Math.min(slides.length - 1, to)))
  // Paging and Esc are the pane's while it is open, not only while focus is
  // inside it: a click on the slide, or on the chat beside it, used to leave
  // the keys with nobody listening. Typing in the composer, and any dialog or
  // menu open over the page, keep their keys.
  const latest = useRef({ current, isExpanded, count: slides.length, collapse, close: onClose })
  latest.current = { current, isExpanded, count: slides.length, collapse, close: onClose }
  useEffect(() => {
    if (!active) return
    // Focus lands on <body> after a click on plain content, so the last
    // pointer-down says where the reader actually is.
    let lastPointer: Element | null = null
    const onPointer = (e: PointerEvent) => {
      lastPointer = e.target instanceof Element ? e.target : null
    }
    const onDocKey = (e: globalThis.KeyboardEvent) => {
      // Shift+arrows select text; leave them alone.
      if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return
      const el = pane.current
      if (!el || el.contains(e.target as Node)) return // the pane's own handler has it
      if (isTypingTarget(e.target) || overlayOpen(el)) return
      const now = latest.current
      const arrow = e.key === 'ArrowRight' || e.key === 'ArrowLeft'
      if (arrow && !now.isExpanded) {
        const at =
          e.target instanceof Element && e.target !== document.body ? e.target : lastPointer
        if (inSideScroller(at)) return
      }
      if (e.key === 'ArrowRight' && now.count > 0) {
        e.preventDefault()
        setCurrent(Math.min(now.count - 1, now.current + 1))
      } else if (e.key === 'ArrowLeft' && now.count > 0) {
        e.preventDefault()
        setCurrent(Math.max(0, now.current - 1))
      } else if (e.key === 'Escape') {
        // Esc steps back from wherever the reader is, like the arrows page from
        // there — except where it belongs to something else: a field, an open
        // menu or dialog (both returned above), or a focused control of the
        // page, whose own Esc handling comes first.
        if (!now.isExpanded && e.target !== document.body) return
        e.preventDefault()
        if (now.isExpanded) now.collapse()
        else now.close()
      }
    }
    document.addEventListener('pointerdown', onPointer, true)
    document.addEventListener('keydown', onDocKey)
    return () => {
      document.removeEventListener('pointerdown', onPointer, true)
      document.removeEventListener('keydown', onDocKey)
    }
  }, [active])

  const onKeyDown = (e: KeyboardEvent) => {
    if (isTypingTarget(e.target)) return
    // Modified keys are the browser's and the OS's (Shift+arrows select text),
    // the same rule the page-level handler follows; Shift+Tab still traps.
    if (e.altKey || e.ctrlKey || e.metaKey || (e.shiftKey && e.key !== 'Tab')) return
    if (e.key === 'ArrowRight' || e.key === 'PageDown') {
      e.preventDefault()
      go(current + 1)
    } else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {
      e.preventDefault()
      go(current - 1)
    } else if (e.key === 'Home' && slides.length) {
      e.preventDefault()
      go(0)
    } else if (e.key === 'End' && slides.length) {
      e.preventDefault()
      go(slides.length - 1)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      // Esc steps back one level: an expanded pane shrinks before it closes.
      if (isExpanded) collapse()
      else onClose()
    } else if (e.key === 'Tab' && isExpanded) {
      // The expanded pane covers the page, so focus must not wander behind it.
      const focusable = pane.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not(:disabled), select, [tabindex="0"]',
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
    document.dispatchEvent(
      new CustomEvent(FILE_PREVIEW, {
        detail: {
          previewUrl: filesUrl(target, 'preview'),
          filename: target.name,
          downloadHref: filesUrl(target, 'download'),
          downloadName: target.name,
        },
      }),
    )

  const decks = target.decks && target.decks.length > 1 ? target.decks : null
  const downloadHref = filesUrl(target, 'download')
  const slide = slides[current]

  return (
    <aside
      ref={pane}
      className={isExpanded ? 'deck-pane deck-pane--expanded' : 'deck-pane'}
      aria-label="Deck preview"
      role={isExpanded ? 'dialog' : undefined}
      aria-modal={isExpanded ? true : undefined}
      // Focusable, so a click anywhere in the pane hands it the keys.
      tabIndex={-1}
      onKeyDown={onKeyDown}
    >
      <header className="deck-pane__head">
        <div className="deck-pane__heading">
          <span className="deck-pane__type" aria-hidden="true">
            PPTX
          </span>
          <div className="deck-pane__titles">
            <h2 className="deck-pane__title" ref={heading} tabIndex={-1} data-tip={target.path}>
              {decks ? (
                <span className="deck-pane__switch">
                  <select
                    aria-label={`Deck, ${decks.length} in this chat`}
                    value={target.path}
                    onChange={(e) => {
                      const next = decks.find((d) => d.path === e.target.value)
                      if (next) onSwitch(next)
                    }}
                  >
                    {decks.map((d) => (
                      <option key={d.path} value={d.path}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                  <Icon name="down" />
                </span>
              ) : (
                target.name
              )}
            </h2>
            {(total > 0 || decks) && (
              <span className="deck-pane__meta">
                {total > 0 && pluralize(total, 'slide')}
                {total > 0 && decks && ' · '}
                {decks && `${decks.length} decks in this chat`}
              </span>
            )}
          </div>
        </div>
        <div className="deck-pane__tools">
          {/* When the slides are missing, the state below carries Download as its
              main action (or there is no file left to download); a second copy
              up here would only compete with it. */}
          {!problem && (
            <a
              className="deck-pane__button"
              href={downloadHref}
              download={target.name}
              aria-label="Download"
              data-tip={`Download ${target.name}`}
            >
              <Icon name="download" />
              <span className="deck-pane__label">Download</span>
            </a>
          )}
          {canFullscreen && (
            <button
              type="button"
              className="deck-pane__icon"
              aria-label={fullscreen ? 'Exit full screen' : 'Present full screen'}
              data-tip={fullscreen ? 'Exit full screen (Esc)' : 'Present full screen'}
              onClick={toggleFullscreen}
            >
              <Icon name="present" />
            </button>
          )}
          {canExpand && !isExpanded && (
            <button
              type="button"
              ref={expandButton}
              className="deck-pane__icon deck-pane__expand"
              aria-label="Enlarge deck preview"
              data-tip="Enlarge (or click the slide)"
              onClick={expand}
            >
              <Icon name="expand" />
            </button>
          )}
          <button
            type="button"
            className="deck-pane__icon"
            // Enlarged, × is the way back to the side panel, as Esc is (and the
            // only one: a separate Shrink did the same thing). Closing
            // everything from full size is one more Esc.
            aria-label={isExpanded ? 'Close enlarged view' : 'Close deck preview'}
            data-tip={isExpanded ? 'Back to the side panel (Esc)' : 'Close (Esc)'}
            onClick={isExpanded ? collapse : onClose}
          >
            <Icon name="x" />
          </button>
        </div>
      </header>

      <div className="deck-pane__body">
        {rendering && (
          <div className="deck-pane__state deck-pane__state--loading" role="status">
            <span className="deck-pane__spinner" aria-hidden="true" />
            <p className="deck-pane__state-title">Rendering slides…</p>
            <p className="deck-pane__state-text">
              {slow
                ? 'Still working. Large decks take longer, and you can download the file in the meantime.'
                : 'This usually takes a few seconds.'}
            </p>
          </div>
        )}
        {problem && (
          <div className="deck-pane__state" role="alert">
            <span className="deck-pane__state-icon">
              <Icon name="alert" />
            </span>
            <p className="deck-pane__state-title">{problem.title}</p>
            <p className="deck-pane__state-text">{problem.text}</p>
            {(problem.download || problem.retry || problem.showText) && (
              <div className="deck-pane__state-actions">
                {problem.download && (
                  <a
                    className="deck-pane__button deck-pane__button--primary"
                    href={downloadHref}
                    download={target.name}
                  >
                    <Icon name="download" />
                    Download
                  </a>
                )}
                {problem.retry && (
                  <button type="button" className="deck-pane__button" onClick={onRetry}>
                    Try again
                  </button>
                )}
                {problem.showText && (
                  <button type="button" className="deck-pane__button" onClick={showText}>
                    Show slide text
                  </button>
                )}
              </div>
            )}
          </div>
        )}
        {slide && (
          <>
            <div className="deck-pane__stage">
              <figure className="deck-pane__frame" onClick={isExpanded ? undefined : expand}>
                <img
                  className="deck-pane__slide"
                  src={slide.image_url}
                  width={slide.width}
                  height={slide.height}
                  alt={`Slide ${slide.index} of ${total}`}
                  onError={slideMissing}
                />
              </figure>
              <button
                type="button"
                className="deck-pane__page deck-pane__page--prev"
                aria-label="Previous slide"
                data-tip="Previous slide (←)"
                disabled={current === 0}
                onClick={() => go(current - 1)}
              >
                <Icon name="left" />
              </button>
              <button
                type="button"
                className="deck-pane__page deck-pane__page--next"
                aria-label="Next slide"
                data-tip="Next slide (→)"
                disabled={current === slides.length - 1}
                onClick={() => go(current + 1)}
              >
                <Icon name="right" />
              </button>
            </div>
            <p className="deck-pane__count" aria-live="polite">
              Slide {current + 1} of {total}
              {hidden > 0 && (
                <span className="deck-pane__count-note">
                  {` · slides ${slides.length + 1}–${total} aren't previewed`}
                </span>
              )}
            </p>
            <nav className="deck-pane__nav" aria-label="Slides">
              <ol className="deck-pane__thumbs" ref={thumbs}>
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
                      <span className="deck-pane__thumb-n" aria-hidden="true">
                        {s.index}
                      </span>
                    </button>
                  </li>
                ))}
                {hidden > 0 && (
                  <li className="deck-pane__more">
                    <a href={downloadHref} download={target.name}>
                      <strong>+{hidden} more</strong>
                      <span>Download to see all {total}</span>
                    </a>
                  </li>
                )}
              </ol>
            </nav>
          </>
        )}
      </div>
    </aside>
  )
}
