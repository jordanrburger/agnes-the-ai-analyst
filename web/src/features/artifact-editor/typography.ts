import spec from './typography.json'

export type FontChoice = 'default' | 'serif' | 'sans'
export type WidthChoice = 'normal' | 'wide' | 'full'

export const FONT_CHOICES: readonly FontChoice[] = ['default', 'serif', 'sans']
export const WIDTH_CHOICES: readonly WidthChoice[] = ['normal', 'wide', 'full']

export interface Face {
  file: string
  style: string
  weight: string
  subset: string
  unicode_range: string
}

export interface Family {
  name: string
  directory: string
  stack: string
  faces: Face[]
}

interface Heading {
  size_rem: number
  line_height: number
  weight: number
  margin_top_rem: number
  margin_bottom_rem: number
  letter_spacing_em?: number
}

const families: Record<string, Family> = spec.families
const headings: Record<string, Heading> = spec.headings
const fontFamily: Record<FontChoice, string> = spec.fonts

export function familyOf(choice: FontChoice): Family {
  return families[fontFamily[choice]] as Family
}

export function familyByKey(key: string): Family | undefined {
  return Object.hasOwn(families, key) ? families[key] : undefined
}

export function fontStack(choice: FontChoice): string {
  return familyOf(choice).stack
}

export function widthValue(choice: WidthChoice): string {
  return spec.widths[choice]
}

export const BODY_SIZE = `${spec.body.size_px}px`
export const BODY_LINE_HEIGHT = spec.body.line_height
export const PARAGRAPH_MARGIN = `${spec.paragraph.margin_bottom_rem}rem`

export function headingStyle(level: number, first: boolean): string {
  const h = headings[String(level)] ?? (headings['3'] as Heading)
  const top = first ? '0' : `${h.margin_top_rem}rem`
  const spacing = h.letter_spacing_em ? `;letter-spacing:${h.letter_spacing_em}em` : ''
  return (
    `font-size:${h.size_rem}rem;line-height:${h.line_height};font-weight:${h.weight};` +
    `margin:${top} 0 ${h.margin_bottom_rem}rem${spacing}`
  )
}

export function faceUrl(family: Family, face: Face): string {
  return `/static/artifacts/fonts/${family.directory}/${face.file}`
}
