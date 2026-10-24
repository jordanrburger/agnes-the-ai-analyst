import { faceUrl, familyOf, type FontChoice } from './typography'

const requested = new Set<string>()

export function ensureFonts(choices: readonly FontChoice[]): void {
  if (typeof FontFace === 'undefined' || typeof document === 'undefined' || !document.fonts) return
  for (const choice of choices) {
    const family = familyOf(choice)
    if (requested.has(family.name)) continue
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
}
