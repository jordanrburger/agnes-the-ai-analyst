import type { Bootstrap } from './bootstrap'

const DEFAULT_BRAND = 'Agnes'

export type BrandNames = { full: string; short: string }

export const brandNames = (
  instance: Pick<Bootstrap['instance'], 'brand' | 'brand_short'>,
): BrandNames => {
  const full = instance.brand.trim() || DEFAULT_BRAND
  return { full, short: instance.brand_short?.trim() || full }
}
