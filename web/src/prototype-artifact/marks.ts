import './host'
import type { Recording } from './recording'

export type MarkKind = 'not-recorded' | 'simulated'

export interface Marks {
  add: (kind: MarkKind, text: string, quiet?: boolean) => void
  mount: () => void
}

const KIND_WORD: Record<MarkKind, string> = {
  'not-recorded': 'Not recorded',
  simulated: 'Simulated',
}

const STYLE = `
:host { all: initial; position: fixed; left: 12px; bottom: 12px; z-index: 2147483647; font: 13px/1.4 system-ui, sans-serif; color: var(--ds-text-primary, CanvasText); }
.bar { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; max-width: min(420px, calc(100vw - 24px)); }
button { font: inherit; color: inherit; cursor: pointer; border: 0; border-radius: 999px; padding: 6px 12px; min-height: 32px; background: var(--ds-surface-sunken, Canvas); box-shadow: 0 1px 4px rgb(0 0 0 / 0.25); text-align: left; }
.latest { background: var(--ds-warn-bg, Mark); color: var(--ds-warn-ink, MarkText); max-width: 100%; overflow-wrap: anywhere; border-radius: 12px; }
.panel { background: var(--ds-surface, Canvas); border-radius: 12px; box-shadow: 0 4px 16px rgb(0 0 0 / 0.25); padding: 12px; max-height: 60vh; overflow: auto; width: min(420px, calc(100vw - 24px)); box-sizing: border-box; }
.panel h2 { font-size: 13px; margin: 0 0 6px; }
.panel ul { list-style: none; margin: 0 0 12px; padding: 0; }
.panel li { margin: 0 0 4px; overflow-wrap: anywhere; }
.panel li button { box-shadow: none; padding: 4px 8px; min-height: 28px; border-radius: 8px; background: transparent; text-decoration: underline; }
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
  for (const page of recording.pages) {
    const item = element('li')
    const link = element('button', page.title || page.path)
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

const LATEST_SHOWN_MS = 8000

export const createMarks = (recording: Recording): Marks => {
  const seen = new Map<string, number>()
  const host = document.createElement('agnes-prototype-marks')
  const root = host.attachShadow({ mode: 'open' })
  const panel = element('section', '', 'panel')
  const markList = element('ul')
  const latest = element('button', '', 'latest')
  const toggleButton = element('button')
  let open = false
  let hideLatest = 0
  let latestKind: MarkKind = 'not-recorded'

  const showMarks = () => {
    markList.replaceChildren(
      ...(seen.size === 0
        ? [element('li', 'Nothing yet.')]
        : [...seen.entries()]
            .reverse()
            .map(([text, count]) => element('li', `${text}${count > 1 ? ` (${count}×)` : ''}`))),
    )
    toggleButton.textContent = `Prototype on recorded data${seen.size ? ` · ${seen.size} marked` : ''} ${open ? '▾' : '▴'}`
    toggleButton.setAttribute('aria-expanded', String(open))
    panel.hidden = !open
    latest.hidden = !latest.textContent
  }

  const toggle = (next: boolean) => {
    open = next
    showMarks()
  }

  panel.setAttribute('aria-label', 'Prototype')
  panel.append(
    element('h2', 'Recorded screens'),
    screenList(recording, () => toggle(false)),
    element('h2', 'Simulated or not recorded'),
    markList,
    element(
      'p',
      `Recorded ${recording.recordedAt} from the local demo world, branch ${recording.branch} (${recording.commit.slice(0, 10)}). Nothing you do here is saved.`,
      'muted',
    ),
  )
  latest.title = 'Show what this prototype simulates'
  latest.addEventListener('click', () => toggle(true))
  toggleButton.addEventListener('click', () => toggle(!open))
  const bar = element('div', '', 'bar')
  bar.append(panel, latest, toggleButton)
  root.append(element('style', STYLE), bar)
  showMarks()

  const add = (kind: MarkKind, text: string, quiet = false) => {
    const word = text.startsWith(KIND_WORD[kind]) ? text : `${KIND_WORD[kind]}: ${text}`
    seen.set(word, (seen.get(word) ?? 0) + 1)
    const keepsSimulated = latestKind === 'simulated' && kind !== 'simulated' && latest.textContent
    if (!quiet && !keepsSimulated) {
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
    const attach = () => document.body.append(host)
    if (document.body) attach()
    else document.addEventListener('DOMContentLoaded', attach, { once: true })
  }

  return { add, mount }
}
