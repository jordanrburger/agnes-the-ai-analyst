import './host'
import type { Recording } from './recording'
import type { Stage } from './stage'

export type MarkKind = 'not-recorded' | 'simulated'

export interface MarkOptions {
  quiet?: boolean
  detail?: string
}

export interface Marks {
  add: (kind: MarkKind, text: string, options?: MarkOptions) => void
  mount: () => void
}

const KIND_WORD: Record<MarkKind, string> = {
  'not-recorded': 'Not recorded',
  simulated: 'Simulated',
}

const LATEST_SHOWN_MS = 10000

const STYLE = `
:host { all: initial; position: fixed; left: 12px; bottom: 96px; z-index: 2147483647; font: 13px/1.4 var(--ds-font, system-ui), sans-serif; color: var(--ds-text-primary, CanvasText); }
.bar { display: flex; flex-direction: column-reverse; align-items: flex-start; gap: 6px; width: max-content; max-width: calc(100vw - 24px); }
button { font: inherit; color: inherit; cursor: pointer; border: 1px solid var(--ds-border, transparent); border-radius: var(--ds-radius-pill); padding: 4px 12px; min-height: 28px; background: var(--ds-surface, Canvas); box-shadow: var(--ds-shadow-sm); text-align: left; }
button:hover { background: var(--ds-state-hover, Canvas); }
button:focus-visible { outline: var(--ds-focus-outline, 2px solid Highlight); outline-offset: 2px; }
.latest { background: linear-gradient(var(--ds-warn-bg, Mark), var(--ds-warn-bg, Mark)), var(--ds-surface, Canvas); color: var(--ds-warn-ink, MarkText); border-color: transparent; max-width: min(420px, calc(100vw - 24px)); overflow-wrap: anywhere; border-radius: var(--ds-radius-card); }
.panel { background: var(--ds-surface, Canvas); border: 1px solid var(--ds-border, transparent); border-radius: var(--ds-radius-card); box-shadow: var(--ds-shadow-md); padding: 12px; max-height: min(60vh, 520px); overflow: auto; width: min(420px, calc(100vw - 24px)); box-sizing: border-box; }
.panel p { margin: 0 0 12px; }
.panel h2 { font-size: 13px; font-weight: 600; margin: 0 0 6px; }
.panel ul { list-style: none; margin: 0 0 12px; padding: 0; }
.panel li { margin: 0 0 4px; overflow-wrap: anywhere; }
.panel li button { box-shadow: none; border: 0; padding: 4px 8px; min-height: 28px; width: 100%; border-radius: var(--ds-radius-md); background: transparent; }
.panel li button:hover { background: var(--ds-state-hover, Canvas); }

.back { font-weight: 600; }
.muted { color: var(--ds-text-muted, GrayText); }
[hidden] { display: none !important; }
`

const element = <K extends keyof HTMLElementTagNameMap>(tag: K, text = '', className = '') => {
  const node = document.createElement(tag)
  node.textContent = text
  if (className) node.className = className
  return node
}

const screenList = (recording: Recording, onPick: () => void) => {
  const screens = element('ul')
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

export const createMarks = (recording: Recording, stage: Stage): Marks => {
  const seen = new Map<string, { count: number; detail: string }>()
  const host = document.createElement('agnes-prototype-marks')
  const root = host.attachShadow({ mode: 'open' })
  const panel = element('section', '', 'panel')
  const markList = element('ul')
  const latest = element('button', '', 'latest')
  const toggleButton = element('button')
  const backButton = element('button', '', 'back')
  let open = false
  let hideLatest = 0
  let latestKind: MarkKind = 'not-recorded'

  const showMarks = () => {
    markList.replaceChildren(
      ...(seen.size === 0
        ? [element('li', 'Nothing yet.')]
        : [...seen.entries()].reverse().map(([text, mark]) => {
            const item = element('li', `${text}${mark.count > 1 ? ` (${mark.count}×)` : ''}`)
            if (mark.detail) item.append(element('div', mark.detail, 'muted'))
            return item
          })),
    )
    toggleButton.textContent = `Prototype${seen.size ? ` · ${seen.size} not real` : ''} ${open ? '▾' : '▴'}`
    toggleButton.setAttribute(
      'aria-label',
      `Prototype on recorded data, ${seen.size} simulated or not recorded`,
    )
    toggleButton.title = 'Prototype on recorded data'
    toggleButton.setAttribute('aria-expanded', String(open))
    panel.hidden = !open
    latest.hidden = !latest.textContent || open
    backButton.hidden = !stage.expanded()
    backButton.textContent = `${stage.labels().back} (Esc)`
  }

  const toggle = (next: boolean) => {
    open = next
    showMarks()
    if (open) panel.querySelector('button')?.focus()
    else toggleButton.focus()
  }

  panel.setAttribute('aria-label', 'Prototype on recorded data')
  panel.append(
    element(
      'p',
      'This is a prototype on recorded data from the demo world. Nothing you do here is saved. Chat and agents cannot reply, and parts that were not recorded show no data; each such moment is listed below.',
      'muted',
    ),
    element('h2', 'Screens'),
    screenList(recording, () => toggle(false)),
    element('h2', 'Simulated or not recorded'),
    markList,
  )
  latest.title = 'Show what this prototype simulates'
  latest.addEventListener('click', () => toggle(true))
  toggleButton.addEventListener('click', () => toggle(!open))
  backButton.addEventListener('click', () => stage.collapse())
  stage.onChange(() => {
    showMarks()
    if (stage.expanded()) backButton.focus()
  })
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
  const bar = element('div', '', 'bar')
  bar.append(backButton, toggleButton, latest, panel)
  root.append(element('style', STYLE), bar)
  showMarks()

  const add = (kind: MarkKind, text: string, options: MarkOptions = {}) => {
    const word = `${KIND_WORD[kind]}: ${text}`
    const mark = seen.get(word)
    seen.set(word, { count: (mark?.count ?? 0) + 1, detail: options.detail ?? mark?.detail ?? '' })
    const keepsSimulated = latestKind === 'simulated' && kind !== 'simulated' && latest.textContent
    if (!options.quiet && !keepsSimulated) {
      latest.textContent = word
      latestKind = kind
      window.clearTimeout(hideLatest)
      hideLatest = window.setTimeout(() => {
        latest.textContent = ''
        showMarks()
      }, LATEST_SHOWN_MS)
    }
    showMarks()
  }

  const mount = () => {
    const attach = () => (window.agnesPrototypeBody?.() ?? document.body).append(host)
    if (document.body) attach()
    else document.addEventListener('DOMContentLoaded', attach, { once: true })
  }

  return { add, mount }
}
