import { agentColorFor } from '../identityColors'
import { BODY, bodyPalette, bodyTree, squircle } from './avatarBody'

export interface SvgNode {
  tag: string
  attrs?: Record<string, string | number>
  children?: SvgNode[]
}

export interface AvatarColors {
  light: string
  main: string
  deep: string
}

export const AGNES_COLORS: AvatarColors = { light: '#7df3e1', main: '#6a5cf2', deep: '#4b1fe0' }

export function avatarColors(seed: string, agnes = false): AvatarColors {
  if (agnes) return AGNES_COLORS
  const [deep, main, light] = agentColorFor(seed).avatar
  return { light, main, deep }
}

const SHAPE = BODY
const RING = squircle(51.6, 51.6, 2, 50, 50)

export const EYES = [
  { cx: 65.6, cy: 58.9, r: 3.2 },
  { cx: 77.8, cy: 58.9, r: 3.5 },
]

const stop = (offset: number | string, color: string, opacity = 1): SvgNode => ({
  tag: 'stop',
  attrs: { offset, stopColor: color, stopOpacity: opacity },
})

const GLYPH: Record<string, string> = {
  success: 'M-5 0.5 l3.5 3.5 l6.5 -7',
  attention: 'M0 -5.5 v6 M0 5.2 v0.1',
  error: 'M0 -5.5 v6 M0 5.2 v0.1',
}

function agentPalette(seed: string) {
  const c = agentColorFor(seed)
  return bodyPalette(c.name, c.main)
}

export const AGNES_ORB = '/static/img/agnes-orb.webp'
export const AGNES_ORB_LARGE = '/static/img/agnes-orb-lg.webp'

const ORB_FRAME = { x: 1.45, y: 1.45, width: 97.1, height: 97.1 }

export function orbHref(size: number): string {
  return size > 128 ? AGNES_ORB_LARGE : AGNES_ORB
}

function agnesOrb(uid: string, size = 32): SvgNode[] {
  const id = (s: string) => `${uid}-orb-${s}`
  return [
    {
      tag: 'defs',
      children: [
        {
          tag: 'radialGradient',
          attrs: { id: id('fade'), cx: 50, cy: 50, r: 46, gradientUnits: 'userSpaceOnUse' },
          children: [stop(0, '#ffffff'), stop(0.8, '#ffffff'), stop(0.93, '#ffffff', 0)],
        },
        {
          tag: 'mask',
          attrs: {
            id: id('liquid'),
            maskUnits: 'userSpaceOnUse',
            x: 0,
            y: 0,
            width: 100,
            height: 100,
          },
          children: [
            {
              tag: 'rect',
              attrs: { x: 0, y: 0, width: 100, height: 100, fill: `url(#${id('fade')})` },
            },
          ],
        },
        {
          tag: 'clipPath',
          attrs: { id: id('whole') },
          children: [{ tag: 'path', attrs: { d: BODY } }],
        },
        {
          tag: 'linearGradient',
          attrs: { id: id('glare'), x1: 0, y1: 0, x2: 1, y2: 0 },
          children: [
            stop(0, '#ffffff', 0),
            stop(0.45, '#ffffff', 0.5),
            stop(0.55, '#ffffff', 0.5),
            stop(1, '#ffffff', 0),
          ],
        },
        {
          tag: 'filter',
          attrs: { id: id('glint'), x: -0.2, y: -0.2, width: 1.4, height: 1.4 },
          children: [{ tag: 'feGaussianBlur', attrs: { stdDeviation: 0.8 } }],
        },
      ],
    },
    { tag: 'image', attrs: { href: orbHref(size), ...ORB_FRAME } },
    {
      tag: 'g',
      attrs: { clipPath: `url(#${id('whole')})`, mask: `url(#${id('liquid')})` },
      children: [
        {
          tag: 'g',
          attrs: { className: 'aura-orb-liquid' },
          children: [
            {
              tag: 'g',
              attrs: { className: 'aura-orb-bob' },
              children: [
                {
                  tag: 'g',
                  attrs: { className: 'aura-orb-wave' },
                  children: [{ tag: 'image', attrs: { href: orbHref(size), ...ORB_FRAME } }],
                },
              ],
            },
          ],
        },
      ],
    },
    {
      tag: 'g',
      attrs: { clipPath: `url(#${id('whole')})` },
      children: [
        {
          tag: 'rect',
          attrs: {
            className: 'aura-orb-glare',
            x: -34,
            y: -20,
            width: 32,
            height: 140,
            rx: 16,
            fill: `url(#${id('glare')})`,
          },
        },
      ],
    },
    {
      tag: 'g',
      attrs: { className: 'aura-orb-glint' },
      children: [
        {
          tag: 'circle',
          attrs: {
            cx: 50,
            cy: 50,
            r: 44.8,
            fill: 'none',
            stroke: '#ffffff',
            strokeWidth: 3.2,
            strokeOpacity: 0.35,
            strokeLinecap: 'round',
            pathLength: 100,
            strokeDasharray: '12 88',
            filter: `url(#${id('glint')})`,
          },
        },
        {
          tag: 'circle',
          attrs: {
            cx: 50,
            cy: 50,
            r: 44.8,
            fill: 'none',
            stroke: '#ffffff',
            strokeWidth: 1.3,
            strokeOpacity: 0.9,
            strokeLinecap: 'round',
            pathLength: 100,
            strokeDasharray: '4 96',
            strokeDashoffset: -4,
          },
        },
      ],
    },
  ]
}

export function avatarTree(
  seed: string,
  uid: string,
  opts: { agnes?: boolean; state?: string; size?: number; outline?: boolean } = {},
): SvgNode[] {
  const id = (s: string) => `${uid}-${s}`
  const url = (s: string) => `url(#${id(s)})`
  const glyph = opts.state ? GLYPH[opts.state] : undefined
  const eyeSet = opts.agnes ? [] : EYES
  const outline = opts.outline && !opts.agnes
  const tone = avatarColors(seed)
  return [
    {
      tag: 'defs',
      children: [
        {
          tag: 'clipPath',
          attrs: { id: id('clip') },
          children: [{ tag: 'path', attrs: { d: SHAPE } }],
        },
        {
          tag: 'radialGradient',
          attrs: { id: id('glow') },
          children: [stop(0, '#ffffff', 0.9), stop(0.35, '#ffffff', 0.4), stop(1, '#ffffff', 0)],
        },
        {
          tag: 'linearGradient',
          attrs: { id: id('sweep'), x1: 0, y1: 0, x2: 1, y2: 0 },
          children: [stop(0, '#ffffff', 0), stop(0.5, '#ffffff', 0.5), stop(1, '#ffffff', 0)],
        },
      ],
    },
    {
      tag: 'path',
      attrs: {
        className: 'aura-ring',
        d: RING,
        pathLength: 1,
      },
    },
    {
      tag: 'g',
      attrs: { className: 'aura-body' },
      children: opts.agnes
        ? agnesOrb(uid, opts.size)
        : outline
          ? [
              {
                tag: 'circle',
                attrs: {
                  cx: 50,
                  cy: 50,
                  r: 44,
                  fill: tone.light,
                  fillOpacity: 0.16,
                  stroke: tone.main,
                  strokeWidth: 5,
                },
              },
            ]
          : bodyTree(agentPalette(seed), uid),
    },
    {
      tag: 'g',
      attrs: { clipPath: url('clip') },
      children: [
        {
          tag: 'rect',
          attrs: {
            className: 'aura-sweep',
            x: -70,
            y: -20,
            width: 50,
            height: 140,
            fill: url('sweep'),
          },
        },
        {
          tag: 'g',
          attrs: { className: 'aura-eyes' },
          children: [
            ...eyeSet.map((e) => ({
              tag: 'circle',
              attrs: {
                className: 'aura-eye-glow',
                cx: e.cx,
                cy: e.cy,
                r: e.r * 3.2,
                fill: url('glow'),
              },
            })),
            ...eyeSet.map((e) => ({
              tag: 'circle',
              attrs: {
                className: 'aura-eye',
                cx: e.cx,
                cy: e.cy,
                r: e.r,
                fill: outline ? tone.main : '#ffffff',
              },
            })),
            ...eyeSet.map((e) => ({
              tag: 'path',
              attrs: {
                className: 'aura-eye-line aura-eye-happy',
                d: `M${e.cx - e.r * 1.25} ${e.cy + e.r * 0.5}Q${e.cx} ${e.cy - e.r * 1.5} ${e.cx + e.r * 1.25} ${e.cy + e.r * 0.5}`,
              },
            })),
            ...eyeSet.map((e) => ({
              tag: 'path',
              attrs: {
                className: 'aura-eye-line aura-eye-shut',
                d: `M${e.cx - e.r * 1.2} ${e.cy}Q${e.cx} ${e.cy + e.r * 1.1} ${e.cx + e.r * 1.2} ${e.cy}`,
              },
            })),
          ],
        },
      ],
    },
    {
      tag: 'g',
      attrs: { className: 'aura-badge', transform: 'translate(85 85)' },
      children: [
        { tag: 'circle', attrs: { className: 'aura-badge-dot', r: 15.5 } },
        ...(glyph ? [{ tag: 'path', attrs: { className: 'aura-badge-glyph', d: glyph } }] : []),
      ],
    },
  ]
}

const KEEP_CASE = new Set([
  'calcMode',
  'keyTimes',
  'keySplines',
  'attributeName',
  'repeatCount',
  'baseFrequency',
  'stitchTiles',
  'filterUnits',
  'primitiveUnits',
  'numOctaves',
  'xChannelSelector',
  'yChannelSelector',
  'viewBox',
  'preserveAspectRatio',
  'pathLength',
  'gradientUnits',
  'gradientTransform',
  'stdDeviation',
])
const domName = (name: string) =>
  name === 'className'
    ? 'class'
    : KEEP_CASE.has(name)
      ? name
      : name.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)

const SVG_NS = 'http://www.w3.org/2000/svg'

export function svgToDom(nodes: SvgNode[], parent: Element): void {
  for (const n of nodes) {
    const el = document.createElementNS(SVG_NS, n.tag)
    for (const [k, v] of Object.entries(n.attrs ?? {})) el.setAttribute(domName(k), String(v))
    if (n.children) svgToDom(n.children, el)
    parent.appendChild(el)
  }
}
