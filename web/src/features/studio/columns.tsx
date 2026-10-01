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
    <a className="studio-domain-link" href={`/admin/studio/${d.slug}`}>
      <div className="ttl">{d.title}</div>
      <div className="desc">{d.subtitle}</div>
    </a>
  )
}
