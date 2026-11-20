import { linkPath, METRICS, type OrgChartDensity, type OrgChartLayout } from './orgChartLayout'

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

export function layoutToSvg(source: ExportSource): string {
  const { layout, palette, cards, frames, more, ink, density } = source
  const m = METRICS[density]
  const compact = density === 'compact'
  const parts: string[] = []
  parts.push(
    `<rect width="${layout.width}" height="${layout.height}" fill="${palette.background}"/>`,
  )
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
      `<path d="${linkPath(link)}" fill="none" stroke="${on ? palette.accent : palette.borderStrong}" stroke-width="${on ? 2.5 : 1.5}" stroke-linejoin="round"/>`,
    )
  }
  for (const box of layout.boxes) {
    if (box.kind === 'more') {
      parts.push(
        `<rect x="${box.x}" y="${box.y}" width="${box.w}" height="${box.h}" rx="10" fill="none" stroke="${palette.border}" stroke-dasharray="4 3"/>`,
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
    const fill = card.you ? palette.selected : card.accent ? palette.accentSoft : palette.surface
    const stroke = ink.has(box.id) ? palette.accent : palette.border
    parts.push(
      `<rect x="${box.x}" y="${box.y}" width="${box.w}" height="${box.h}" rx="10" fill="${fill}" stroke="${stroke}"/>`,
    )
    if (card.unit)
      parts.push(
        `<rect x="${box.x}" y="${box.y + 8}" width="4" height="${box.h - 16}" rx="2" fill="${card.unit}"/>`,
      )
    const face = compact ? 28 : 36
    const faceX = box.x + 14 + face / 2
    const faceY = box.y + (compact ? box.h / 2 : 14 + face / 2)
    parts.push(
      `<circle cx="${faceX}" cy="${faceY}" r="${face / 2}" fill="${palette.border}"/>`,
      `<text x="${faceX}" y="${faceY + 4}" font-size="${compact ? 11 : 12}" font-weight="600" text-anchor="middle" fill="${palette.text}">${escapeXml(card.initials)}</text>`,
    )
    const left = box.x + 14 + face + 10
    const room = box.x + box.w - 10 - left
    parts.push(
      text(left, box.y + (compact ? 22 : 26), fitText(card.title, room, 13), 13, palette.text, 600),
    )
    if (card.sub)
      parts.push(
        text(left, box.y + (compact ? 38 : 44), fitText(card.sub, room, 12), 12, palette.muted),
      )
    if (card.note && !compact)
      parts.push(text(left, box.y + m.cardH - 12, fitText(card.note, room, 11), 11, palette.muted))
  }
  const body = parts.join('')
  const font = palette.font
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${layout.width}" height="${layout.height}" viewBox="0 0 ${layout.width} ${layout.height}" font-family="${escapeXml(font)}"><title>${escapeXml(source.title)}</title>${body}</svg>`
}
