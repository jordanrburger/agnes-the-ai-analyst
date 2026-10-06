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
      <span className="tw:text-base tw:font-bold">{d.title}</span>
      <span className="tw:text-sm tw:leading-relaxed tw:text-muted-foreground">{d.subtitle}</span>
    </a>
  )
}
