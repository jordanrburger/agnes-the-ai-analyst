import { parseBootstrap, type Bootstrap } from './bootstrap'

const DEFAULT_BRAND = 'Agnes'

export type BrandNames = { full: string; short: string }

export const brandNames = (
  instance: Pick<Bootstrap['instance'], 'brand' | 'brand_short'>,
): BrandNames => {
  const full = instance.brand.trim() || DEFAULT_BRAND
  return { full, short: instance.brand_short?.trim() || full }
}

const DEFAULT_NAMES: BrandNames = { full: DEFAULT_BRAND, short: DEFAULT_BRAND }

let brandRead: { text: string; names: BrandNames } | null = null

const readNames = (text: string): BrandNames => {
  try {
    return brandNames(parseBootstrap(text).instance)
  } catch {
    return DEFAULT_NAMES
  }
}

export const currentBrand = (): BrandNames => {
  if (typeof document === 'undefined') return DEFAULT_NAMES
  const text = document.getElementById('agnes-bootstrap')?.textContent ?? ''
  if (!text) return DEFAULT_NAMES
  if (brandRead?.text !== text) brandRead = { text, names: readNames(text) }
  return brandRead.names
}

export const useBrand = (): BrandNames => currentBrand()
