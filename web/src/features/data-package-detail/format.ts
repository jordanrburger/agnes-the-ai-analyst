export const editHref = (packageId: string) =>
  `/admin/data-packages/${encodeURIComponent(packageId)}/edit`

export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

export function ageAgo(minutes: number): string {
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 2880) return `${Math.floor(minutes / 60)} h ago`
  return `${Math.floor(minutes / 1440)} d ago`
}
