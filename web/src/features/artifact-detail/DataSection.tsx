import { Button, Checkbox, FormGroup, Label, Select } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { ChoiceList, Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { AccountPicker } from './AccountPicker'
import { KEYS, type ArtifactDetailApi, type DataPanel, type DataSettingsUpdate } from './api'
import { CodeReviewPanel } from './CodeReviewPanel'
import { DATA_MODES, cadenceItems, dataBody, dataForm, dataStatus, type DataForm } from './data'
import { DataQueries } from './DataQueries'
import { ViewerAuthorsNote } from './ViewerAuthorsNote'

export interface DataSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  panel: DataPanel
  pageAdmin: boolean
}

const POLL_MS = 2000
const POLL_TRIES = 15

export function DataSection({ client, artifactId, panel, pageAdmin }: DataSectionProps) {
  const queryClient = useQueryClient()
  const cadenceId = useId()
  const [form, setForm] = useState<DataForm>(() => dataForm(panel))
  const [problem, setProblem] = useState<string | null>(null)
  const [waiting, setWaiting] = useState<{ generation: number; tries: number } | null>(null)
  const manifest = useQuery({
    queryKey: KEYS.data(artifactId),
    queryFn: async () => {
      const next = await client.data(artifactId)
      setWaiting((current) =>
        current && next.generation === current.generation && current.tries < POLL_TRIES
          ? { ...current, tries: current.tries + 1 }
          : null,
      )
      return next
    },
    refetchInterval: waiting ? POLL_MS : false,
  })
  const saved = panel.settings?.data_mode
  const review = useQuery({
    queryKey: KEYS.codeReview(artifactId),
    queryFn: () => client.codeReview(artifactId),
    enabled: saved === 'viewer',
  })
  const set = (patch: Partial<DataForm>) => setForm((current) => ({ ...current, ...patch }))
  const reload = () => {
    void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId), exact: true })
    void queryClient.invalidateQueries({ queryKey: KEYS.data(artifactId) })
    void queryClient.invalidateQueries({ queryKey: KEYS.codeReview(artifactId) })
  }
  const save = useMutation({
    mutationFn: (body: DataSettingsUpdate) => client.saveDataSettings(artifactId, body),
    onSuccess: () => {
      toast.success('Data settings saved')
      reload()
    },
    onError: (error) => setProblem(`Could not save data settings: ${error.message}`),
  })
  const refresh = useMutation({
    mutationFn: () => client.refreshData(artifactId),
    onSuccess: () => {
      toast.success('Refresh requested')
      setWaiting({ generation: manifest.data?.generation ?? 0, tries: 0 })
    },
    onError: (error) => setProblem(`Could not start the refresh: ${error.message}`),
  })
  const locked = !panel.viewer_authors.approved && !pageAdmin && saved !== 'viewer'
  const status = manifest.data ? dataStatus(manifest.data) : null

  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        An artifact can show live numbers from the catalog. Choose whose access the numbers are
        fetched with.
      </p>
      <ChoiceList
        label="Live data"
        describe="always"
        value={form.mode}
        onChange={(mode) => set({ mode })}
        items={DATA_MODES.map((mode) => ({
          ...mode,
          detail:
            mode.value === 'shared' ? (
              <AccountPicker
                panel={panel}
                value={form.account}
                pageAdmin={pageAdmin}
                onChange={(account) => set({ account })}
              />
            ) : mode.value === 'viewer' ? (
              <ViewerAuthorsNote authors={panel.viewer_authors} pageAdmin={pageAdmin} />
            ) : undefined,
        }))}
      />
      <FormGroup>
        <Label htmlFor={cadenceId}>Refresh at most</Label>
        <Select
          id={cadenceId}
          items={cadenceItems(panel, form.cadence)}
          value={String(form.cadence)}
          onValueChange={(value) => value && set({ cadence: Number(value) })}
        />
        <span className="tw:text-muted-foreground">
          The shortest gap between two data refreshes: readers opening the artifact more often reuse
          the last result, so a busy artifact never hammers the warehouse.
        </span>
      </FormGroup>
      {panel.remote_tables_available && (
        <Checkbox checked={form.remote} onCheckedChange={(remote: boolean) => set({ remote })}>
          Allow queries on warehouse tables that are queried live (slower, may incur warehouse cost)
        </Checkbox>
      )}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          size="small"
          disabled={save.isPending}
          disabledReason={
            form.mode === 'viewer' && locked
              ? 'Only an approved author or an admin can let viewers query live data.'
              : undefined
          }
          onClick={() => {
            setProblem(null)
            try {
              save.mutate(dataBody(form, panel))
            } catch (failure) {
              setProblem(failure instanceof Error ? failure.message : String(failure))
            }
          }}
        >
          {save.isPending ? 'Saving…' : 'Save data settings'}
        </Button>
        {saved === 'shared' && (
          <Button
            variant="secondary"
            size="small"
            disabled={refresh.isPending}
            disabledReason={waiting !== null ? 'A refresh is already on its way.' : undefined}
            onClick={() => {
              setProblem(null)
              refresh.mutate()
            }}
          >
            {refresh.isPending || waiting ? 'Refreshing…' : 'Refresh now'}
          </Button>
        )}
      </div>
      {problem && (
        <Note tone="danger" role="alert">
          {problem}
        </Note>
      )}
      {manifest.isPending ? (
        <StateView state="loading" message="Loading the data status…" />
      ) : manifest.error ? (
        <Note tone="danger">{manifest.error.message}</Note>
      ) : (
        manifest.data && (
          <>
            {status && (
              <span className={status.failed ? 'tw:text-destructive' : 'tw:text-muted-foreground'}>
                {status.text}
              </span>
            )}
            <DataQueries mode={manifest.data.mode} queries={manifest.data.queries} />
          </>
        )
      )}
      {review.data?.applies && (
        <CodeReviewPanel
          client={client}
          artifactId={artifactId}
          review={review.data}
          pageAdmin={pageAdmin}
        />
      )}
    </div>
  )
}
