import '../../randomUuidPolyfill'
import { ASK_EVENT, type AskEventDetail } from '../../patterns/askHandoff'
import {
  ASK_CONTEXT_NOUN,
  readAskContext,
  withAskContext,
  type AskContext,
} from '../../patterns/askContext'

declare global {
  interface Window {
    AgnesAskContext?: {
      read: () => AskContext | null
      withContext: (text: string, context: AskContext | null) => string
      noun: (context: AskContext) => string
    }
  }
}

const TRIGGER = '#new-chat'

function newLook(): boolean {
  return document.documentElement.dataset.look === 'next'
}

function onEmptyChat(link: Element): boolean {
  return window.location.pathname === '/chat' && link.classList.contains('on')
}

function plainClick(event: MouseEvent): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
}

function onTriggerClick(event: MouseEvent): void {
  const link = event.target instanceof Element ? event.target.closest(TRIGGER) : null
  if (!link || !newLook() || onEmptyChat(link) || !plainClick(event)) return
  event.preventDefault()
  event.stopImmediatePropagation()
  void import('./mount').then((m) => m.openAskPalette())
}

function askOrSearch(): ((text?: string) => void) | null {
  const box = document.getElementById('agnes-search')
  const search = (window as Window & { AgnesSearch?: { open?: (text?: string) => void } })
    .AgnesSearch
  return box?.dataset.unified === '1' && search?.open ? search.open : null
}

function onAsk(event: Event): void {
  if (!(event instanceof CustomEvent)) return
  const detail = event.detail as AskEventDetail | null
  const openBox = askOrSearch()
  if (openBox) {
    event.preventDefault()
    openBox(detail?.text)
    return
  }
  if (!newLook()) return
  event.preventDefault()
  void import('./mount').then((m) => m.openAskPalette(detail?.text))
}

let installed = false

export function installAskAnywhere(): void {
  if (installed) return
  installed = true
  window.AgnesAskContext = {
    read: () => readAskContext(),
    withContext: withAskContext,
    noun: (context) => ASK_CONTEXT_NOUN[context.kind],
  }
  document.addEventListener('click', onTriggerClick, true)
  window.addEventListener(ASK_EVENT, onAsk)
}
