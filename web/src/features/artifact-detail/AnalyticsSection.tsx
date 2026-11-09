import { Button, Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  IndexBody,
  KpiTiles,
  Note,
  Timestamp,
  useSectionSubheadingTag,
  type Column,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import { KEYS, VISITS_PAGE, type ArtifactDetailApi, type ReadsResponse, type Visit } from './api'
import { UtmLinkDialog } from './UtmLinkDialog'
import { activeTimeText, scrollText, visitLabel } from './visits'

type Reader = ReadsResponse['readers'][number]

export interface AnalyticsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  recording: boolean
  visibility?: string | null
  publicUrl?: string | null
  onChanged?: () => void
}

const summaryText = (recording: boolean, total: number) =>
  !recording
    ? total > 0
      ? 'Recording is off — these numbers stop growing until you turn it back on.'
      : 'Recording is off. Turn it on to see who opens this artifact.'
    : total === 0
      ? 'Nobody has opened this artifact since recording was turned on.'
      : null

export function AnalyticsSection({
  client,
  artifactId,
  recording,
  visibility,
  publicUrl,
  onChanged,
}: AnalyticsSectionProps) {
  const queryClient = useQueryClient()
  const VisitsHeading = useSectionSubheadingTag()
  const [utmOpen, setUtmOpen] = useState(false)
  const canCreateLink = visibility === 'public' && Boolean(publicUrl)
  const visitsQuery = useQuery({
    queryKey: KEYS.visits(artifactId),
    queryFn: () => client.visits(artifactId),
  })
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
      onChanged?.()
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
  const visitColumns: Column<Visit>[] = [
    { id: 'when', header: 'When', cell: (v) => <Timestamp value={v.started_at} /> },
    { id: 'reader', header: 'Reader', cell: (v) => v.reader.name },
    { id: 'label', header: 'UTM label', cell: (v) => visitLabel(v.utm) },
    { id: 'page', header: 'Page', cell: (v) => v.page_title ?? 'Home' },
    { id: 'active', header: 'Active time', cell: (v) => activeTimeText(v.active_seconds) },
    { id: 'scroll', header: 'Scroll depth', cell: (v) => scrollText(v) },
  ]
  const visits = visitsQuery.data?.visits ?? []
  const visitsTotal = visitsQuery.data?.total ?? 0
  const showVisits = recording || visits.length > 0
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
        per reader every 15 minutes. Signed-in readers are recorded by name; visitors of a public
        link are counted without one.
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
          {showVisits && (
            <div className="tw:flex tw:flex-col tw:gap-2">
              <VisitsHeading className="tw:text-sm section-subheading">Visits</VisitsHeading>
              {visitsQuery.isError ? (
                <Note tone="danger">Could not load visits</Note>
              ) : !visitsQuery.data ? (
                <StateView state="loading" message="Loading visits" />
              ) : visits.length === 0 ? (
                <StateView
                  state="empty"
                  message="No visits measured yet. A visit appears here after someone opens the artifact and interacts with the page."
                />
              ) : (
                <>
                  <IndexBody<Visit>
                    columns={visitColumns}
                    rows={visits}
                    rowKey={(v) => v.id}
                    state="ready"
                    tableClassName="ds-table"
                    messages={{ loading: null, empty: '' }}
                  />
                  <p className="tw:m-0 tw:text-muted-foreground">
                    {visitsTotal > VISITS_PAGE
                      ? `Showing the latest ${visits.length} of ${visitsTotal} visits. `
                      : ''}
                    Time and scroll are an estimate measured in the reader's browser.
                  </p>
                </>
              )}
            </div>
          )}
          {canCreateLink && (
            <div>
              <Button variant="secondary" onClick={() => setUtmOpen(true)}>
                Create UTM link
              </Button>
            </div>
          )}
        </>
      )}
      {canCreateLink && publicUrl && (
        <UtmLinkDialog open={utmOpen} publicUrl={publicUrl} onClose={() => setUtmOpen(false)} />
      )}
    </div>
  )
}
