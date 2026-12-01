import '../randomUuidPolyfill'
import '../patterns/AgentAvatar.css'
import '../patterns/aura/aura.css'
import '../patterns/gel/gel.css'
import { AURA_STATES, type AuraState } from '../patterns/aura/auraColors'
import { auraElement } from '../patterns/aura/auraDom'
import { followCursor } from '../patterns/aura/auraGaze'
import { glassEnabled, hasLook, lookFor, refreshLooks } from '../patterns/glass/glassLooks'

const SELECTOR = '[data-agent-avatar]'
const STATES = new Set<AuraState>(AURA_STATES)

function sizeOf(host: HTMLElement): number {
  const explicit = Number(host.dataset.agentAvatarSize)
  if (explicit > 0) return explicit
  const measured = Math.round(host.getBoundingClientRect().width)
  return measured > 0 ? measured : 20
}

function paint(host: HTMLElement): void {
  const seed = host.dataset.agentAvatar ?? ''
  const kind = host.dataset.agentAvatarKind ?? 'named'
  const raw = (host.dataset.agentAvatarState ?? 'idle') as AuraState
  const state: AuraState = STATES.has(raw) ? raw : 'idle'
  const glass = kind !== 'default' && glassEnabled() ? lookFor(seed || 'agent') : null
  if (glass && seed && !hasLook(seed)) void refreshLooks()
  const key = `${seed}|${kind}|${state}|${host.dataset.agentAvatarFace ?? ''}|${glass ? `${glass.colour}|${glass.shape}` : ''}`
  if (host.dataset.agentAvatarPainted === key) return
  if (kind !== 'default' && !seed) return
  const size = sizeOf(host)
  const wrap = document.createElement('span')
  wrap.className = `aav-wrap is-${state}${kind === 'gone' ? ' is-gone' : ''}`
  wrap.setAttribute('aria-hidden', 'true')
  wrap.dataset.agentAvatarFamily = kind === 'default' ? 'agnes' : 'agent'
  wrap.style.width = `${size}px`
  wrap.style.height = `${size}px`
  const avatar = auraElement(seed || 'agent', size, kind === 'gone' ? 'offline' : state, {
    agnes: kind === 'default',
    awake: host.dataset.agentAvatarFace === 'always',
    lively: host.dataset.agentAvatarTrack === 'cursor',
  })
  if (host.dataset.agentAvatarTrack === 'cursor' && !avatar.classList.contains('aura--gel')) {
    avatar.classList.add('aura--hero')
    if (kind !== 'gone' && state !== 'offline') avatar.classList.add('aura--glow')
    followCursor(avatar)
  }
  wrap.appendChild(avatar)
  host.replaceChildren(wrap)
  host.dataset.agentAvatarPainted = key
  host.classList.add('has-agent-avatar')
}

function paintAll(root: ParentNode): void {
  if (root instanceof HTMLElement && root.matches(SELECTOR)) paint(root)
  root.querySelectorAll<HTMLElement>(SELECTOR).forEach(paint)
}

const pending = new Set<HTMLElement>()
let scheduled = false
function flush(): void {
  scheduled = false
  for (const node of pending) {
    if (node.isConnected) paintAll(node)
  }
  pending.clear()
}

let installed = false

export function installAgentAvatars(): void {
  if (installed) return
  installed = true
  paintAll(document)
  new MutationObserver((records) => {
    for (const record of records) {
      if (record.type === 'attributes' && record.target instanceof HTMLElement)
        pending.add(record.target)
      record.addedNodes.forEach((node) => {
        if (node instanceof HTMLElement) pending.add(node)
      })
    }
    if (pending.size > 0 && !scheduled) {
      scheduled = true
      requestAnimationFrame(flush)
    }
  }).observe(document.documentElement, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: [
      'data-agent-avatar',
      'data-agent-avatar-kind',
      'data-agent-avatar-state',
      'data-agent-avatar-face',
    ],
  })
  document.addEventListener('agnes:agent-looks', () => paintAll(document))
  document.addEventListener('agnes:agent-looks-stale', () => void refreshLooks(true))
  document.documentElement.dataset.agentAvatars = 'ready'
}
