import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  AppLink,
  ListRow,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  StateView,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { ArtifactWatchesApi, MyWatch } from './api'
import { deliveryLine, eventList } from './text'

export interface WatchListProps {
  api: ArtifactWatchesApi
  watches: MyWatch[]
  onChanged: () => void
}

export function WatchList({ api, watches, onChanged }: WatchListProps) {
  if (!watches.length)
    return (
      <StateView
        state="empty"
        message={
          <>
            You are not following any artifact. Use the bell on its row at{' '}
            <AppLink href="/artifacts">Artifacts</AppLink>.
          </>
        }
      />
    )
  return (
    <LongList
      rows={watches}
      noun={{ one: 'followed artifact', other: 'followed artifacts' }}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(watch, term) =>
        matchesAllTerms([watch.artifact_title ?? '', watch.channel_name ?? ''], term)
      }
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="No followed artifacts match your search." />
        ) : (
          <div className="tw:flex tw:flex-col">
            {visible.map((watch) => (
              <WatchRow key={watch.id} api={api} watch={watch} onChanged={onChanged} />
            ))}
          </div>
        )
      }
    </LongList>
  )
}

function WatchRow({
  api,
  watch,
  onChanged,
}: {
  api: ArtifactWatchesApi
  watch: MyWatch
  onChanged: () => void
}) {
  const [busy, setBusy] = useState(false)
  const artifactId = watch.artifact_id ?? ''
  const status = deliveryLine(watch)

  const stop = async () => {
    setBusy(true)
    try {
      await api.unwatch(artifactId, watch.id)
      toast.success('Stopped following')
      onChanged()
    } catch (e) {
      toast.error(humanError(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <ListRow
      interactive={false}
      clamp={4}
      title={
        <AppLink href={`/artifacts/${encodeURIComponent(artifactId)}`}>
          {watch.artifact_title || artifactId}
        </AppLink>
      }
      sub={
        <span className="tw:flex tw:flex-col tw:gap-1">
          <span>
            → {watch.channel_name}
            {watch.channel_is_default ? ' (default)' : ''} · {eventList(watch.events)}
          </span>
          <span className={watch.last_status === 'skipped' ? 'tw:text-destructive' : undefined}>
            {status.text}
          </span>
        </span>
      }
      action={
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => void stop()}
        >
          Stop following
        </Button>
      }
    />
  )
}
