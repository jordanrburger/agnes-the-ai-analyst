import type { SvgNode } from './avatarSvg'

export const LOGO = {
  rimLight: '#4ff2ee',
  rim: '#14c8f2',
  rimDeep: '#4a2bf0',
  mint: '#5ef0dc',
  teal: '#0a9fd0',
  blue: '#0a8cf4',
  navy: '#0a2ff0',
  indigo: '#1a12d8',
  violet: '#7a3cfd',
  blush: '#e3b6f7',
} as const

export type BodyPalette = Record<keyof typeof LOGO, string>

const toLin = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
const toSrgb = (c: number) => {
  const v = Math.min(1, Math.max(0, c))
  return v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055
}

function hexToOklab(hex: string): [number, number, number] {
  const [r, g, b] = [1, 3, 5].map((i) => toLin(parseInt(hex.slice(i, i + 2), 16) / 255)) as [
    number,
    number,
    number,
  ]
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ]
}

function oklabToHex([L, a, b]: [number, number, number]): string {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
  const rgb = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ]
  return `#${rgb
    .map((c) =>
      Math.round(toSrgb(c) * 255)
        .toString(16)
        .padStart(2, '0'),
    )
    .join('')}`
}

const hueOf = (hex: string) => {
  const [, a, b] = hexToOklab(hex)
  return ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360
}

const LOGO_CENTRE = 236
const SWEEP = 0.12
const BASE_L = 0.6

const NUDGE: Record<string, [dL: number, dH: number, chroma?: number]> = {
  mint: [0.04, -6],
  aqua: [-0.02, 4],
  sky: [0, 0],
  cobalt: [0.04, 0],
  navy: [-0.1, 0],
  orchid: [0.04, 0],
  violet: [-0.02, 6],
  amber: [0.02, 0],
  lime: [0.02, 0],
  green: [0, 0],
  teal: [0, 0],
  pink: [0.02, 0],
  peach: [0.06, 0, 0.75],
  slate: [0.04, 0, 0.3],
}
const tinted = new Map<string, BodyPalette>()

export function bodyPalette(name: string, main: string): BodyPalette {
  let p = tinted.get(name)
  if (!p) {
    const [dL, dH, chroma] = NUDGE[name] ?? [0, 0]
    p = tintTo(main, dL, dH, chroma)
    tinted.set(name, p)
  }
  return p
}

export function tintTo(main: string, dL = 0, dH = 0, chromaScale?: number): BodyPalette {
  const [Lm, am, bm] = hexToOklab(main)
  const target = hueOf(main) + dH
  const shift = Lm + dL - BASE_L
  const chroma = chromaScale ?? Math.min(1.1, Math.max(0.7, Math.hypot(am, bm) / 0.16))
  const out = {} as BodyPalette
  for (const [role, hex] of Object.entries(LOGO) as [keyof typeof LOGO, string][]) {
    const [L, a, b] = hexToOklab(hex)
    const C = Math.hypot(a, b) * chroma
    const H = ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360
    const rel = ((H - LOGO_CENTRE + 540) % 360) - 180
    const h = ((target + rel * SWEEP) * Math.PI) / 180
    const L2 = Math.min(0.96, Math.max(0.28, L + shift * (L > 0.85 ? 0.3 : 1)))
    out[role] = oklabToHex([L2, C * Math.cos(h), C * Math.sin(h)])
  }
  return out
}

export function squircle(rx: number, ry: number, n = 2.9, cx = 49.8, cy = 50): string {
  const pts: string[] = []
  for (let i = 0; i < 120; i++) {
    const t = (i / 120) * Math.PI * 2
    const c = Math.cos(t)
    const s = Math.sin(t)
    pts.push(
      `${(cx + rx * Math.sign(c) * Math.abs(c) ** (2 / n)).toFixed(2)} ${(cy + ry * Math.sign(s) * Math.abs(s) ** (2 / n)).toFixed(2)}`,
    )
  }
  return `M${pts.join('L')}Z`
}

export const BODY = squircle(47, 47, 2, 50, 50)
const PANEL = squircle(42.6, 42.6, 2, 50, 50)

const SHEET_A =
  'M27.5 48 C21 44.5 13.5 39 12 29.5 C10.8 20 16 12.5 27 11.2 C38 10 52 10.6 63.5 12.6 C56 15.5 50.5 21 46 28.5 C41 37 35 43.5 27.5 48 Z'
const SHEET_D = 'M27.5 48 C39 51 46.5 59 53 67.5 C60 77 71 82.5 92 84 L98 8 L60 4 Z'
const SHEET_C =
  'M27.5 48 C20 51 13.5 56 11.5 64 C10 75 15 85.5 28 88.5 C45 91 70 90 90 84 C71 82.5 60 77 53 67.5 C46.5 59 39 51 27.5 48 Z'
const FOLD_A = 'M12 30 C13.5 39 21 44.5 27.5 48 C35 43.5 41 37 46 28.5 C49.5 22.5 53 18.5 57 15.5'
const FOLD_D = 'M27.5 48 C39 51 46.5 59 53 67.5 C60 77 71 82.5 90 84'

const stop = (offset: number, color: string, opacity = 1): SvgNode => ({
  tag: 'stop',
  attrs: { offset, stopColor: color, stopOpacity: opacity },
})

export function bodyTree(p: BodyPalette, uid: string): SvgNode[] {
  const id = (s: string) => `${uid}-b-${s}`
  const url = (s: string) => `url(#${id(s)})`
  const radial = (name: string, cx: number, cy: number, r: number, stops: SvgNode[]): SvgNode => ({
    tag: 'radialGradient',
    attrs: { id: id(name), cx, cy, r, gradientUnits: 'userSpaceOnUse' },
    children: stops,
  })
  return [
    {
      tag: 'defs',
      children: [
        ...glassDefs(p, uid),
        {
          tag: 'linearGradient',
          attrs: {
            id: id('base'),
            x1: 75,
            y1: 12,
            x2: 30,
            y2: 88,
            gradientUnits: 'userSpaceOnUse',
          },
          children: [stop(0, p.teal), stop(0.45, p.blue), stop(1, p.indigo)],
        },
        radial('deepTeal', 72, 26, 34, [stop(0, p.teal, 0.85), stop(1, p.teal, 0)]),
        radial('mint', 20, 16, 38, [stop(0, p.mint), stop(0.55, p.mint, 0.75), stop(1, p.mint, 0)]),
        radial('navy', 28, 74, 30, [stop(0, p.indigo), stop(0.6, p.navy, 0.8), stop(1, p.navy, 0)]),
        radial('violet', 86, 88, 44, [
          stop(0, p.blush),
          stop(0.3, p.violet, 0.9),
          stop(1, p.violet, 0),
        ]),
        {
          tag: 'linearGradient',
          attrs: {
            id: id('sheetA'),
            x1: 18,
            y1: 12,
            x2: 40,
            y2: 46,
            gradientUnits: 'userSpaceOnUse',
          },
          children: [stop(0, '#ffffff', 0.7), stop(0.5, p.mint, 0.55), stop(1, p.mint, 0.35)],
        },
        radial('depth', 50, 46, 52, [
          stop(0.62, p.indigo, 0),
          stop(0.9, p.indigo, 0.18),
          stop(1, p.indigo, 0.32),
        ]),
        radial('sheetC', 30, 74, 34, [
          stop(0, p.indigo, 0.75),
          stop(0.7, p.navy, 0.45),
          stop(1, p.navy, 0.2),
        ]),
        radial('sheetD', 82, 84, 50, [
          stop(0, p.blush, 0.8),
          stop(0.4, '#ffffff', 0.32),
          stop(0.75, '#ffffff', 0.08),
          stop(1, '#ffffff', 0),
        ]),
      ],
    },
    {
      tag: 'g',
      attrs: { clipPath: url('body') },
      children: [
        { tag: 'rect', attrs: { x: 0, y: 0, width: 100, height: 100, fill: url('base') } },
        { tag: 'rect', attrs: { x: 0, y: 0, width: 100, height: 100, fill: url('deepTeal') } },
        { tag: 'rect', attrs: { x: 0, y: 0, width: 100, height: 100, fill: url('mint') } },
        { tag: 'rect', attrs: { x: 0, y: 0, width: 100, height: 100, fill: url('navy') } },
        { tag: 'rect', attrs: { x: 0, y: 0, width: 100, height: 100, fill: url('violet') } },
      ],
    },
    {
      tag: 'g',
      attrs: { clipPath: url('panel') },
      children: [
        { tag: 'path', attrs: { d: SHEET_A, fill: url('sheetA') } },
        { tag: 'rect', attrs: { x: 0, y: 0, width: 100, height: 100, fill: url('depth') } },
        { tag: 'path', attrs: { d: SHEET_C, fill: url('sheetC') } },
        { tag: 'path', attrs: { d: SHEET_D, fill: url('sheetD') } },
        {
          tag: 'g',
          attrs: { fill: 'none', stroke: '#ffffff', strokeLinecap: 'round', filter: url('soft') },
          children: [
            { tag: 'path', attrs: { d: FOLD_A, strokeWidth: 0.6, strokeOpacity: 0.35 } },
            { tag: 'path', attrs: { d: FOLD_D, strokeWidth: 0.6, strokeOpacity: 0.3 } },
          ],
        },
      ],
    },
    ...glassShell(p, uid),
  ]
}

export function glassShell(p: BodyPalette, uid: string): SvgNode[] {
  const id = (s: string) => `${uid}-b-${s}`
  const url = (s: string) => `url(#${id(s)})`
  return [
    {
      tag: 'g',
      attrs: { clipPath: url('body') },
      children: [
        {
          tag: 'path',
          attrs: {
            d: `${BODY} ${PANEL}`,
            fillRule: 'evenodd',
            fill: url('rim'),
            fillOpacity: 0.55,
          },
        },
        {
          tag: 'path',
          attrs: { d: `${BODY} ${PANEL}`, fillRule: 'evenodd', fill: url('rimWash') },
        },
      ],
    },
    {
      tag: 'g',
      attrs: { clipPath: url('panel') },
      children: [
        {
          tag: 'path',
          attrs: {
            d: PANEL,
            fill: 'none',
            stroke: p.indigo,
            strokeWidth: 3,
            strokeOpacity: 0.32,
            filter: url('bevel'),
          },
        },
      ],
    },
    {
      tag: 'path',
      attrs: { d: PANEL, fill: 'none', stroke: url('edge'), strokeWidth: 0.8, strokeOpacity: 0.7 },
    },
    {
      tag: 'g',
      attrs: { fill: 'none', stroke: '#ffffff', strokeLinecap: 'round', filter: url('soft') },
      children: [
        {
          tag: 'path',
          attrs: { d: 'M7.5 34 C8.5 18 19 8.5 40 6.8', strokeWidth: 1.5, strokeOpacity: 0.65 },
        },
        {
          tag: 'path',
          attrs: {
            d: 'M62 91.6 C76 90 87 84 91.8 74',
            strokeWidth: 2.4,
            strokeOpacity: 0.32,
            filter: url('bevel'),
          },
        },
      ],
    },
    { tag: 'path', attrs: { d: BODY, fill: 'none', stroke: url('edge'), strokeWidth: 1.1 } },
    {
      tag: 'path',
      attrs: {
        d: squircle(45.2, 45.2, 2, 50, 50),
        fill: 'none',
        stroke: url('gloss'),
        strokeWidth: 1.6,
        strokeOpacity: 0.8,
      },
    },
  ]
}

export function glassDefs(p: BodyPalette, uid: string): SvgNode[] {
  const id = (s: string) => `${uid}-b-${s}`
  return [
    {
      tag: 'clipPath',
      attrs: { id: id('body') },
      children: [{ tag: 'path', attrs: { d: BODY } }],
    },
    {
      tag: 'clipPath',
      attrs: { id: id('panel') },
      children: [{ tag: 'path', attrs: { d: PANEL } }],
    },
    {
      tag: 'linearGradient',
      attrs: {
        id: id('rimWash'),
        x1: 0,
        y1: 5,
        x2: 0,
        y2: 95,
        gradientUnits: 'userSpaceOnUse',
      },
      children: [
        stop(0, '#ffffff', 0.28),
        stop(0.35, '#ffffff', 0.08),
        stop(0.8, '#ffffff', 0.04),
        stop(1, p.blush, 0.5),
      ],
    },
    {
      tag: 'linearGradient',
      attrs: { id: id('rim'), x1: 15, y1: 5, x2: 85, y2: 95, gradientUnits: 'userSpaceOnUse' },
      children: [stop(0, p.rimLight), stop(0.3, p.rim), stop(0.7, p.blue), stop(1, p.violet)],
    },
    {
      tag: 'linearGradient',
      attrs: { id: id('gloss'), x1: 0, y1: 4, x2: 0, y2: 20, gradientUnits: 'userSpaceOnUse' },
      children: [stop(0, '#ffffff', 0.75), stop(1, '#ffffff', 0)],
    },
    {
      tag: 'linearGradient',
      attrs: { id: id('edge'), x1: 20, y1: 5, x2: 80, y2: 95, gradientUnits: 'userSpaceOnUse' },
      children: [
        stop(0, '#ffffff', 0.95),
        stop(0.45, '#ffffff', 0.35),
        stop(0.8, '#ffffff', 0.15),
        stop(1, '#ffffff', 0.6),
      ],
    },
    {
      tag: 'filter',
      attrs: { id: id('bevel'), x: -0.1, y: -0.1, width: 1.2, height: 1.2 },
      children: [{ tag: 'feGaussianBlur', attrs: { stdDeviation: 1.2 } }],
    },
    {
      tag: 'filter',
      attrs: { id: id('soft'), x: -0.1, y: -0.1, width: 1.2, height: 1.2 },
      children: [{ tag: 'feGaussianBlur', attrs: { stdDeviation: 0.6 } }],
    },
  ]
}
