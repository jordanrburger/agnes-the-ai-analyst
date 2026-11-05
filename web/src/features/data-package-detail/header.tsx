import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import type { DetailHeader, StripFact } from '../../patterns'
import { ageAgo, editHref } from './format'
import type { PackageOverview } from './types'
import { pluralize } from '../../patterns/pluralize'

type Status = NonNullable<DetailHeader['status']>

function packageStatus(overview: PackageOverview): Status {
  const { package: pkg, delivery } = overview
  if (delivery.withheld === 'hidden' || pkg.status === 'draft') {
    return { label: 'Draft', tone: 'draft' }
  }
  if (delivery.withheld === 'undeliverable' || pkg.status === 'coming-soon') {
    return { label: 'Coming soon', tone: 'unavailable' }
  }
  if (pkg.status === 'poc') return { label: 'Proof of concept', tone: 'draft' }
  return { label: 'Live', tone: 'ready' }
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
      value: pluralize(sharing.length, 'group'),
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
      ? { href: preview.back_href, label: preview.name }
      : group
        ? { href: group.back_href, label: `${group.name} access` }
        : { href: '/admin/data-packages', label: 'All data packages' },
    facts: headerFacts(overview),
    primaryAction: (
      <Button asChild>
        <AppLink href={editHref(pkg.id)}>Edit package</AppLink>
      </Button>
    ),
    secondaryAction: pkg.slug ? (
      <Button asChild variant="secondary">
        <AppLink href={`/catalog/p/${pkg.slug}?from=admin`}>Open analyst page</AppLink>
      </Button>
    ) : undefined,
  }
}
