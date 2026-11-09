import { AppLink } from '../../patterns/AppLink'
import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import { Timestamp } from '../../patterns'
import { plainText } from './blocks'
import type { FeatureNewsEntry } from './types'

type BadgeColor = ComponentProps<typeof Badge>['color']

const KIND_LABEL: Record<FeatureNewsEntry['kind'], string> = {
  new: 'New',
  improved: 'Improved',
  fixed: 'Fixed',
  changed: 'Changed',
  deprecated: 'Deprecated',
  removed: 'Removed',
}

const KIND_COLOR: Record<FeatureNewsEntry['kind'], BadgeColor> = {
  new: 'green-inverse',
  improved: 'blue-inverse',
  fixed: 'gray-inverse',
  changed: 'amber-inverse',
  deprecated: 'amber-inverse',
  removed: 'orange-inverse',
}

export function KindBadge({ kind }: { kind: FeatureNewsEntry['kind'] }) {
  return (
    <Badge variant="pill" color={KIND_COLOR[kind]}>
      {KIND_LABEL[kind]}
    </Badge>
  )
}

export function EntrySummary({ entry }: { entry: FeatureNewsEntry }) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
      <KindBadge kind={entry.kind} />
      <span>{entry.title}</span>
      <span className="tw:text-sm tw:text-muted-foreground">
        <Timestamp value={entry.date} dateOnly />
      </span>
      {entry.audience === 'admin' && (
        <Badge variant="pill" color="gray-inverse">
          For admins
        </Badge>
      )}
    </span>
  )
}

export function EntryDetail({ entry }: { entry: FeatureNewsEntry }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p>{plainText(entry.summary)}</p>
      {entry.requires && (
        <p className="tw:text-sm tw:text-muted-foreground">Requires: {plainText(entry.requires)}</p>
      )}
      {entry.action && (
        <p className="tw:text-sm tw:font-semibold">Action needed: {plainText(entry.action)}</p>
      )}
      <AppLink href={entry.href}>Read more</AppLink>
    </div>
  )
}
