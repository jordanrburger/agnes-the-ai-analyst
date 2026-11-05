import { AppLink } from '../../patterns/AppLink'
import { IndexCardLink, type Column } from '../../patterns'
import type { StudioDomain } from './types'

export const DOMAIN_COLUMNS: Column<StudioDomain>[] = [
  {
    id: 'domain',
    header: 'Domain',
    cell: (d) => <AppLink href={`/admin/studio/${d.slug}`}>{d.title}</AppLink>,
  },
  {
    id: 'subtitle',
    header: 'Description',
    cell: (d) => d.subtitle,
  },
]

export function domainCard(d: StudioDomain) {
  return <IndexCardLink href={`/admin/studio/${d.slug}`} title={d.title} description={d.subtitle} />
}
