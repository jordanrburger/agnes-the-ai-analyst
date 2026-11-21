import { useSyncExternalStore, type SyntheticEvent } from 'react'

export type LogoPlate = 'light' | 'dark'
export type Rgb = readonly [number, number, number]
export type LogoPalette = { surface: Rgb; light: Rgb; dark: Rgb }

const MIN_CONTRAST = 3
const MONOCHROME_SHARE = 0.9
const OPAQUE_ALPHA = 128
const SAMPLE_SIZE = 32
const QUANT_SHIFT = 4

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

export const plateFor = (ink: Rgb, { surface, light, dark }: LogoPalette): LogoPlate | null => {
  if (contrast(ink, surface) >= MIN_CONTRAST) return null
  return contrast(ink, light) >= contrast(ink, dark) ? 'light' : 'dark'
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
  context.fillStyle = 'transparent'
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

const withCanvas = <T>(read: (context: CanvasRenderingContext2D) => T | null): T | null => {
  const context = sampleCanvas()
  if (!context) return null
  try {
    return read(context)
  } catch {
    return null
  }
}

const measureInk = (img: HTMLImageElement): Rgb | null =>
  withCanvas((context) => dominantInk(samplePixels(context, img)))

const readPalette = (): LogoPalette | null =>
  withCanvas((context) => {
    const surface = resolveColor(context, tokenValue('--ds-surface'))
    const light = resolveColor(context, tokenValue('--ds-logo-plate-light'))
    const dark = resolveColor(context, tokenValue('--ds-logo-plate-dark'))
    return surface && light && dark ? { surface, light, dark } : null
  })

const inks = new Map<string, Rgb | null>()
const listeners = new Set<() => void>()
let palette: LogoPalette | null | undefined
let themeObserver: MutationObserver | null = null

const notify = () => listeners.forEach((listener) => listener())

const watchTheme = () => {
  if (themeObserver) return
  palette = undefined
  themeObserver = new MutationObserver(() => {
    palette = undefined
    notify()
  })
  themeObserver.observe(document.documentElement, { attributes: true })
}

const subscribe = (listener: () => void) => {
  listeners.add(listener)
  watchTheme()
  return () => {
    listeners.delete(listener)
    if (listeners.size > 0) return
    themeObserver?.disconnect()
    themeObserver = null
  }
}

const currentPalette = (): LogoPalette | null => {
  if (palette === undefined) palette = readPalette()
  return palette
}

const plateOf = (src: string | null | undefined): LogoPlate | null => {
  const ink = src ? inks.get(src) : null
  const colors = ink ? currentPalette() : null
  return ink && colors ? plateFor(ink, colors) : null
}

const recordLogoInk = (src: string, ink: Rgb | null) => {
  inks.set(src, ink)
  notify()
}

export const logoPlateBackground = (plate: LogoPlate | null): string =>
  plate ? `var(--ds-logo-plate-${plate})` : 'var(--ds-surface)'

export const useLogoPlate = (src: string | null | undefined) => {
  const plate = useSyncExternalStore(
    subscribe,
    () => plateOf(src),
    () => null,
  )
  const onLoad = (event: SyntheticEvent<HTMLImageElement>) => {
    if (!src || inks.has(src)) return
    recordLogoInk(src, measureInk(event.currentTarget))
  }
  return { plate, onLoad }
}

export const useLogoInk = (src: string | null | undefined): Rgb | null =>
  useSyncExternalStore(
    subscribe,
    () => (src ? (inks.get(src) ?? null) : null),
    () => null,
  )
