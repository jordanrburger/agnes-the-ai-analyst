import { Button, Checkbox, FormGroup, Label, RadioGroup, Select } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { Database, Lock, Users } from '@keboola/design/icons'
import { useChoiceOrientation } from './useChoiceOrientation'
import { ChoiceList, Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { AccountPicker } from './AccountPicker'
import { KEYS, type ArtifactDetailApi, type DataPanel, type DataSettingsUpdate } from './api'
import { CodeReviewPanel } from './CodeReviewPanel'
import {
  DATA_MODES,
  cadenceItems,
  dataBody,
  dataForm,
  dataStatus,
  isDataMode,
  type DataForm,
} from './data'
import { DataQueries } from './DataQueries'
import { VersionLocks, type SaveVersionLock } from './VersionLock'
import { ViewerAuthorsNote } from './ViewerAuthorsNote'
import { humanError } from '../../api/errorMessages'

export interface DataSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  panel: DataPanel
  pageAdmin: boolean
  redesigned?: boolean
  onDirtyChange?: (dirty: boolean) => void
}

const POLL_MS = 2000
const POLL_TRIES = 15

export function DataSection({
  client,
  artifactId,
  panel,
  pageAdmin,
  redesigned = false,
  onDirtyChange,
}: DataSectionProps) {
  const queryClient = useQueryClient()
  const orientation = useChoiceOrientation()
  const [baseline, setBaseline] = useState(() => dataForm(panel))
  const cadenceId = useId()
  const [form, setForm] = useState<DataForm>(() => dataForm(panel))
  const dirty = JSON.stringify(form) !== JSON.stringify(baseline)
  const latest = dataForm(panel)
  const [sourceRevision, setSourceRevision] = useState(() => JSON.stringify(latest))
  const revision = JSON.stringify(latest)
  if (redesigned && !dirty && revision !== sourceRevision) {
    setSourceRevision(revision)
    setBaseline(latest)
    setForm(latest)
  }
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
    mutationFn: (request: { body: DataSettingsUpdate; submitted: DataForm }) =>
      client.saveDataSettings(artifactId, request.body),
    onSuccess: (_, request) => {
      setBaseline(request.submitted)
      toast.success('Data settings saved')
      reload()
    },
    onError: (error) => setProblem(`Could not save data settings: ${error.message}`),
  })
  const saveLock: SaveVersionLock = async (name, lock) => {
    await client.saveDataSettings(artifactId, { certified_locks: { [name]: lock } })
    if (!lock && saved === 'shared')
      setWaiting({ generation: manifest.data?.generation ?? 0, tries: 0 })
    reload()
  }
  const refresh = useMutation({
    mutationFn: () => client.refreshData(artifactId),
    onSuccess: () => {
      toast.success('Refresh requested')
      setWaiting({ generation: manifest.data?.generation ?? 0, tries: 0 })
    },
    onError: (error) => setProblem(`Could not start the refresh: ${error.message}`),
  })
  useEffect(
    () => onDirtyChange?.(redesigned && (dirty || save.isPending)),
    [onDirtyChange, redesigned, dirty, save.isPending],
  )
  const locked = !panel.viewer_authors.approved && !pageAdmin && saved !== 'viewer'
  const status = manifest.data ? dataStatus(manifest.data) : null

  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        An artifact can show live numbers from the catalog. Choose whose access the numbers are
        fetched with.
      </p>
      {redesigned ? (
        <>
          <RadioGroup
            aria-label="Live data mode"
            variant="radio-block"
            orientation={orientation}
            value={form.mode}
            disabled={save.isPending}
            onValueChange={(mode) => {
              if (isDataMode(mode)) set({ mode })
            }}
          >
            {DATA_MODES.map((mode) => (
              <RadioGroup.Item key={mode.value} value={mode.value} description={mode.description}>
                {mode.value === 'none' ? (
                  <Lock size={18} />
                ) : mode.value === 'shared' ? (
                  <Database size={18} />
                ) : (
                  <Users size={18} />
                )}{' '}
                {mode.title}
              </RadioGroup.Item>
            ))}
          </RadioGroup>
          {form.mode === 'shared' && (
            <AccountPicker
              panel={panel}
              value={form.account}
              pageAdmin={pageAdmin}
              onChange={(account) => set({ account })}
            />
          )}
          {form.mode === 'viewer' && (
            <ViewerAuthorsNote authors={panel.viewer_authors} pageAdmin={pageAdmin} />
          )}
        </>
      ) : (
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
      )}
      {(!redesigned || form.mode !== 'none') && (
        <>
          <FormGroup>
            <Label htmlFor={cadenceId}>Refresh at most</Label>
            <Select
              id={cadenceId}
              items={cadenceItems(panel, form.cadence)}
              value={String(form.cadence)}
              onValueChange={(value) => value && set({ cadence: Number(value) })}
            />
            <span className="tw:text-muted-foreground">
              The shortest gap between two data refreshes: readers opening the artifact more often
              reuse the last result, so a busy artifact never hammers the warehouse.
            </span>
          </FormGroup>
          {panel.remote_tables_available && (
            <Checkbox checked={form.remote} onCheckedChange={(remote: boolean) => set({ remote })}>
              Allow queries on warehouse tables that are queried live (slower, may incur warehouse
              cost)
            </Checkbox>
          )}
        </>
      )}
      {redesigned && dirty && (
        <p role="status">Unsaved data settings. Published queries still use the saved settings.</p>
      )}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          size="small"
          disabled={save.isPending}
          disabledReason={
            form.mode === 'viewer' && locked
              ? 'Only an approved author or an admin can let viewers query live data.'
              : redesigned && !dirty
                ? 'Nothing to save yet.'
                : undefined
          }
          onClick={() => {
            setProblem(null)
            try {
              save.mutate({ body: dataBody(form, panel), submitted: { ...form } })
            } catch (failure) {
              setProblem(failure instanceof Error ? failure.message : String(failure))
            }
          }}
        >
          {save.isPending ? 'Saving…' : 'Save data settings'}
        </Button>
        {redesigned && (
          <Button
            variant="invisible"
            size="small"
            disabled={save.isPending}
            disabledReason={dirty ? undefined : 'Nothing to reset.'}
            onClick={() => {
              setForm(dataForm(panel))
              setBaseline(dataForm(panel))
              setSourceRevision(JSON.stringify(dataForm(panel)))
              setProblem(null)
            }}
          >
            Cancel
          </Button>
        )}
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
        <Note tone="danger">{humanError(manifest.error)}</Note>
      ) : (
        manifest.data && (
          <>
            {status && (
              <span className={status.failed ? 'tw:text-destructive' : 'tw:text-muted-foreground'}>
                {status.text}
              </span>
            )}
            <DataQueries
              mode={manifest.data.mode}
              queries={manifest.data.queries}
              fetches={manifest.data.fetches ?? []}
              saveLock={saveLock}
            />
          </>
        )
      )}
      <VersionLocks locks={panel.settings?.certified_locks ?? []} save={saveLock} />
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
