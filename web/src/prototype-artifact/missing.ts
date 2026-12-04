import './host'
import type { Recording } from './recording'
import { localRect } from './stage'
import { onLanguage, word } from './words'

export interface Missing {
  at: (href: string) => void
  seen: () => void
}

const LISTED_SCREENS = 12

const STYLE = `
:host { all: initial; position: fixed; z-index: 2147483000; display: flex; align-items: flex-start; justify-content: center; box-sizing: border-box; padding: 0; background: var(--ds-surface, Canvas); font: 14px/1.5 var(--ds-font, system-ui), sans-serif; color: var(--ds-text-primary, CanvasText); overflow: auto; }
:host([hidden]) { display: none; }
.card { max-width: 520px; width: 100%; box-sizing: border-box; padding: 48px 24px; }
h2 { font-size: 20px; font-weight: 600; margin: 0 0 8px; }
p { margin: 0 0 16px; color: var(--ds-text-muted, GrayText); }
.mark { display: inline-block; margin: 0 0 12px; padding: 2px 10px; border-radius: var(--ds-radius-pill, 999px); background: var(--ds-warn-bg, Mark); color: var(--ds-warn-ink, MarkText); font-size: 12px; font-weight: 600; }
button { font: inherit; color: inherit; cursor: pointer; border: 0; border-radius: var(--ds-radius-lg, 10px); padding: 6px 12px; min-height: 36px; background: var(--ds-surface-sunken, Canvas); }
button:hover { background: var(--ds-state-hover, Canvas); }
button:focus-visible { outline: var(--ds-focus-outline, 2px solid Highlight); outline-offset: 2px; }
.back { margin: 0 0 20px; font-weight: 600; }
h3 { font-size: 13px; font-weight: 600; margin: 0 0 8px; }
ul { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; }
`

const element = <K extends keyof HTMLElementTagNameMap>(tag: K, text = '', className = '') => {
  const node = document.createElement(tag)
  node.textContent = text
  if (className) node.className = className
  return node
}

const withoutHash = (href: string) => href.split('#')[0] ?? href

const RECORD_KEYS = [
  'open',
  'item',
  'session',
  'agent',
  'run',
  'file',
  'person',
  'thread',
  'focus',
  'comment',
]

const screenOf = (href: string) => {
  const url = new URL(withoutHash(href), 'https://prototype.invalid')
  return { path: url.pathname, params: url.searchParams }
}

const listOf = (href: string) => {
  const { path, params } = screenOf(href)
  for (const key of RECORD_KEYS) params.delete(key)
  const query = params.toString()
  return query ? `${path}?${query}` : path
}

const detailPane = () => document.querySelector<HTMLElement>('#agnes-spa .split-view__column--pane')

const covers = (page: string, here: string) => {
  const recordedScreen = screenOf(page)
  const shown = screenOf(here)
  if (recordedScreen.path !== shown.path) return false
  if (RECORD_KEYS.some((key) => recordedScreen.params.get(key) !== shown.params.get(key)))
    return false
  return [...recordedScreen.params].every(([key, value]) => shown.params.get(key) === value)
}

export const createMissing = (recording: Recording): Missing => {
  const recorded = new Set([
    ...recording.pages.map((page) => page.path),
    ...Object.keys(recording.redirects),
    ...Object.values(recording.redirects),
    ...(recording.details ?? []),
    recording.start,
  ])
  let here = recording.start
  const host = document.createElement('agnes-prototype-missing')
  const root = host.attachShadow({ mode: 'open' })
  const back = element('button', '', 'back')
  const screens = element('ul')
  for (const page of recording.pages.slice(0, LISTED_SCREENS)) {
    const item = element('li')
    const go = element('button', page.title || page.path)
    go.title = page.path
    go.addEventListener('click', () => window.agnesPrototype?.navigate?.(page.path))
    item.append(go)
    screens.append(item)
  }
  back.addEventListener('click', () => window.agnesPrototype?.back?.())
  const card = element('div', '', 'card')
  const mark = element('span', '', 'mark')
  const heading = element('h2')
  const body = element('p')
  const screensHeading = element('h3')
  const showWords = () => {
    mark.textContent = word('kind.not-recorded')
    heading.textContent = word('missing.heading')
    body.textContent = word('missing.body')
    back.textContent = word('missing.back')
    screensHeading.textContent = word('missing.screens')
  }
  showWords()
  onLanguage(showWords)
  card.append(mark, heading, body, back, screensHeading, screens)
  root.append(element('style', STYLE), card)
  host.hidden = true

  const coveredHere = () => [...recorded].some((page) => covers(page, here))

  const listCoveredHere = () =>
    listOf(here) !== here && [...recorded].some((page) => covers(listOf(page), listOf(here)))

  let sheltered: HTMLElement | null = null

  const covered = () =>
    (listCoveredHere() ? detailPane() : null) ?? document.getElementById('agnes-spa')

  const shelter = (target: HTMLElement | null) => {
    if (sheltered) sheltered.inert = false
    sheltered = target
    if (target) target.inert = true
  }

  const place = () => {
    const stage = window.agnesPrototypeBody?.()
    if (!stage) return
    const target = covered()
    const box = target ? localRect(target) : null
    const side = Math.max(0, box?.left ?? 0)
    const top = Math.max(0, box?.top ?? 0)
    const pane = target !== null && target === detailPane()
    host.style.left = `${side}px`
    host.style.top = `${top}px`
    host.style.width = `${pane && box ? box.width : stage.offsetWidth - side}px`
    host.style.height = `${pane && box ? box.height : stage.offsetHeight - top}px`
    shelter(target)
  }

  let paneWatch: MutationObserver | null = null
  let paneSize: ResizeObserver | null = null

  const stopWatchingForPane = () => {
    paneWatch?.disconnect()
    paneSize?.disconnect()
    paneWatch = null
    paneSize = null
  }

  const followPane = () => {
    stopWatchingForPane()
    const app = document.getElementById('agnes-spa')
    if (!app || !listCoveredHere()) return
    let queued = false
    const placeSoon = () => {
      if (queued) return
      queued = true
      requestAnimationFrame(() => {
        queued = false
        if (host.hidden) return
        place()
        const pane = detailPane()
        if (pane) paneSize?.observe(pane)
      })
    }
    paneSize = new ResizeObserver(placeSoon)
    paneWatch = new MutationObserver(placeSoon)
    paneWatch.observe(app, { childList: true, subtree: true })
    placeSoon()
  }

  const show = () => {
    if (!host.isConnected) (window.agnesPrototypeBody?.() ?? document.body).append(host)
    host.hidden = false
    place()
    followPane()
    back.focus({ preventScroll: true })
  }

  window.addEventListener('resize', () => {
    if (!host.hidden) place()
  })

  return {
    at: (href) => {
      here = withoutHash(href)
      host.hidden = true
      stopWatchingForPane()
      shelter(null)
      if (!coveredHere()) show()
    },
    seen: () => {
      if (!coveredHere() && host.hidden) show()
    },
  }
}
