import './host'
import type { Recording } from './recording'

export type MarkKind = 'not-recorded' | 'simulated'

export interface Marks {
  add: (kind: MarkKind, text: string) => void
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
.latest { background: var(--ds-warning-soft, Mark); color: var(--ds-warning-ink, MarkText); max-width: 100%; overflow-wrap: anywhere; border-radius: 12px; }
.panel { background: var(--ds-surface, Canvas); border-radius: 12px; box-shadow: 0 4px 16px rgb(0 0 0 / 0.25); padding: 12px; max-height: 60vh; overflow: auto; width: min(420px, calc(100vw - 24px)); box-sizing: border-box; }
.panel h2 { font-size: 13px; margin: 0 0 6px; }
.panel ul { list-style: none; margin: 0 0 12px; padding: 0; }
.panel li { margin: 0 0 4px; overflow-wrap: anywhere; }
.panel li button { box-shadow: none; padding: 4px 8px; min-height: 28px; border-radius: 8px; background: transparent; text-decoration: underline; }
.muted { color: var(--ds-text-muted, GrayText); }
[hidden] { display: none !important; }
`

export const createMarks = (recording: Recording): Marks => {
  const seen = new Map<string, { kind: MarkKind; count: number }>()
  const host = document.createElement('agnes-prototype-marks')
  const root = host.attachShadow({ mode: 'open' })
  let latestText = ''
  let open = false

  const element = <K extends keyof HTMLElementTagNameMap>(tag: K, text = '') => {
    const node = document.createElement(tag)
    node.textContent = text
    return node
  }

  const render = () => {
    root.replaceChildren()
    const style = element('style', STYLE)
    const bar = element('div')
    bar.className = 'bar'
    if (open) bar.append(panel())
    if (latestText) {
      const latest = element('button', latestText)
      latest.className = 'latest'
      latest.title = 'Show what this prototype simulates'
      latest.addEventListener('click', () => toggle(true))
      bar.append(latest)
    }
    const toggleButton = element(
      'button',
      `Prototype on recorded data${seen.size ? ` · ${seen.size} marked` : ''} ${open ? '▾' : '▴'}`,
    )
    toggleButton.setAttribute('aria-expanded', String(open))
    toggleButton.addEventListener('click', () => toggle(!open))
    bar.append(toggleButton)
    root.append(style, bar)
  }

  const panel = () => {
    const box = element('section')
    box.className = 'panel'
    box.setAttribute('aria-label', 'Prototype')
    box.append(element('h2', 'Recorded screens'))
    const screens = element('ul')
    for (const page of recording.pages) {
      const item = element('li')
      const link = element('button', page.title || page.path)
      link.addEventListener('click', () => {
        window.agnesPrototype?.navigate?.(page.path)
        toggle(false)
      })
      item.append(link)
      screens.append(item)
    }
    box.append(screens)
    box.append(element('h2', 'Simulated or not recorded'))
    const list = element('ul')
    if (seen.size === 0) list.append(element('li', 'Nothing yet.'))
    for (const [text, mark] of [...seen.entries()].reverse()) {
      list.append(element('li', `${text}${mark.count > 1 ? ` (${mark.count}×)` : ''}`))
    }
    box.append(list)
    const source = element(
      'p',
      `Recorded ${recording.recordedAt} from the local demo world, branch ${recording.branch} (${recording.commit.slice(0, 10)}). Nothing you do here is saved.`,
    )
    source.className = 'muted'
    box.append(source)
    return box
  }

  const toggle = (next: boolean) => {
    open = next
    render()
  }

  const add = (kind: MarkKind, text: string) => {
    const word = text.startsWith(KIND_WORD[kind]) ? text : `${KIND_WORD[kind]}: ${text}`
    const mark = seen.get(word)
    if (mark) mark.count += 1
    else seen.set(word, { kind, count: 1 })
    latestText = word
    if (host.isConnected) render()
  }

  const mount = () => {
    const attach = () => {
      document.body.append(host)
      render()
    }
    if (document.body) attach()
    else document.addEventListener('DOMContentLoaded', attach, { once: true })
  }

  return { add, mount }
}
