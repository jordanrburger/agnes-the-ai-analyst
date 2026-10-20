import { useReducer, type SyntheticEvent } from 'react'

export type LogoPlate = 'light' | 'dark'
export type Rgb = readonly [number, number, number]

const MIN_CONTRAST = 3
const MONOCHROME_SHARE = 0.9
const OPAQUE_ALPHA = 128
const SAMPLE_SIZE = 32
const QUANT_SHIFT = 4

const measured = new Map<string, LogoPlate | null>()

const linear = (channel: number): number => {
  const value = channel / 255
  return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
}

export const luminance = ([r, g, b]: Rgb): number =>
  0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)

export const contrast = (a: Rgb, b: Rgb): number => {
  const [lighter, darker] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return ((lighter ?? 0) + 0.05) / ((darker ?? 0) + 0.05)
}

type Bucket = { weight: number; r: number; g: number; b: number }

const bucketKey = (r: number, g: number, b: number): number =>
  ((r >> QUANT_SHIFT) << 8) | ((g >> QUANT_SHIFT) << 4) | (b >> QUANT_SHIFT)

export const dominantInk = (pixels: Uint8ClampedArray): Rgb | null => {
  const buckets = new Map<number, Bucket>()
  let total = 0
  for (let i = 0; i + 3 < pixels.length; i += 4) {
    const [r = 0, g = 0, b = 0, a = 0] = pixels.subarray(i, i + 4)
    if (a < OPAQUE_ALPHA) continue
    const key = bucketKey(r, g, b)
    const bucket = buckets.get(key) ?? { weight: 0, r: 0, g: 0, b: 0 }
    buckets.set(key, {
      weight: bucket.weight + a,
      r: bucket.r + r * a,
      g: bucket.g + g * a,
      b: bucket.b + b * a,
    })
    total += a
  }
  const top = [...buckets.values()].reduce<Bucket | null>(
    (best, bucket) => (!best || bucket.weight > best.weight ? bucket : best),
    null,
  )
  if (!top || top.weight < total * MONOCHROME_SHARE) return null
  return [top.r / top.weight, top.g / top.weight, top.b / top.weight]
}

export const plateFor = (ink: Rgb, light: Rgb, dark: Rgb): LogoPlate | null => {
  if (contrast(ink, dark) < MIN_CONTRAST) return 'light'
  if (contrast(ink, light) < MIN_CONTRAST) return 'dark'
  return null
}

const tokenValue = (name: string): string =>
  getComputedStyle(document.documentElement).getPropertyValue(name).trim()

const sampleCanvas = (): CanvasRenderingContext2D | null => {
  const canvas = document.createElement('canvas')
  canvas.width = SAMPLE_SIZE
  canvas.height = SAMPLE_SIZE
  return canvas.getContext('2d', { willReadFrequently: true })
}

const resolveColor = (context: CanvasRenderingContext2D, value: string): Rgb | null => {
  if (!value) return null
  context.clearRect(0, 0, 1, 1)
  context.fillStyle = value
  context.fillRect(0, 0, 1, 1)
  const [r = 0, g = 0, b = 0, a = 0] = context.getImageData(0, 0, 1, 1).data
  return a === 255 ? [r, g, b] : null
}

const samplePixels = (
  context: CanvasRenderingContext2D,
  img: HTMLImageElement,
): Uint8ClampedArray => {
  context.clearRect(0, 0, SAMPLE_SIZE, SAMPLE_SIZE)
  context.drawImage(img, 0, 0, SAMPLE_SIZE, SAMPLE_SIZE)
  return context.getImageData(0, 0, SAMPLE_SIZE, SAMPLE_SIZE).data
}

const measurePlate = (img: HTMLImageElement): LogoPlate | null => {
  const context = sampleCanvas()
  if (!context) return null
  try {
    const light = resolveColor(context, tokenValue('--ds-logo-plate-light'))
    const dark = resolveColor(context, tokenValue('--ds-logo-plate-dark'))
    const ink = dominantInk(samplePixels(context, img))
    return light && dark && ink ? plateFor(ink, light, dark) : null
  } catch {
    return null
  }
}

export const logoPlateBackground = (plate: LogoPlate | null): string =>
  plate ? `var(--ds-logo-plate-${plate})` : 'var(--ds-surface)'

export const useLogoPlate = (src: string | null | undefined) => {
  const [, remeasured] = useReducer((count: number) => count + 1, 0)
  const plate = src ? (measured.get(src) ?? null) : null
  const onLoad = (event: SyntheticEvent<HTMLImageElement>) => {
    if (!src || measured.has(src)) return
    measured.set(src, measurePlate(event.currentTarget))
    remeasured()
  }
  return { plate, onLoad }
}
