import { describe, expect, it } from 'vitest'
import { dominantInk, plateFor, type LogoPalette, type Rgb } from './logoPlate'

const LIGHT: Rgb = [255, 255, 255]
const DARK: Rgb = [20, 26, 48]
const LIGHT_THEME: LogoPalette = { surface: LIGHT, light: LIGHT, dark: DARK }
const DARK_THEME: LogoPalette = { surface: DARK, light: LIGHT, dark: DARK }
const GITHUB: Rgb = [0x18, 0x17, 0x17]

const pixelsOf = (...inks: Rgb[]): Uint8ClampedArray =>
  Uint8ClampedArray.from(inks.flatMap((ink) => [...ink, 255]))

const solid = (ink: Rgb) => pixelsOf(...Array<Rgb>(20).fill(ink))

const plateOf = (pixels: Uint8ClampedArray, palette: LogoPalette) => {
  const ink = dominantInk(pixels)
  return ink && plateFor(ink, palette)
}

describe('logo plate', () => {
  it('puts a dark single-colour mark such as GitHub on the light plate and a pale one on the dark plate', () => {
    const intercom: Rgb = [0x6a, 0xfd, 0xef]
    expect(plateOf(solid(GITHUB), DARK_THEME)).toBe('light')
    expect(plateOf(solid(GITHUB), LIGHT_THEME)).toBeNull()
    expect(plateOf(solid(intercom), LIGHT_THEME)).toBe('dark')
  })

  it('leaves a multicolour mark and a mark legible on the surface alone', () => {
    const slack: Rgb[] = [
      [0x2e, 0xb6, 0x7d],
      [0x36, 0xc5, 0xf0],
      [0xe0, 0x1e, 0x5a],
      [0xec, 0xb2, 0x2e],
    ]
    expect(dominantInk(pixelsOf(...slack, ...slack))).toBeNull()
    expect(plateOf(solid([0x00, 0x80, 0xff]), DARK_THEME)).toBeNull()
  })

  it('gives a mark a plate when a brand surface matches its ink, even though both plates suit it', () => {
    const blue: Rgb = [0x00, 0x80, 0xff]
    expect(plateOf(solid(blue), { surface: blue, light: LIGHT, dark: DARK })).not.toBeNull()
  })
})
