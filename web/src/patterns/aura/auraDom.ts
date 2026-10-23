import { auraClass, auraVars, type AuraState } from './auraColors'
import { avatarTree, svgToDom } from './avatarSvg'

let next = 0

export function auraElement(
  seed: string,
  size: number,
  state: AuraState,
  opts: { agnes?: boolean; awake?: boolean } = {},
): HTMLSpanElement {
  const el = document.createElement('span')
  el.className = auraClass(state, size, opts)
  el.setAttribute('aria-hidden', 'true')
  for (const [k, v] of Object.entries(auraVars(seed, size, opts.agnes))) el.style.setProperty(k, v)
  el.style.width = `${size}px`
  el.style.height = `${size}px`
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('class', 'aura-svg')
  svg.setAttribute('viewBox', '0 0 100 100')
  el.appendChild(svg)
  svgToDom(avatarTree(seed, `avd${next++}`, { ...opts, state, size }), svg)
  return el
}
