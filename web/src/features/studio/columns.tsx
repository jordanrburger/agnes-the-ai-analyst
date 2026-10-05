import type { Column } from '../../patterns'
import type { StudioDomain } from './types'

export const DOMAIN_COLUMNS: Column<StudioDomain>[] = [
  {
    id: 'domain',
    header: 'Domain',
    cell: (d) => <a href={`/admin/studio/${d.slug}`}>{d.title}</a>,
  },
  {
    id: 'subtitle',
    header: 'Description',
    cell: (d) => d.subtitle,
  },
]

export function domainCard(d: StudioDomain) {
  return (
    <a
      className="tw:flex tw:h-full tw:flex-col tw:gap-1 tw:text-foreground tw:no-underline"
      href={`/admin/studio/${d.slug}`}
    >
      <div className="tw:font-semibold">{d.title}</div>
      <div className="tw:text-sm tw:text-muted-foreground">{d.subtitle}</div>
    </a>
  )
}
