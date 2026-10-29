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

window.AgnesAskContext = {
  read: () => readAskContext(),
  withContext: withAskContext,
  noun: (context) => ASK_CONTEXT_NOUN[context.kind],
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

document.addEventListener(
  'click',
  (event) => {
    const link = event.target instanceof Element ? event.target.closest(TRIGGER) : null
    if (!link || !newLook() || onEmptyChat(link) || !plainClick(event)) return
    event.preventDefault()
    event.stopImmediatePropagation()
    void import('./mount').then((m) => m.openAskPalette())
  },
  true,
)

window.addEventListener(ASK_EVENT, (event) => {
  if (!newLook() || !(event instanceof CustomEvent)) return
  const detail = event.detail as AskEventDetail | null
  event.preventDefault()
  void import('./mount').then((m) => m.openAskPalette(detail?.text))
})
