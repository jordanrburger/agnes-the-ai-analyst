import { faceUrl, familyByKey, familyOf, type Family, type FontChoice } from './typography'

export const DESIGN_HEADING_VAR = '--agnes-design-heading-font'
export const DESIGN_BODY_VAR = '--agnes-design-body-font'

const requested = new Set<string>()

function load(family: Family): void {
  if (requested.has(family.name)) return
  requested.add(family.name)
  for (const face of family.faces) {
    const font = new FontFace(family.name, `url(${faceUrl(family, face)}) format('woff2')`, {
      style: face.style,
      weight: face.weight,
      unicodeRange: face.unicode_range,
      display: 'swap',
    })
    font
      .load()
      .then((loaded) => document.fonts.add(loaded))
      .catch(() => requested.delete(family.name))
  }
}

function canLoad(): boolean {
  return typeof FontFace !== 'undefined' && typeof document !== 'undefined' && !!document.fonts
}

export function ensureFonts(choices: readonly FontChoice[]): void {
  if (!canLoad()) return
  for (const choice of choices) load(familyOf(choice))
}

export function ensureFamilies(keys: readonly string[]): void {
  if (!canLoad()) return
  for (const key of keys) {
    const family = familyByKey(key)
    if (family) load(family)
  }
}
