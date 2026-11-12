import '../../randomUuidPolyfill'
import { createRoot, type Root } from 'react-dom/client'
import { ThinkingOrb, type ThinkingMoment } from '../../patterns/motion'

const SELECTOR = '[data-thinking-orb]'
const MOMENTS = new Set<ThinkingMoment>([
  'thinking',
  'searching',
  'writing',
  'listening',
  'connecting',
])
const roots = new Map<HTMLElement, Root>()

function momentOf(host: HTMLElement): ThinkingMoment {
  const raw = host.dataset.thinkingOrb as ThinkingMoment
  return MOMENTS.has(raw) ? raw : 'thinking'
}

function paint(host: HTMLElement): void {
  let root = roots.get(host)
  if (!root) {
    root = createRoot(host)
    roots.set(host, root)
  }
  root.render(
    <ThinkingOrb moment={momentOf(host)} size={20} label={host.dataset.thinkingOrbLabel} />,
  )
}

function sweep(): void {
  for (const [host, root] of roots) {
    if (!host.isConnected) {
      root.unmount()
      roots.delete(host)
    }
  }
}

document.querySelectorAll<HTMLElement>(SELECTOR).forEach(paint)

new MutationObserver((records) => {
  for (const record of records) {
    if (record.type === 'attributes' && record.target instanceof HTMLElement) {
      if (record.target.matches(SELECTOR)) paint(record.target)
      continue
    }
    record.addedNodes.forEach((node) => {
      if (!(node instanceof HTMLElement)) return
      if (node.matches(SELECTOR)) paint(node)
      node.querySelectorAll<HTMLElement>(SELECTOR).forEach(paint)
    })
  }
  sweep()
}).observe(document.body, {
  childList: true,
  subtree: true,
  attributes: true,
  attributeFilter: ['data-thinking-orb'],
})
