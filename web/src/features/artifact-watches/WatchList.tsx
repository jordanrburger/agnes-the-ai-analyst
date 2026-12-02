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
  statusOn?: boolean
}

export function WatchList({ api, watches, onChanged, statusOn = true }: WatchListProps) {
  if (!watches.length)
    return (
      <StateView
        state="empty"
        message={
          <>
            You are not watching any artifact. Use the eye on its row at{' '}
            <AppLink href="/artifacts">Artifacts</AppLink>.
          </>
        }
      />
    )
  return (
    <LongList
      rows={watches}
      noun={{ one: 'watched artifact', other: 'watched artifacts' }}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(watch, term) =>
        matchesAllTerms([watch.artifact_title ?? '', watch.channel_name ?? ''], term)
      }
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="No watched artifacts match your search." />
        ) : (
          <div className="tw:flex tw:flex-col">
            {visible.map((watch) => (
              <WatchRow
                key={watch.id}
                api={api}
                watch={watch}
                onChanged={onChanged}
                statusOn={statusOn}
              />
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
  statusOn,
}: {
  api: ArtifactWatchesApi
  watch: MyWatch
  onChanged: () => void
  statusOn: boolean
}) {
  const [busy, setBusy] = useState(false)
  const artifactId = watch.artifact_id ?? ''
  const status = deliveryLine(watch)

  const stop = async () => {
    setBusy(true)
    try {
      await api.unwatch(artifactId, watch.id)
      toast.success('Stopped watching')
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
            {watch.channel_is_default ? ' (default)' : ''} · {eventList(watch.events, statusOn)}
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
          Stop watching
        </Button>
      }
    />
  )
}
