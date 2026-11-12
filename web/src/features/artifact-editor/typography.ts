import spec from './typography.json'

export type FontChoice = string
export type WidthChoice = 'normal' | 'wide' | 'full'

export type FontCategory = 'sans' | 'serif'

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
  category: FontCategory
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

const families: Record<string, Family> = spec.families as Record<string, Family>
const headings: Record<string, Heading> = spec.headings
const fontFamily: Record<string, string> = spec.fonts

export const FONT_CHOICES: readonly FontChoice[] = [
  ...new Set(['default', 'serif', 'sans', ...Object.keys(families)]),
]

export function isFontChoice(value: unknown): value is FontChoice {
  return typeof value === 'string' && FONT_CHOICES.includes(value)
}

export function familyOf(choice: FontChoice): Family {
  const key = Object.hasOwn(fontFamily, choice) ? fontFamily[choice] : choice
  return (families[key as string] ?? families[fontFamily.default as string]) as Family
}

export function familyKeyOf(choice: FontChoice): string {
  return Object.hasOwn(fontFamily, choice) ? (fontFamily[choice] as string) : choice
}

export function namedFamilies(category: FontCategory): { key: string; name: string }[] {
  return Object.entries(families)
    .filter(([, family]) => family.category === category)
    .map(([key, family]) => ({ key, name: family.name }))
    .sort((a, b) => a.name.localeCompare(b.name))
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
