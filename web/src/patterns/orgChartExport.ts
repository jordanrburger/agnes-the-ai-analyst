import { formatNumber } from './numberFormat'
import { pluralize } from './pluralize'
import {
  linkPath,
  METRICS,
  type ChartBox,
  type OrgChartDensity,
  type OrgChartKind,
  type OrgChartLayout,
} from './orgChartLayout'

export const EXPORT_SCALE = 2
export const EXPORT_MAX_SIDE = 8192
export const EXPORT_MAX_PIXELS = 48_000_000
export const EXPORT_MIN_SCALE = 0.3

export interface ExportPalette {
  background: string
  surface: string
  accentSoft: string
  selected: string
  border: string
  borderStrong: string
  accent: string
  text: string
  muted: string
  warning: string
  font: string
}

export interface ExportCard {
  title: string
  sub?: string
  note?: string
  initials: string
  accent?: boolean
  you?: boolean
  unit?: string
  muted?: boolean
  noteTone?: 'warning' | 'danger'
  photo?: string
  dots?: readonly (string | null)[]
  dotsMore?: number
  counts?: { people: number; agents: number; open: boolean }
}

export interface ExportKeyRow {
  label: string
  colour: string
  detail?: string
}

export interface ExportKey {
  title: string
  rows: readonly ExportKeyRow[]
}

export interface ExportFrame {
  title: string
  caption?: string
  detail?: string
}

export interface ExportSource {
  layout: OrgChartLayout
  density: OrgChartDensity
  palette: ExportPalette
  cards: ReadonlyMap<string, ExportCard>
  frames: ReadonlyMap<string, ExportFrame>
  more: ReadonlyMap<string, string>
  ink: ReadonlySet<string>
  title: string
  transparent?: boolean
  key?: ExportKey
}

export interface ExportChoice {
  format: 'png' | 'svg'
  scope: 'all' | 'view' | 'branch'
  agents: boolean
  photos: boolean
  onlyHighlighted: boolean
  transparent: boolean
}

export interface ExportRect {
  x: number
  y: number
  width: number
  height: number
}

export const TOO_LARGE_FOR_PNG = 'This chart is too large for a PNG. Export it as SVG instead.'
export const HIGHLIGHT_FIRST = 'Turn on a view first to export only the highlighted cards.'
export const PICK_FIRST = 'Pick a person first to export their branch.'
export const NOTHING_PICKED =
  'Nothing to export with these choices. Pick what to export or what to include.'

export function exportChoiceProblem(
  choice: ExportChoice,
  state: { lensOn: boolean; selected?: string; size: ExportSize; picked?: number },
): string | undefined {
  if (choice.onlyHighlighted && !state.lensOn) return HIGHLIGHT_FIRST
  if (choice.scope === 'branch' && !state.selected) return PICK_FIRST
  if (state.picked === 0) return NOTHING_PICKED
  if (choice.format === 'png' && !state.size.readable) return TOO_LARGE_FOR_PNG
  return undefined
}

function ancestorsOf(byId: ReadonlyMap<string, ChartBox>, id: string): string[] {
  const found: string[] = []
  let current = byId.get(id)?.parentId ?? null
  while (current !== null) {
    found.push(current)
    current = byId.get(current)?.parentId ?? null
  }
  return found
}

export function exportSelection(
  layout: OrgChartLayout,
  nodes: ReadonlyMap<string, { muted?: boolean; kind?: OrgChartKind }>,
  choice: ExportChoice,
  view: ExportRect,
  selected?: string,
): ReadonlySet<string> {
  const cards = layout.boxes.filter((box) => box.kind === 'card')
  const under = (id: string, top: string) =>
    id === top || ancestorsOf(layout.byId, id).includes(top)
  let ids = cards.map((box) => box.id)
  if (choice.scope === 'branch' && selected) ids = ids.filter((id) => under(id, selected))
  if (choice.scope === 'view')
    ids = ids.filter((id) => {
      const box = layout.byId.get(id)!
      return (
        box.x < view.x + view.width &&
        box.x + box.w > view.x &&
        box.y < view.y + view.height &&
        box.y + box.h > view.y
      )
    })
  if (!choice.agents) {
    const agents = ids.filter((id) => nodes.get(id)?.kind === 'accent')
    ids = ids.filter((id) => !agents.some((agent) => under(id, agent)))
  }
  if (choice.onlyHighlighted) {
    const kept = new Set(ids)
    const lit = ids.filter((id) => nodes.get(id)?.muted !== true)
    const picked = new Set<string>()
    for (const id of lit) {
      picked.add(id)
      for (const above of ancestorsOf(layout.byId, id)) if (kept.has(above)) picked.add(above)
    }
    ids = ids.filter((id) => picked.has(id))
  }
  return new Set(ids)
}

export function cropLayout(
  layout: OrgChartLayout,
  ids: ReadonlySet<string>,
  pad = 24,
): OrgChartLayout {
  const boxes = layout.boxes.filter((box) => ids.has(box.id))
  if (boxes.length === 0) return { ...layout, boxes: [], links: [], frames: [], byId: new Map() }
  const kept = layout.frames.filter((frame) => ids.has(frame.id))
  const left = Math.min(...boxes.map((box) => box.x), ...kept.map((frame) => frame.x))
  const top = Math.min(...boxes.map((box) => box.y), ...kept.map((frame) => frame.y))
  const right = Math.max(
    ...boxes.map((box) => box.x + box.w),
    ...kept.map((frame) => frame.x + frame.w),
  )
  const bottom = Math.max(
    ...boxes.map((box) => box.y + box.h),
    ...kept.map((frame) => frame.y + frame.h),
  )
  const dx = pad - left
  const dy = pad - top
  const moved = boxes.map((box) => ({ ...box, x: box.x + dx, y: box.y + dy }))
  return {
    width: right - left + pad * 2,
    height: bottom - top + pad * 2,
    boxes: moved,
    frames: kept.map((frame) => ({ ...frame, x: frame.x + dx, y: frame.y + dy })),
    links: layout.links
      .filter((link) => ids.has(link.from) && ids.has(link.to))
      .map((link) => ({
        ...link,
        x1: link.x1 + dx,
        y1: link.y1 + dy,
        x2: link.x2 + dx,
        y2: link.y2 + dy,
        bend: link.bend + dy,
        ...(link.spine !== undefined && { spine: link.spine + dx }),
      })),
    byId: new Map(moved.map((box) => [box.id, box])),
  }
}

const DOT = 8
const DOT_GAP = 4
const KEY_PAD = 24
const KEY_HEAD = 24
const KEY_ROW = 22

export function exportExtent(
  content: { width: number; height: number },
  key?: { rows: readonly unknown[] },
): { width: number; height: number } {
  if (!key || key.rows.length === 0) return { width: content.width, height: content.height }
  return {
    width: content.width,
    height: content.height + KEY_HEAD + key.rows.length * KEY_ROW + KEY_PAD,
  }
}

export interface ExportSize {
  width: number
  height: number
  scale: number
  pixelWidth: number
  pixelHeight: number
  readable: boolean
}

export function exportSize(
  content: { width: number; height: number },
  scale = EXPORT_SCALE,
): ExportSize {
  const side = Math.max(content.width, content.height)
  const fits = Math.min(
    scale,
    EXPORT_MAX_SIDE / side,
    Math.sqrt(EXPORT_MAX_PIXELS / (content.width * content.height)),
  )
  return {
    width: content.width,
    height: content.height,
    scale: fits,
    pixelWidth: Math.max(1, Math.floor(content.width * fits)),
    pixelHeight: Math.max(1, Math.floor(content.height * fits)),
    readable: fits >= EXPORT_MIN_SCALE,
  }
}

export function escapeXml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/\p{Cc}/gu, (char) => (char === '\n' || char === '\t' ? char : ''))
}

export function fitText(text: string, width: number, fontSize: number): string {
  const limit = Math.max(1, Math.floor(width / (fontSize * 0.56)))
  const chars = Array.from(text)
  return chars.length <= limit ? text : `${chars.slice(0, limit - 1).join('')}…`
}

export function initialsOf(name: string): string {
  const words = name
    .replace(/\(.*?\)/g, ' ')
    .split(/[\s._\-+@]+/)
    .map((part) => part.replace(/[^\p{L}\p{N}]/gu, ''))
    .filter(Boolean)
  const first = Array.from(words[0] ?? '')
  if (first.length === 0) return '?'
  const last = words.length > 1 ? Array.from(words[words.length - 1] ?? '') : first.slice(1)
  return ((first[0] ?? '') + (last[0] ?? '')).toLocaleUpperCase()
}

function text(
  x: number,
  y: number,
  value: string,
  size: number,
  fill: string,
  weight = 400,
  font = '',
): string {
  return `<text x="${x}" y="${y}" font-size="${size}" font-weight="${weight}" fill="${fill}"${font ? ` font-family="${escapeXml(font)}"` : ''}>${escapeXml(value)}</text>`
}

function dotStrip(
  card: ExportCard,
  right: number,
  baseline: number,
  palette: ExportPalette,
): { parts: string[]; width: number } {
  const cells = card.dots ?? []
  const more =
    card.dotsMore !== undefined && card.dotsMore > 0 ? `+${formatNumber(card.dotsMore)}` : ''
  if (cells.length === 0 && !more) return { parts: [], width: 0 }
  const moreW = more ? Array.from(more).length * 11 * 0.56 + DOT_GAP : 0
  const cellsW = cells.length > 0 ? cells.length * DOT + (cells.length - 1) * DOT_GAP : 0
  const start = right - moreW - cellsW
  const cy = baseline - 4.5
  const parts = cells.map((colour, index) => {
    const cx = start + index * (DOT + DOT_GAP) + DOT / 2
    return colour
      ? `<circle cx="${cx}" cy="${cy}" r="${DOT / 2}" fill="${colour}"/>`
      : `<circle cx="${cx}" cy="${cy}" r="${DOT / 2 - 0.5}" fill="none" stroke="${palette.border}"/>`
  })
  if (more) parts.push(text(start + cellsW + DOT_GAP, baseline, more, 11, palette.muted))
  return { parts, width: cellsW + moreW }
}

function keyParts(key: ExportKey, top: number, width: number, palette: ExportPalette): string[] {
  const left = KEY_PAD
  const room = width - left * 2
  const parts = [text(left, top + 16, fitText(key.title, room, 12), 12, palette.text, 600)]
  key.rows.forEach((row, index) => {
    const y = top + KEY_HEAD + index * KEY_ROW + KEY_ROW / 2
    const full = row.detail ? ` · ${row.detail}` : ''
    const besideTail = room - 16 - Array.from(full).length * 12 * 0.56
    const tail = full && fitText(row.label, besideTail, 12) === row.label ? full : ''
    const label = fitText(row.label, tail ? besideTail : room - 16, 12)
    parts.push(
      `<circle cx="${left + DOT / 2}" cy="${y}" r="${DOT / 2}" fill="${row.colour}"/>`,
      `<text x="${left + 16}" y="${y + 4}" font-size="12" fill="${palette.text}">${escapeXml(label)}${tail ? `<tspan fill="${palette.muted}">${escapeXml(tail)}</tspan>` : ''}</text>`,
    )
  })
  return parts
}

export function layoutToSvg(source: ExportSource): string {
  const { layout, palette, cards, frames, more, ink, density } = source
  const m = METRICS[density]
  const compact = density === 'compact'
  const size = exportExtent(layout, source.key)
  const parts: string[] = []
  if (!source.transparent)
    parts.push(`<rect width="${size.width}" height="${size.height}" fill="${palette.background}"/>`)
  for (const frame of layout.frames) {
    const info = frames.get(frame.id)
    parts.push(
      `<rect x="${frame.x}" y="${frame.y}" width="${frame.w}" height="${frame.h}" rx="12" fill="none" stroke="${palette.borderStrong}" stroke-dasharray="6 4"/>`,
    )
    if (info) {
      const head = [info.title, info.caption].filter(Boolean).join(' · ')
      parts.push(
        text(frame.x + 12, frame.y + 22, fitText(head, frame.w - 24, 12), 12, palette.text, 500),
      )
      if (info.detail)
        parts.push(
          text(
            frame.x + 12,
            frame.y + 40,
            fitText(info.detail, frame.w - 24, 12),
            12,
            palette.muted,
          ),
        )
    }
  }
  const links = [...layout.links].sort((a, b) => Number(ink.has(a.to)) - Number(ink.has(b.to)))
  for (const link of links) {
    const on = ink.has(link.to)
    parts.push(
      `<path d="${linkPath(link)}" fill="none" stroke="${on ? palette.accent : palette.borderStrong}" stroke-width="${on ? 1.5 : 1}" stroke-linejoin="round"/>`,
    )
  }
  for (const box of layout.boxes) {
    if (box.kind === 'more') {
      parts.push(
        text(
          box.x + 12,
          box.y + box.h / 2 + 4,
          fitText(more.get(box.id) ?? '', box.w - 24, 12),
          12,
          palette.muted,
        ),
      )
      continue
    }
    const card = cards.get(box.id)
    if (!card) continue
    const small = compact || box.h < m.cardH
    const slim = box.h <= m.slimH
    const fill = palette.surface
    const stroke = card.you ? palette.accent : palette.borderStrong
    if (card.muted) parts.push('<g opacity="0.45">')
    parts.push(
      slim
        ? `<rect x="${box.x}" y="${box.y}" width="${box.w}" height="${box.h}" rx="10" fill="none"/>`
        : `<rect x="${box.x}" y="${box.y}" width="${box.w}" height="${box.h}" rx="10" fill="${fill}" stroke="${stroke}"${card.you ? ' stroke-width="1.5"' : ''}/>`,
    )
    const face = slim ? 20 : small ? 28 : 36
    const faceX = box.x + 14 + face / 2
    const faceY = box.y + (small ? box.h / 2 : 14 + face / 2)
    if (card.photo) {
      const clip = `face-${escapeXml(box.id).replace(/[^a-zA-Z0-9_-]/g, '_')}`
      parts.push(
        `<clipPath id="${clip}"><circle cx="${faceX}" cy="${faceY}" r="${face / 2}"/></clipPath>`,
        `<image href="${escapeXml(card.photo)}" x="${faceX - face / 2}" y="${faceY - face / 2}" width="${face}" height="${face}" clip-path="url(#${clip})" preserveAspectRatio="xMidYMid slice"/>`,
      )
    } else
      parts.push(
        `<circle cx="${faceX}" cy="${faceY}" r="${face / 2}" fill="${palette.border}"/>`,
        `<text x="${faceX}" y="${faceY + 4}" font-size="${slim ? 9 : small ? 11 : 12}" font-weight="600" text-anchor="middle" fill="${palette.text}">${escapeXml(card.initials)}</text>`,
      )
    if (card.unit)
      parts.push(
        `<circle cx="${faceX}" cy="${faceY}" r="${face / 2 + 3}" fill="none" stroke="${card.unit}" stroke-width="2"/>`,
      )
    const left = box.x + 14 + face + 10
    const room = box.x + box.w - 10 - left
    const titleY = box.y + (slim ? box.h / 2 + 4 : small ? box.h / 2 - 4 : 26)
    const strip = dotStrip(card, box.x + box.w - 10, titleY, palette)
    const titleRoom = strip.width > 0 ? room - strip.width - 14 : room
    parts.push(text(left, titleY, fitText(card.title, titleRoom, 13), 13, palette.text, 600))
    parts.push(...strip.parts)
    if (card.sub && !slim)
      parts.push(
        text(
          left,
          box.y + (small ? box.h / 2 + 14 : 44),
          fitText(card.sub, room, 12),
          12,
          palette.muted,
        ),
      )
    if (card.note && !small)
      parts.push(
        text(
          left,
          box.y + m.cardH - 12,
          fitText(card.note, room, 11),
          11,
          card.noteTone ? palette.warning : palette.muted,
        ),
      )
    if (card.counts) {
      const words = [
        card.counts.people > 0 ? formatNumber(card.counts.people) : '',
        card.counts.agents > 0 ? pluralize(card.counts.agents, 'agent', 'agents') : '',
      ]
        .filter(Boolean)
        .join(' + ')
      const pillW = Math.max(24, Array.from(words).length * 11 * 0.6 + 14)
      const pillX = box.x + box.w / 2 - pillW / 2
      const pillY = box.y + box.h - 10
      parts.push(
        `<rect x="${pillX}" y="${pillY}" width="${pillW}" height="20" rx="10" fill="${card.counts.open ? palette.surface : palette.text}" stroke="${card.counts.open ? palette.borderStrong : palette.text}"/>`,
        `<text x="${box.x + box.w / 2}" y="${pillY + 14}" font-size="11" font-weight="500" text-anchor="middle" fill="${card.counts.open ? palette.muted : palette.surface}">${escapeXml(words)}</text>`,
      )
    }
    if (card.muted) parts.push('</g>')
  }
  if (source.key && source.key.rows.length > 0)
    parts.push(...keyParts(source.key, layout.height, size.width, palette))
  const body = parts.join('')
  const font = palette.font
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size.width}" height="${size.height}" viewBox="0 0 ${size.width} ${size.height}" font-family="${escapeXml(font)}"><title>${escapeXml(source.title)}</title>${body}</svg>`
}
