import './host'
import type { Recording } from './recording'
import { onLanguage, word, type WordKey } from './words'

export type MarkKind = 'not-recorded' | 'simulated'

export interface MarkOptions {
  quiet?: boolean
  detail?: string
  values?: Record<string, string>
}

export interface Marks {
  add: (kind: MarkKind, key: WordKey, options?: MarkOptions) => void
  mount: () => void
}

interface Mark {
  kind: MarkKind
  key: WordKey
  values: Record<string, string>
  count: number
  detail: string
}

const KIND_KEY: Record<MarkKind, WordKey> = {
  'not-recorded': 'kind.not-recorded',
  simulated: 'kind.simulated',
}

const SLOT = '[data-prototype-marks]'
const LATEST_SHOWN_MS = 10000
const SCREEN_GAP = 12
const EXPANDED_CLASS = 'agnes-prototype-expanded'

const STYLE = `
:host { all: initial; position: relative; display: flex; flex-wrap: nowrap; align-items: center; gap: 8px; min-width: 0; font: 14px/1.4 var(--pa-font, system-ui), sans-serif; color: var(--pa-text, CanvasText); }
button { font: inherit; color: inherit; cursor: pointer; border: 0; border-radius: var(--ds-radius-lg, 10px); padding: 8px 12px; min-height: 36px; background: var(--pa-surface, Canvas); text-align: left; }
button:hover { background: var(--ds-state-hover, Canvas); }
button:focus-visible { outline: var(--ds-focus-outline, 2px solid Highlight); outline-offset: 2px; }
.toggle { flex: none; white-space: nowrap; }
.latest { background: linear-gradient(var(--ds-warn-bg, Mark), var(--ds-warn-bg, Mark)), var(--pa-bg, Canvas); color: var(--ds-warn-ink, MarkText); min-width: 0; flex: 0 1 auto; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.panel { position: absolute; top: calc(100% + 6px); left: 0; z-index: 2147483001; background: var(--pa-bg, Canvas); border: 1px solid var(--pa-border, GrayText); border-radius: var(--ds-radius-xl, 16px); box-shadow: var(--ds-shadow-md); padding: 12px; max-height: min(60vh, 520px); overflow: auto; width: min(440px, calc(100vw - 32px)); box-sizing: border-box; overscroll-behavior: contain; }
.panel p { margin: 0 0 12px; }
.panel h2 { font-size: 13px; font-weight: 600; margin: 0 0 6px; }
.panel ul { list-style: none; margin: 0 0 12px; padding: 0; }
.panel ul.screens { margin: 0 -8px 12px; }
.panel li { margin: 0 0 4px; overflow-wrap: anywhere; }
.panel li button { padding: 6px 8px; min-height: 32px; width: 100%; background: transparent; }
.panel li button:hover { background: var(--ds-state-hover, Canvas); }
.muted { color: var(--pa-muted, GrayText); }
[hidden] { display: none !important; }
`

const element = <K extends keyof HTMLElementTagNameMap>(tag: K, text = '', className = '') => {
  const node = document.createElement(tag)
  node.textContent = text
  if (className) node.className = className
  return node
}

const markText = (mark: Pick<Mark, 'kind' | 'key' | 'values'>) =>
  `${word(KIND_KEY[mark.kind])}: ${word(mark.key, mark.values)}`

const screenList = (recording: Recording, onPick: () => void) => {
  const screens = element('ul', '', 'screens')
  const titles = recording.pages.map((page) => page.title || page.path)
  const repeated = new Set(titles.filter((title, index) => titles.indexOf(title) !== index))
  for (const page of recording.pages) {
    const item = element('li')
    const title = page.title || page.path
    const link = element('button', title)
    if (repeated.has(title)) link.append(element('span', ` · ${page.path}`, 'muted'))
    link.dataset.path = page.path
    link.title = page.path
    link.addEventListener('click', () => {
      window.agnesPrototype?.navigate?.(page.path)
      onPick()
    })
    item.append(link)
    screens.append(item)
  }
  return screens
}

export const createMarks = (recording: Recording): Marks => {
  const seen = new Map<string, Mark>()
  const host = document.createElement('agnes-prototype-marks')
  const root = host.attachShadow({ mode: 'open' })
  const panel = element('section', '', 'panel')
  const intro = element('p', '', 'muted')
  const screensHeading = element('h2')
  const marksHeading = element('h2')
  const markList = element('ul')
  const latest = element('button', '', 'latest')
  const toggleButton = element('button', '', 'toggle')
  let open = false
  let hideLatest = 0
  let latestMark: Mark | null = null

  const showMarks = () => {
    markList.replaceChildren(
      ...(seen.size === 0
        ? [element('li', word('menu.nothing'))]
        : [...seen.values()].reverse().map((mark) => {
            const item = element(
              'li',
              `${markText(mark)}${mark.count > 1 ? ` (${mark.count}×)` : ''}`,
            )
            item.title = mark.detail
            return item
          })),
    )
    toggleButton.textContent = `${seen.size ? word('menu.button', { count: String(seen.size) }) : word('menu.button-empty')} ${open ? '▾' : '▸'}`
    toggleButton.setAttribute('aria-expanded', String(open))
    toggleButton.title = word('menu.label')
    panel.setAttribute('aria-label', word('menu.label'))
    intro.textContent = word('menu.intro')
    screensHeading.textContent = word('menu.screens')
    marksHeading.textContent = word('menu.marks')
    latest.textContent = latestMark ? markText(latestMark) : ''
    latest.title = latestMark ? `${markText(latestMark)} · ${word('menu.show')}` : ''
    latest.hidden = !latestMark || open
    panel.hidden = !open
  }

  const keepInScreen = () => {
    panel.style.left = '0px'
    const box = panel.getBoundingClientRect()
    const overflow = box.right - (window.innerWidth - SCREEN_GAP)
    if (overflow > 0) panel.style.left = `${-Math.min(overflow, box.left - SCREEN_GAP)}px`
    const below = box.bottom - (window.innerHeight - SCREEN_GAP)
    if (below > 0 && !document.documentElement.classList.contains(EXPANDED_CLASS))
      window.scrollBy({ top: below })
  }

  const toggle = (next: boolean) => {
    open = next
    showMarks()
    if (open) keepInScreen()
    if (open) panel.querySelector('button')?.focus({ preventScroll: true })
    else toggleButton.focus({ preventScroll: true })
  }

  panel.append(
    intro,
    screensHeading,
    screenList(recording, () => toggle(false)),
    marksHeading,
    markList,
  )
  latest.addEventListener('click', () => toggle(true))
  toggleButton.addEventListener('click', () => toggle(!open))
  root.addEventListener('keydown', (event) => {
    if (!(event instanceof KeyboardEvent) || event.key !== 'Escape' || !open) return
    event.preventDefault()
    toggle(false)
  })
  document.addEventListener(
    'pointerdown',
    (event) => {
      if (open && !event.composedPath().includes(host)) {
        open = false
        showMarks()
      }
    },
    { capture: true },
  )
  onLanguage(showMarks)
  root.append(element('style', STYLE), toggleButton, latest, panel)
  showMarks()

  const add = (kind: MarkKind, key: WordKey, options: MarkOptions = {}) => {
    if (options.quiet) return
    const values = options.values ?? {}
    const id = `${kind} ${key} ${JSON.stringify(values)}`
    const previous = seen.get(id)
    const mark: Mark = {
      kind,
      key,
      values,
      count: (previous?.count ?? 0) + 1,
      detail: options.detail ?? previous?.detail ?? '',
    }
    seen.set(id, mark)
    const keepsSimulated = latestMark?.kind === 'simulated' && kind !== 'simulated'
    if (!keepsSimulated) {
      latestMark = mark
      window.clearTimeout(hideLatest)
      hideLatest = window.setTimeout(() => {
        latestMark = null
        showMarks()
      }, LATEST_SHOWN_MS)
    }
    showMarks()
  }

  const mount = () => {
    const attach = () => (document.querySelector(SLOT) ?? document.body).append(host)
    if (document.readyState === 'loading')
      document.addEventListener('DOMContentLoaded', attach, { once: true })
    else attach()
  }

  return { add, mount }
}
