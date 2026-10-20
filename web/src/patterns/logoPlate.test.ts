import { describe, expect, it } from 'vitest'
import { dominantInk, plateFor, type Rgb } from './logoPlate'

const LIGHT: Rgb = [255, 255, 255]
const DARK: Rgb = [20, 26, 48]

const pixelsOf = (...inks: Rgb[]): Uint8ClampedArray =>
  Uint8ClampedArray.from(inks.flatMap((ink) => [...ink, 255]))

const plateOf = (pixels: Uint8ClampedArray) => {
  const ink = dominantInk(pixels)
  return ink && plateFor(ink, LIGHT, DARK)
}

describe('logo plate', () => {
  it('puts a dark single-colour mark such as GitHub on the light plate and a pale one on the dark plate', () => {
    const github: Rgb = [0x18, 0x17, 0x17]
    const intercom: Rgb = [0x6a, 0xfd, 0xef]
    expect(plateOf(pixelsOf(...Array<Rgb>(20).fill(github)))).toBe('light')
    expect(plateOf(pixelsOf(...Array<Rgb>(20).fill(intercom)))).toBe('dark')
  })

  it('leaves a multicolour mark and a mark legible on both plates on the surface', () => {
    const slack: Rgb[] = [
      [0x2e, 0xb6, 0x7d],
      [0x36, 0xc5, 0xf0],
      [0xe0, 0x1e, 0x5a],
      [0xec, 0xb2, 0x2e],
    ]
    expect(dominantInk(pixelsOf(...slack, ...slack))).toBeNull()
    expect(plateOf(pixelsOf(...Array<Rgb>(20).fill([0x00, 0x80, 0xff])))).toBeNull()
  })
})
