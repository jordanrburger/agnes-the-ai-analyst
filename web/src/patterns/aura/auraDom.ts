import { auraClass, auraVars, type AuraState } from './auraColors'
import { avatarTree, svgToDom } from './avatarSvg'
import { GLASS_TONE, glassEnabled, lookFor } from '../glass/glassLooks'
import { createGelBot, gelSupported } from '../gel/engine'
import { GEL_COLOR, gelCalm, gelShapeIndex, gelStateFor } from '../gel/gelLook'

let next = 0

export function auraElement(
  seed: string,
  size: number,
  state: AuraState,
  opts: { agnes?: boolean; awake?: boolean; lively?: boolean } = {},
): HTMLSpanElement {
  const look = !opts.agnes && glassEnabled() && gelSupported() ? lookFor(seed) : null
  const el = document.createElement('span')
  el.className = `${auraClass(state, size, opts)}${look ? ' aura--gel' : ''}`
  el.setAttribute('aria-hidden', 'true')
  const vars = auraVars(seed, size, opts.agnes)
  if (look) {
    vars['--a-main'] = GLASS_TONE[look.colour].main
    vars['--a-light'] = GLASS_TONE[look.colour].light
    el.dataset.glassLook = look.colour
  }
  for (const [k, v] of Object.entries(vars)) el.style.setProperty(k, v)
  el.style.width = `${size}px`
  el.style.height = `${size}px`
  const bot = look
    ? createGelBot({
        color: GEL_COLOR[look.colour][0],
        color2: GEL_COLOR[look.colour][1],
        shape: gelShapeIndex(look.shape),
        state: gelStateFor(state),
        size,
        calm: gelCalm(size, Boolean(opts.lively || opts.awake)),
      })
    : null
  if (bot) {
    el.appendChild(bot.el)
    return el
  }
  el.classList.remove('aura--gel')
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('class', 'aura-svg')
  svg.setAttribute('viewBox', '0 0 100 100')
  el.appendChild(svg)
  const uid = `avd${next++}`
  svgToDom(avatarTree(seed, uid, { ...opts, state, size }), svg)
  return el
}
