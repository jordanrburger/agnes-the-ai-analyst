import { Button } from '@keboola/design'
import { AppLink, type DetailHeader } from '../../patterns'

export function overviewHeader(): DetailHeader {
  return {
    eyebrow: 'Admin',
    title: 'Overview',
    subtitle:
      'Where this instance stands and what to set up next — everything you change here applies to everyone. Every admin area is in the admin menu.',
    secondaryAction: (
      <Button asChild variant="secondary">
        <AppLink href="/admin/users">Invite people</AppLink>
      </Button>
    ),
    primaryAction: (
      <Button asChild variant="primary">
        <AppLink href="/admin/data-sources?add=1">+ Add data</AppLink>
      </Button>
    ),
  }
}
