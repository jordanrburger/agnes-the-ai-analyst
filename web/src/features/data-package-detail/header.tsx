import { Button } from '@keboola/design'
import type { DetailHeader, StripFact } from '../../patterns'
import { ageAgo, editHref } from './format'
import type { PackageOverview } from './types'

type Status = NonNullable<DetailHeader['status']>

function packageStatus(overview: PackageOverview): Status {
  const { package: pkg, delivery } = overview
  if (delivery.withheld === 'hidden' || pkg.status === 'draft') {
    return { label: 'Draft', color: 'gray-inverse' }
  }
  if (delivery.withheld === 'undeliverable' || pkg.status === 'coming-soon') {
    return { label: 'Coming soon', color: 'gray-inverse' }
  }
  if (pkg.status === 'poc') return { label: 'Proof of concept', color: 'blue-inverse' }
  return { label: 'Live', color: 'green-inverse' }
}

function headerFacts(overview: PackageOverview): StripFact[] {
  const { package: pkg, tables, sharing, delivery, newest_sync_age_minutes } = overview
  const reaches =
    delivery.withheld === 'hidden'
      ? 'Nobody'
      : delivery.withheld === 'undeliverable' || delivery.nothing_to_deliver
        ? 'Nobody yet'
        : `${delivery.auto_people} automatically`
  return [
    { label: 'Tables', value: tables.length },
    {
      label: 'Shared with',
      value: `${sharing.length} ${sharing.length === 1 ? 'group' : 'groups'}`,
    },
    { label: 'Reaches', value: reaches },
    {
      label: 'Freshness',
      value: newest_sync_age_minutes == null ? 'never synced' : ageAgo(newest_sync_age_minutes),
    },
    ...(pkg.owner_name ? [{ label: 'Owner', value: pkg.owner_name }] : []),
  ]
}

export function packageHeader(overview: PackageOverview): DetailHeader {
  const { package: pkg, preview, group } = overview
  return {
    eyebrow: 'Data package',
    title: pkg.name,
    kind: 'data',
    status: packageStatus(overview),
    subtitle: pkg.description || 'No description yet — analysts see this text in their Library.',
    back: preview
      ? { href: preview.back_href, label: `${preview.name}'s access preview` }
      : group
        ? { href: group.back_href, label: `${group.name} access` }
        : { href: '/admin/data-packages', label: 'All data packages' },
    facts: headerFacts(overview),
    primaryAction: (
      <Button asChild>
        <a href={editHref(pkg.id)}>Edit package</a>
      </Button>
    ),
    secondaryAction: pkg.slug ? (
      <Button asChild variant="secondary">
        <a href={`/catalog/p/${pkg.slug}?from=admin`}>Open analyst page</a>
      </Button>
    ) : undefined,
  }
}
