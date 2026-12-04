import { Button } from '@keboola/design'
import {
  ListRow,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  StateView,
  Timestamp,
  type DetailHeader,
  type DetailSection,
  type Fact,
  FactList,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'
import type { RepositoryStatus, Share, ShareRead, SharesResponse, ShareStop } from './api'
import { clearedText, principalText, readHow, stopText } from './format'

type Loaded<T> = { data?: T; isPending: boolean; isError: boolean; refetch: () => unknown }

export function repositoryHeader(): DetailHeader {
  return {
    title: 'Your repository',
    subtitle: `The copy of your Scout vault that ${currentBrand().full} hosts for you alone, and what you share from it.`,
  }
}

export function repositoryFacts(status: RepositoryStatus): Fact[] {
  return [
    {
      label: 'Last push',
      value: status.last_push_at ? <Timestamp value={status.last_push_at} /> : 'Never',
    },
    { label: 'Local-Only Paths', value: pluralize(status.local_only_paths?.length ?? 0, 'path') },
    {
      label: `${currentBrand().full} commits to pull`,
      value: pluralize(status.pending_server_commits ?? 0, 'commit'),
    },
  ]
}

function retry(query: Loaded<unknown>, what: string) {
  return (
    <StateView
      state="failed"
      message={`${what} could not be loaded.`}
      action={<Button onClick={() => void query.refetch()}>Try again</Button>}
    />
  )
}

function shareRow(share: Share, cleared: ShareStop[], onStop: (share: Share) => void) {
  const everyoneStopped = share.stops.some((stop) => stop.principal === null)
  const notes = [
    `With ${share.principals.map(principalText).join(', ')}`,
    ...share.stops.map((stop) => stopText(stop, share.principals)),
    ...cleared
      .filter((stop) => stop.glob === share.glob)
      .map((stop) => clearedText(stop, share.principals)),
  ]
  return (
    <ListRow
      key={share.glob}
      interactive={false}
      title={share.glob}
      sub={`${pluralize(share.notes, 'note')} shared · ${pluralize(share.private_excluded, 'private note')} left out`}
      note={notes.join(' · ')}
      noteTone={notes.length > 1 ? 'warning' : undefined}
      action={
        everyoneStopped ? undefined : (
          <Button variant="secondary" onClick={() => onStop(share)}>
            Stop sharing
          </Button>
        )
      }
    />
  )
}

function unlistedRow(glob: string, stops: ShareStop[], cleared: ShareStop[]) {
  const notes = [
    ...stops.map((stop) => stopText(stop, [])),
    ...cleared.map((stop) => clearedText(stop, [])),
  ]
  return (
    <ListRow
      key={`unlisted-${glob}`}
      interactive={false}
      title={glob}
      sub="No longer shared in your vault"
      note={notes.join(' · ')}
      noteTone="warning"
    />
  )
}

type ShareItem =
  | { kind: 'share'; key: string; share: Share }
  | { kind: 'unlisted'; key: string; glob: string; stops: ShareStop[]; cleared: ShareStop[] }

function shareItems(data: SharesResponse): ShareItem[] {
  const listed = new Set(data.shares.map((share) => share.glob))
  const stops = data.stops_not_listed ?? []
  const cleared = (data.cleared_stops ?? []).filter((stop) => !listed.has(stop.glob))
  const globs = [
    ...new Set([...stops.map((stop) => stop.glob), ...cleared.map((stop) => stop.glob)]),
  ]
  return [
    ...globs.map((glob): ShareItem => ({
      kind: 'unlisted',
      key: `unlisted-${glob}`,
      glob,
      stops: stops.filter((stop) => stop.glob === glob),
      cleared: cleared.filter((stop) => stop.glob === glob),
    })),
    ...data.shares.map((share): ShareItem => ({ kind: 'share', key: share.glob, share })),
  ]
}

function itemText(item: ShareItem): string[] {
  if (item.kind === 'share') return [item.share.glob, ...item.share.principals.map(principalText)]
  return [
    item.glob,
    ...[...item.stops, ...item.cleared].map((stop) => stop.principal ?? 'everyone'),
  ]
}

function sharesBody(shares: Loaded<SharesResponse>, onStop: (share: Share) => void) {
  if (shares.isPending) return <StateView state="loading" message="Loading what you share" />
  if (shares.isError || !shares.data) return retry(shares, 'What you share')
  const data = shares.data
  const items = shareItems(data)
  if (items.length === 0) {
    return (
      <StateView
        state="empty"
        message={`You share nothing. Share a folder or a note from your vault with scoutctl kb share; ${currentBrand().full} can only stop a share.`}
      />
    )
  }
  return (
    <LongList
      rows={items}
      noun={{ one: 'share', other: 'shares' }}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(item, term) => matchesAllTerms(itemText(item), term)}
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="Nothing matches your search." />
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-2">
            {visible.map((item) =>
              item.kind === 'share'
                ? shareRow(item.share, data.cleared_stops ?? [], onStop)
                : unlistedRow(item.glob, item.stops, item.cleared),
            )}
          </div>
        )
      }
    </LongList>
  )
}

function readRow(read: ShareRead, index: number) {
  return (
    <ListRow
      key={`${read.at}-${read.path}-${read.how}-${index}`}
      interactive={false}
      title={read.path}
      sub={`${read.reader_name || read.reader_email} · ${readHow(read)} · ${read.surface}`}
      note={read.joined_after_share ? 'Joined the group after you shared with it' : undefined}
      noteTone={read.joined_after_share ? 'warning' : undefined}
      meta={<Timestamp value={read.at} />}
    />
  )
}

function readsBody(
  reads: Loaded<{ reads: ShareRead[]; truncated: boolean; next_cursor?: string | null }>,
) {
  if (reads.isPending)
    return <StateView state="loading" message="Loading who was shown your notes" />
  if (reads.isError || !reads.data) return retry(reads, 'Who was shown your notes')
  if (reads.data.reads.length === 0) {
    return (
      <StateView
        state="empty"
        message="Nobody was shown a note you share yet. Each read and each search hit shows here, never what they searched for."
      />
    )
  }
  return (
    <LongList
      rows={reads.data.reads}
      noun={{ one: 'read', other: 'reads' }}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(read, term) =>
        matchesAllTerms([read.path, read.reader_name, read.reader_email, read.surface], term)
      }
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="Nothing matches your search." />
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-2">{visible.map(readRow)}</div>
        )
      }
    </LongList>
  )
}

export function repositorySections({
  shares,
  reads,
  sharingOn,
  onStop,
}: {
  shares: Loaded<SharesResponse>
  reads: Loaded<{ reads: ShareRead[]; truncated: boolean; next_cursor?: string | null }>
  sharingOn: boolean
  onStop: (share: Share) => void
}): DetailSection[] {
  return [
    {
      id: 'shared-areas',
      title: 'Shared Areas',
      description:
        'What you share from your vault and with whom. Stopping a share takes effect at their next read.',
      hidden: !sharingOn,
      body: sharesBody(shares, onStop),
    },
    {
      id: 'share-reads',
      title: 'Who was shown what',
      description: reads.data?.truncated
        ? `Showing the latest ${pluralize(reads.data.reads.length, 'read')}. Older ones: agnes knowledge-repo share-reads --cursor '${reads.data.next_cursor ?? ''}'`
        : undefined,
      hidden: !sharingOn,
      body: readsBody(reads),
    },
  ]
}

export function repositoryAside(status: RepositoryStatus): DetailSection[] {
  return [{ id: 'facts', title: 'Repository', body: <FactList facts={repositoryFacts(status)} /> }]
}
