import '../../randomUuidPolyfill'
import '../../styles.css'
import { flushSync } from 'react-dom'
import { createRoot, type Root } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { RunCard } from '../../features/agent-conversation/RunCard'
import type { RunCardData, RunCardHandlers } from '../../features/agent-conversation/runCardModel'

export const RUN_CARDS_READY = 'agnes:run-cards-ready'

export interface RunCardsApi {
  render: (el: HTMLElement, card: RunCardData, handlers: RunCardHandlers) => void
  unmount: (el: HTMLElement) => void
}

declare global {
  interface Window {
    agnesRunCards?: RunCardsApi
  }
}

const roots = new Map<HTMLElement, Root>()
const api = createApiClient('')

export const runCards: RunCardsApi = {
  render(el, card, handlers) {
    let root = roots.get(el)
    if (!root) {
      root = createRoot(el)
      roots.set(el, root)
    }
    const fixes = document.body.dataset.agentsInboxNext === '1'
    flushSync(() =>
      root.render(<RunCard card={card} on={handlers} api={fixes ? api : undefined} />),
    )
  },
  unmount(el) {
    const root = roots.get(el)
    if (!root) return
    roots.delete(el)
    queueMicrotask(() => root.unmount())
  },
}

window.agnesRunCards = runCards
window.dispatchEvent(new CustomEvent(RUN_CARDS_READY))
