import './host'
import { realRect } from './geometry'
import { setLanguage } from './words'

export interface StageLabels {
  back: string
  expand: string
  collapse: string
}

export interface DocumentConfig {
  languages: string[]
  labels: Record<string, StageLabels>
}

export interface Stage {
  labels: () => StageLabels
  expanded: () => boolean
  collapse: () => void
  onChange: (listener: () => void) => void
}

const CONFIG_ID = 'agnes-prototype-document'
const STAGE_ID = 'agnes-prototype-stage'
const WINDOW_ID = 'agnes-prototype-window'
const EXPANDED_CLASS = 'agnes-prototype-expanded'
const WIDE_SCREEN = 1024
const WIDE_SCALE = 0.85
const OPEN_LAYERS =
  'dialog, [role="dialog"], [role="alertdialog"], [role="menu"], [data-radix-popper-content-wrapper]'

const ENGLISH: StageLabels = {
  back: 'Back',
  expand: 'Expand',
  collapse: 'Back to the document (Esc)',
}

const BAR = '.pa-bar'
const BAR_ROOM = 56
const NARROW_SCREEN = 640

const readConfig = (): DocumentConfig => {
  const text = document.getElementById(CONFIG_ID)?.textContent
  if (!text) return { languages: ['en'], labels: { en: ENGLISH } }
  return JSON.parse(text) as DocumentConfig
}

const pickLanguage = (languages: string[]) => {
  const wanted = (navigator.language || 'en').slice(0, 2).toLowerCase()
  return languages.includes(wanted) ? wanted : (languages[0] ?? 'en')
}

const stageElement = () => document.getElementById(STAGE_ID)

const shown = (layer: Element) =>
  layer instanceof HTMLDialogElement ? layer.open : layer.getClientRects().length > 0

const TABBABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

const visible = (element: Element) =>
  element.getClientRects().length > 0 && !element.closest('[inert]')

const tabbable = (root: ParentNode) =>
  [...root.querySelectorAll<HTMLElement>(TABBABLE)].filter(visible)

const focusOrder = (frame: HTMLElement): HTMLElement[] =>
  [...frame.querySelectorAll('*')].flatMap((node) => {
    if (node.shadowRoot) return tabbable(node.shadowRoot)
    return node instanceof HTMLElement && node.matches(TABBABLE) && visible(node) ? [node] : []
  })

const focused = () => {
  const active = document.activeElement
  return active?.shadowRoot?.activeElement ?? active
}

const keepFocusInWindow = (event: KeyboardEvent, frame: HTMLElement) => {
  const items = focusOrder(frame)
  const first = items[0]
  const last = items.at(-1)
  if (!first || !last) return
  const active = focused()
  const inside = items.some((item) => item === active)
  const edge = event.shiftKey ? first : last
  if (inside && active !== edge) return
  event.preventDefault()
  ;(event.shiftKey ? last : first).focus()
}

const layerOpen = () => [...(stageElement()?.querySelectorAll(OPEN_LAYERS) ?? [])].some(shown)

const scrollStage = (...args: [ScrollToOptions?] | [number, number]) => {
  const stage = stageElement()
  if (!stage) return
  if (typeof args[0] === 'number')
    stage.scrollTo(args[0], typeof args[1] === 'number' ? args[1] : 0)
  else stage.scrollTo(args[0] ?? {})
}

const topInStage = (element: Element) => {
  const stage = stageElement()
  const box = realRect(element)
  if (!stage || !stage.contains(element)) return box.top + window.scrollY
  const frame = realRect(stage)
  const scale = stage.offsetHeight ? frame.height / stage.offsetHeight : 1
  return (box.top - frame.top) / (scale || 1) + stage.scrollTop
}

export const localRect = (element: Element) => {
  const stage = stageElement()
  const box = realRect(element)
  if (!stage) return { left: box.left, top: box.top, width: box.width, height: box.height }
  const frame = realRect(stage)
  const scale = stage.offsetWidth ? frame.width / stage.offsetWidth || 1 : 1
  return {
    left: (box.left - frame.left) / scale,
    top: (box.top - frame.top) / scale,
    width: box.width / scale,
    height: box.height / scale,
  }
}

const showLanguage = (language: string) => {
  for (const node of document.querySelectorAll<HTMLElement>('[data-lang]'))
    node.hidden = node.dataset.lang !== language
  for (const button of document.querySelectorAll<HTMLElement>('[data-prototype-lang]'))
    button.setAttribute('aria-pressed', String(button.dataset.prototypeLang === language))
  document.getElementById('agnes-prototype-doc')?.setAttribute('lang', language)
}

export const createStage = (): Stage => {
  let config: DocumentConfig = { languages: ['en'], labels: { en: ENGLISH } }
  let language = 'en'
  let expanded = false
  const listeners = new Set<() => void>()
  const labels = () => config.labels[language] ?? ENGLISH

  window.agnesPrototypeBody = () => stageElement() ?? document.body
  window.agnesPrototypeScrollTo = scrollStage
  window.agnesPrototypeTop = topInStage
  window.agnesPrototypeScrollY = () => stageElement()?.scrollTop ?? window.scrollY

  const fit = () => {
    const stage = stageElement()
    const frame = document.getElementById(WINDOW_ID)
    const viewport = stage?.parentElement
    if (!stage || !frame || !viewport) return
    const bar = frame.querySelector<HTMLElement>(BAR)
    const width = window.innerWidth
    const height = Math.max(1, window.innerHeight - BAR_ROOM)
    const style = getComputedStyle(frame)
    const padding = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)
    const room = frame.clientWidth ? frame.clientWidth - padding : width
    const below = window.innerHeight - (bar?.offsetHeight ?? 0)
    const scale = expanded
      ? Math.min(1, below / height)
      : Math.min(1, room / width, width >= WIDE_SCREEN ? WIDE_SCALE : 1)
    stage.style.width = `${width}px`
    stage.style.height = `${height}px`
    stage.style.setProperty('--pa-vh', `${height / 100}px`)
    stage.style.transform = `scale(${scale})`
    viewport.style.width = `${Math.floor(width * scale)}px`
    viewport.style.height = `${Math.floor(height * scale)}px`
    frame.style.setProperty('--pa-window-width', `${Math.floor(width * scale)}px`)
  }

  const announce = () => {
    for (const button of document.querySelectorAll<HTMLElement>('[data-prototype-expand]')) {
      button.setAttribute('aria-expanded', String(expanded))
      for (const word of button.querySelectorAll<HTMLElement>('[data-expand-word]'))
        word.textContent = expanded
          ? window.innerWidth < NARROW_SCREEN
            ? labels().back
            : labels().collapse
          : labels().expand
      button.title = expanded ? labels().collapse : ''
    }
    listeners.forEach((listener) => listener())
  }

  const setExpanded = (next: boolean) => {
    if (next === expanded) return
    expanded = next
    document.documentElement.classList.toggle(EXPANDED_CLASS, expanded)
    fit()
    window.dispatchEvent(new Event('resize'))
    announce()
    if (!expanded) {
      const button = document.querySelector<HTMLElement>('[data-prototype-expand]')
      document.getElementById(WINDOW_ID)?.scrollIntoView({ block: 'start' })
      button?.focus()
    }
  }

  const go = (path: string) => {
    window.agnesPrototype?.navigate?.(path)
    setExpanded(true)
  }

  const wire = () => {
    config = readConfig()
    language = pickLanguage(config.languages)
    showLanguage(language)
    setLanguage(language)
    fit()
    announce()
    for (const button of document.querySelectorAll<HTMLElement>('[data-prototype-lang]'))
      button.addEventListener('click', () => {
        language = button.dataset.prototypeLang ?? language
        showLanguage(language)
        setLanguage(language)
        announce()
      })
    for (const button of document.querySelectorAll<HTMLElement>('[data-prototype-expand]'))
      button.addEventListener('click', () => setExpanded(!expanded))
    for (const button of document.querySelectorAll<HTMLElement>('[data-prototype-go]'))
      button.addEventListener('click', () => go(button.dataset.prototypeGo ?? '/'))
    const frame = document.getElementById(WINDOW_ID)
    for (const box of [frame, stageElement()?.parentElement])
      box?.addEventListener('scroll', () => {
        if (box.scrollTop || box.scrollLeft) box.scrollTo(0, 0)
      })
    if (frame && 'ResizeObserver' in window) {
      const watch = new ResizeObserver(fit)
      watch.observe(frame)
      const bar = frame.querySelector(BAR)
      if (bar) watch.observe(bar)
    }
  }

  window.addEventListener('resize', () => {
    fit()
    announce()
  })
  window.addEventListener('keydown', (event) => {
    const frame = document.getElementById(WINDOW_ID)
    if (event.key === 'Tab' && expanded && frame) keepFocusInWindow(event, frame)
  })
  window.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || !expanded || event.defaultPrevented) return
    if (layerOpen()) return
    setExpanded(false)
  })
  if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', wire, { once: true })
  else wire()

  return {
    labels,
    expanded: () => expanded,
    collapse: () => setExpanded(false),
    onChange: (listener) => listeners.add(listener),
  }
}
