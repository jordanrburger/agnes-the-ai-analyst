import { Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { IndexBody, KpiTiles, Note, Timestamp, type Column } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi, type ReadsResponse } from './api'

type Reader = ReadsResponse['readers'][number]

export interface AnalyticsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  recording: boolean
}

const summaryText = (recording: boolean, total: number) =>
  !recording
    ? total > 0
      ? 'Recording is off — these numbers stop growing until you turn it back on.'
      : 'Recording is off. Turn it on to see who opens this artifact.'
    : total === 0
      ? 'Nobody has opened this artifact since recording was turned on.'
      : null

export function AnalyticsSection({ client, artifactId, recording }: AnalyticsSectionProps) {
  const queryClient = useQueryClient()
  const reads = useQuery({
    queryKey: KEYS.reads(artifactId),
    queryFn: () => client.reads(artifactId),
  })
  const toggle = useMutation({
    mutationFn: (on: boolean) => client.updateSettings(artifactId, { readership_enabled: on }),
    onSuccess: (_result, on) => {
      toast.success(on ? 'Recording turned on' : 'Recording turned off')
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
      void queryClient.invalidateQueries({ queryKey: KEYS.reads(artifactId) })
    },
    onError: () => toast('Could not change the recording setting', 'error'),
  })
  const columns: Column<Reader>[] = [
    {
      id: 'reader',
      header: 'Reader',
      cell: (r) =>
        r.anonymous ? (
          'Public link, no sign-in'
        ) : (
          <span>
            {r.name || r.email}
            {r.name && r.email && <span className="tw:text-muted-foreground"> · {r.email}</span>}
          </span>
        ),
    },
    {
      id: 'version',
      header: 'Version',
      cell: (r) => (r.version_number ? `v${r.version_number}` : '—'),
    },
    { id: 'opens', header: 'Opens', cell: (r) => r.opens },
    {
      id: 'last',
      header: 'Last opened',
      cell: (r) => <Timestamp value={r.last_read_at ?? null} />,
    },
  ]
  const summary = reads.data?.summary
  const readers = reads.data?.readers ?? []
  const note = summary ? summaryText(recording, summary.total) : null
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <Switch
        checked={recording}
        disabled={toggle.isPending}
        onCheckedChange={(on) => toggle.mutate(on)}
        aria-label="Record who opens this artifact"
      >
        Record who opens this artifact
      </Switch>
      <p className="tw:m-0 tw:text-muted-foreground">
        Who opened the artifact and which version is recorded only while this is on, at most once
        per reader every 15 minutes. Visitors of a public link are counted without a name.
      </p>
      {reads.isError ? (
        <Note tone="danger">Could not load access analytics</Note>
      ) : !summary ? (
        <StateView state="loading" message="Loading access analytics" />
      ) : (
        <>
          <KpiTiles
            label="Access analytics"
            tiles={[
              { label: 'Total opens', value: summary.total },
              { label: 'Unique readers', value: summary.unique_readers },
              { label: 'Anonymous opens', value: summary.anonymous },
              {
                label: 'Last opened',
                value: summary.last_read_at ? <Timestamp value={summary.last_read_at} /> : 'Never',
              },
            ]}
          />
          {note && <p className="tw:m-0 tw:text-muted-foreground">{note}</p>}
          {readers.length > 0 && (
            <IndexBody<Reader>
              columns={columns}
              rows={readers}
              rowKey={(r) => r.user_id ?? `anonymous-${r.version_number ?? ''}`}
              state="ready"
              tableClassName="ds-table"
              messages={{ loading: null, empty: '' }}
            />
          )}
        </>
      )}
    </div>
  )
}
