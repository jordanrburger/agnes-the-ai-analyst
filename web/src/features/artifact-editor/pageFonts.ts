import {
  faceUrl,
  familyByKey,
  familyOf,
  type Face,
  type Family,
  type FontChoice,
} from './typography'

export const DESIGN_HEADING_VAR = '--agnes-design-heading-font'
export const DESIGN_BODY_VAR = '--agnes-design-body-font'

const requested = new Set<string>()
const retried = new Set<string>()

function loadFace(family: Family, face: Face): void {
  const url = faceUrl(family, face)
  if (requested.has(url)) return
  requested.add(url)
  const font = new FontFace(family.name, `url(${url}) format('woff2')`, {
    style: face.style,
    weight: face.weight,
    unicodeRange: face.unicode_range,
    display: 'swap',
  })
  font
    .load()
    .then((loaded) => document.fonts.add(loaded))
    .catch(() => {
      if (retried.has(url)) return
      retried.add(url)
      requested.delete(url)
    })
}

function load(family: Family): void {
  for (const face of family.faces) loadFace(family, face)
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

export function ensurePreviewFaces(keys: readonly string[]): void {
  if (!canLoad()) return
  for (const key of keys) {
    const family = familyByKey(key)
    const face = family?.faces.find((f) => f.style === 'normal' && f.subset === 'latin')
    if (family && face) loadFace(family, face)
  }
}
