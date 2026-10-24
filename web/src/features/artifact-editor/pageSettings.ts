import { readAgnesEntry, readAgnesRaw, setAgnesEntry, YAML_NULL } from './frontMatter'
import { FONT_CHOICES, WIDTH_CHOICES, type FontChoice, type WidthChoice } from './typography'

export interface PageSettings {
  heading: FontChoice
  body: FontChoice
  width: WidthChoice
}

export const DEFAULT_PAGE_SETTINGS: PageSettings = {
  heading: 'default',
  body: 'default',
  width: 'normal',
}

function fontOf(value: string | undefined): FontChoice {
  return FONT_CHOICES.find((choice) => choice === value) ?? 'default'
}

function widthOf(value: unknown): WidthChoice {
  return WIDTH_CHOICES.find((choice) => choice === value) ?? 'normal'
}

function fontRecord(frontMatter: string): Record<string, string> {
  const font = readAgnesEntry(frontMatter, 'font')
  return font !== null && typeof font === 'object' ? font : {}
}

export function readPageSettings(frontMatter: string): PageSettings {
  const font = fontRecord(frontMatter)
  return {
    heading: fontOf(font.heading),
    body: fontOf(font.body),
    width: widthOf(readAgnesEntry(frontMatter, 'width')),
  }
}

function fontIsPlain(frontMatter: string): boolean {
  const font = readAgnesEntry(frontMatter, 'font')
  if (font === null) return true
  if (typeof font !== 'object') return false
  return Object.entries(font).every(
    ([key, value]) =>
      (key === 'heading' || key === 'body') && FONT_CHOICES.some((choice) => choice === value),
  )
}

export function writeFont(
  frontMatter: string,
  part: 'heading' | 'body',
  choice: FontChoice,
): string | null {
  if (!fontIsPlain(frontMatter)) return null
  const next = { ...fontRecord(frontMatter) }
  if (choice === 'default') delete next[part]
  else next[part] = choice
  return setAgnesEntry(frontMatter, 'font', Object.keys(next).length > 0 ? next : null)
}

export function writeWidth(frontMatter: string, choice: WidthChoice): string | null {
  return setAgnesEntry(frontMatter, 'width', choice === 'normal' ? null : choice)
}

export type DesignChoice =
  | { kind: 'absent' }
  | { kind: 'none' }
  | { kind: 'ref'; ref: string }
  | { kind: 'other' }

export const DESIGN_REF = /^ds_[A-Za-z0-9_-]{1,60}@[0-9]{1,9}$/

export function readDesignSystem(frontMatter: string): DesignChoice {
  const found = readAgnesRaw(frontMatter, 'design_system')
  if (found === null) return { kind: 'absent' }
  if ('nested' in found) return { kind: 'other' }
  if (found.raw === '' || found.raw === 'null' || found.raw === '~') return { kind: 'none' }
  const ref = found.raw.replace(/^(["'])(.*)\1$/, '$2')
  return DESIGN_REF.test(ref) ? { kind: 'ref', ref } : { kind: 'other' }
}

export function writeDesignSystem(
  frontMatter: string,
  choice: string,
  inherited = false,
): string | null {
  const current = readDesignSystem(frontMatter)
  if (choice === 'none') {
    if (current.kind === 'none' || (current.kind === 'absent' && !inherited)) return frontMatter
    return setAgnesEntry(frontMatter, 'design_system', YAML_NULL)
  }
  if (!DESIGN_REF.test(choice)) return null
  if (current.kind === 'ref' && current.ref === choice) return frontMatter
  return setAgnesEntry(frontMatter, 'design_system', choice)
}
