import type { RegistryRow } from './types'

export interface BucketPlan {
  bucket: string
  slug: string
  tableIds: string[]
  slugExists: boolean
}

export function packageSlug(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

export function planBuckets(
  rows: readonly RegistryRow[],
  existingSlugs: ReadonlySet<string>,
): BucketPlan[] {
  const byBucket = new Map<string, string[]>()
  for (const row of rows) {
    const bucket = (row.bucket ?? '').trim()
    if (!bucket || bucket.startsWith('agnes_') || row.source_type === 'internal') continue
    byBucket.set(bucket, [...(byBucket.get(bucket) ?? []), row.id])
  }
  return [...byBucket.keys()].sort().map((bucket) => {
    const slug = packageSlug(bucket)
    return {
      bucket,
      slug,
      tableIds: byBucket.get(bucket) ?? [],
      slugExists: slug === '' || existingSlugs.has(slug),
    }
  })
}
