import { Alert, Button, Checkbox, FileUpload, FormGroup, Label, Select } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  DebouncedSearchInput,
  FactList,
  PanelSteps,
  QUICK_FILTER_THRESHOLD,
  Segmented,
  StateView,
  type Fact,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import {
  ADMIN_DIRECTORY_KEY,
  applyPlan,
  directoryFailure,
  planImport,
  readPlan,
  revertImport,
  revertPlanKey,
  guessedColumns,
  unrecognisedHeaders,
  type ImportChange,
  type ImportChangeKind,
  type ImportMode,
  type ImportPlan,
  type PlanRequest,
} from './api'
import { UploadError, uploadRequest } from './importRequest'
import { importOutcome, planCounts, revertOutcome } from './importSummary'
import type { RevertTarget } from './revertTarget'
import { useBrand } from '../../brand'

const SOURCE_PATTERN = /^(?!admin$)(?!sync:).{1,64}$/s
const NOT_IMPORTED = '__none'
const PREVIEWED = 5

const MODES: { value: ImportMode; label: string }[] = [
  { value: 'replace', label: 'Replace: the file is everyone this source holds' },
  { value: 'upsert', label: 'Upsert: add or update the people in the file, keep the rest' },
  { value: 'delete', label: 'Delete: remove the people in the file from this source' },
]

const FIELDS = [
  { value: NOT_IMPORTED, label: 'Not imported' },
  { value: 'email', label: 'Email' },
  { value: 'name', label: 'Name' },
  { value: 'unit', label: 'Unit' },
  { value: 'unit_path', label: 'Unit path' },
  { value: 'manager_email', label: 'Manager email' },
  { value: 'title', label: 'Title' },
]

const TABS: { value: ImportChangeKind; label: string; count: (plan: ImportPlan) => number }[] = [
  { value: 'added', label: 'Added', count: (plan) => plan.summary.added },
  { value: 'changed', label: 'Changed', count: (plan) => plan.summary.changed },
  { value: 'removed', label: 'Removed', count: (plan) => plan.summary.removed },
  {
    value: 'without_account',
    label: 'Added or changed, no account',
    count: (plan) => plan.summary.changes_without_account,
  },
]

function text(value: unknown): string {
  if (Array.isArray(value)) return value.join(' / ')
  return value === null || value === undefined || value === '' ? '—' : String(value)
}

const FIELD_LABELS: Record<string, string> = {
  name: 'Name',
  unit: 'Unit',
  unit_path: 'Unit path',
  manager_email: 'Manager',
  title: 'Title',
}

export function changeFacts(change: ImportChange): Fact[] {
  const fields = Object.entries(change.fields ?? {})
  if (fields.length === 0) return [{ label: 'Fields', value: 'No change' }]
  return fields.map(([name, diff]) => ({
    label: FIELD_LABELS[name] ?? name,
    key: `${change.email}:${name}`,
    value:
      change.kind === 'changed'
        ? `${text(diff.before)} → ${text(diff.after)}`
        : text(change.kind === 'removed' ? diff.before : diff.after),
  }))
}

function ChangeItems({ label, changes }: { label: string; changes: ImportChange[] }) {
  return (
    <ul aria-label={label} className="tw:flex tw:flex-col tw:gap-4">
      {changes.map((change) => (
        <li key={change.email}>
          <p className="tw:font-medium tw:break-all">{change.email}</p>
          <FactList layout="properties" label={change.email} facts={changeFacts(change)} />
        </li>
      ))}
    </ul>
  )
}

function ChangesList({
  source,
  plan,
  kind,
}: {
  source: string
  plan: ImportPlan
  kind: ImportChangeKind
}) {
  const [q, setQ] = useState('')
  const query = useInfiniteQuery({
    queryKey: [...ADMIN_DIRECTORY_KEY, 'plan', plan.plan_id, kind, q],
    queryFn: ({ pageParam }) => readPlan(source, plan.plan_id, { kind, cursor: pageParam, q }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more_changes ? (last.changes_cursor ?? null) : null),
  })
  const changes = query.data?.pages.flatMap((page) => page.changes ?? []) ?? []
  const total = TABS.find((tab) => tab.value === kind)?.count(plan) ?? 0
  return (
    <>
      {(total > QUICK_FILTER_THRESHOLD || q !== '') && (
        <DebouncedSearchInput
          q={q}
          label="Search people in this list"
          placeholder="Search by email"
          onCommit={setQ}
        />
      )}
      {query.isPending && <StateView state="loading" message="Loading the changes…" />}
      {query.isError && <Alert variant="error">The changes did not load.</Alert>}
      {query.isSuccess && changes.length === 0 && <p>{q ? 'Nobody matches.' : 'Nobody.'}</p>}
      {changes.length > 0 && (
        <ChangeItems label={`People ${kind.replace('_', ' ')}`} changes={changes} />
      )}
      {query.hasNextPage && (
        <Button
          type="button"
          variant="secondary"
          isLoading={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          Load more
        </Button>
      )}
    </>
  )
}

function ReviewBody({
  source,
  plan,
  accepted,
  onAccept,
  nudge,
  discards = 0,
  reverting = false,
}: {
  source: string
  plan: ImportPlan
  accepted: string[]
  onAccept: (code: string, on: boolean) => void
  nudge: number
  discards?: number
  reverting?: boolean
}) {
  const guardsRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (nudge > 0) guardsRef.current?.scrollIntoView({ block: 'nearest' })
  }, [nudge])
  const [tab, setTab] = useState<ImportChangeKind>(
    () => TABS.find((item) => item.count(plan) > 0)?.value ?? 'added',
  )
  return (
    <>
      {discards > 0 && (
        <Alert variant="warning">
          {`Reverting this import also discards the ${pluralize(discards, 'later import')} of ${source}: the source goes back to exactly what it held before this one.`}
        </Alert>
      )}
      {reverting && (
        <Alert variant="info">
          {`The column map, stale limit and mass-removal limit of ${source} go back to what they were then too. Reverting this revert undoes it.`}
        </Alert>
      )}
      <p>{planCounts(plan)}.</p>
      {plan.no_change && <Alert variant="info">This source already holds exactly this file.</Alert>}
      <div ref={guardsRef} className="tw:flex tw:flex-col tw:gap-2">
        {plan.guards.map((guard) => {
          const waiting = nudge > 0 && !accepted.includes(guard.accept)
          return (
            <Alert key={guard.code} variant={waiting ? 'error' : 'warning'}>
              <p>{guard.message}</p>
              {waiting && <p role="alert">Tick Import anyway to apply this import, or cancel.</p>}
              <Checkbox
                checked={accepted.includes(guard.accept)}
                onCheckedChange={(on) => onAccept(guard.accept, on === true)}
              >
                Import anyway
              </Checkbox>
            </Alert>
          )
        })}
      </div>
      {plan.notices.map((notice) => (
        <Alert key={notice.code} variant="info">
          {notice.message}
        </Alert>
      ))}
      <Segmented
        type="single"
        size="small"
        aria-label="People in the import"
        value={tab}
        onValueChange={(next) => next && setTab(next as ImportChangeKind)}
      >
        {TABS.map((item) => (
          <Segmented.Item key={item.value} value={item.value}>
            {`${item.label} (${item.count(plan)})`}
          </Segmented.Item>
        ))}
      </Segmented>
      <ChangesList key={tab} source={source} plan={plan} kind={tab} />
    </>
  )
}

function previewChanges(plan: ImportPlan): ImportChange[] {
  return (plan.changes ?? []).filter((change) => change.kind !== 'removed').slice(0, PREVIEWED)
}

function sourceNamedIn(file: File, body: string): string | undefined {
  try {
    return uploadRequest(file.name, body, 'replace', new Date()).source?.trim() || undefined
  } catch {
    return undefined
  }
}

export interface ImportWizardProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  revert?: RevertTarget | null
  onRevert?: (target: RevertTarget) => void
}

const EMAIL_REQUIRED = 'Choose the column that holds the email address.'

const sourceInvalidText = (brand: string) =>
  `Name the source with 1 to 64 characters, such as hr. ${brand} keeps the name admin and names that start with sync: for itself.`

export function ImportWizard({ open, onOpenChange, revert = null, onRevert }: ImportWizardProps) {
  const invalidSourceText = sourceInvalidText(useBrand().full)
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [source, setSource] = useState('')
  const [sourceChecked, setSourceChecked] = useState(false)
  const [mode, setMode] = useState<ImportMode>('replace')
  const [separator, setSeparator] = useState('/')
  const [request, setRequest] = useState<PlanRequest | null>(null)
  const [plan, setPlan] = useState<ImportPlan | null>(null)
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [fileHeaders, setFileHeaders] = useState<string[]>([])
  const [accepted, setAccepted] = useState<string[]>([])
  const [nudge, setNudge] = useState(0)
  const [applied, setApplied] = useState<ImportPlan | null>(null)
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setFile(null)
      setSource('')
      setSourceChecked(false)
      setMode('replace')
      setSeparator('/')
      setRequest(null)
      setPlan(null)
      setDraft({})
      setFileHeaders([])
      setAccepted([])
      setNudge(0)
      setApplied(null)
    }
  }

  const revertPlan = useQuery({
    queryKey: [...revertPlanKey, revert?.source, revert?.importId],
    queryFn: () => revertImport(revert?.source ?? '', revert?.importId ?? ''),
    enabled: open && revert !== null,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

  const name = revert ? revert.source : source.trim()
  const sourceInvalid = sourceChecked && !SOURCE_PATTERN.test(source.trim())

  const pickFile = (next: File[]) => {
    const picked = next[0] ?? null
    setFile(picked)
    if (!picked) return
    void picked
      .text()
      .then((body) => {
        const named = sourceNamedIn(picked, body)
        if (named) setSource((current) => (current.trim() === '' ? named : current))
      })
      .catch(() => undefined)
  }
  const shown = revert ? (revertPlan.data ?? null) : plan
  const mapping = plan?.summary.columns ?? {}
  const headers = plan
    ? [...Object.keys(mapping), ...(plan.summary.unmapped_columns ?? [])]
    : fileHeaders
  const chosen = (header: string) => draft[header] ?? mapping[header] ?? NOT_IMPORTED
  const hasEmail = headers.some((header) => chosen(header) === 'email')

  const makePlan = async (next: PlanRequest) => {
    try {
      const made = await planImport(name, next)
      setPlan(made)
      setDraft({})
      setAccepted([])
      setNudge(0)
      return null
    } catch (failure) {
      const unrecognised = unrecognisedHeaders(failure)
      if (unrecognised) {
        setPlan(null)
        setFileHeaders(unrecognised)
        setDraft(guessedColumns(failure))
        return null
      }
      return directoryFailure(failure)
    }
  }

  const upload = async () => {
    if (!file) return 'Choose a CSV or JSON file.'
    if (!SOURCE_PATTERN.test(name)) {
      setSourceChecked(true)
      return invalidSourceText
    }
    try {
      const read = uploadRequest(file.name, await file.text(), mode, new Date())
      const next = { ...read.request, unit_path_separator: separator.trim() || '/' }
      setRequest(next)
      return await makePlan(next)
    } catch (failure) {
      return failure instanceof UploadError ? failure.message : directoryFailure(failure)
    }
  }

  const mapColumns = async () => {
    if (!request) return null
    if (plan && Object.keys(draft).length === 0) return null
    const columns: Record<string, string | null> = {}
    for (const header of headers) {
      const field = chosen(header)
      columns[header] = field === NOT_IMPORTED ? null : field
    }
    if (!Object.values(columns).includes('email')) return EMAIL_REQUIRED
    return makePlan({ ...request, columns })
  }

  const finish = async () => {
    if (!shown) return revert ? 'The revert plan is not ready.' : 'Choose a file first.'
    const pending = shown.guards.filter((guard) => !accepted.includes(guard.accept))
    if (pending.length > 0) {
      setNudge((count) => count + 1)
      return 'Tick Import anyway on each warning above to apply this import, or cancel.'
    }
    try {
      const done = await applyPlan(name, shown.plan_id, accepted)
      setApplied(done)
      toast.success(revert ? revertOutcome(done) : importOutcome(done))
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      return null
    } catch (failure) {
      return directoryFailure(failure)
    }
  }

  const uploadStep = (
    <>
      <FileUpload
        accept={{ 'text/csv': ['.csv'], 'application/json': ['.json'] }}
        onFilesChange={pickFile}
      >
        <FileUpload.DropZone
          id="dir-import-drop"
          inputId="dir-import-file"
          aria-label="File to import"
        >
          <Upload aria-hidden size={32} />
          Drop a file here or click to choose
        </FileUpload.DropZone>
        <FileUpload.FileList files={file ? [file] : []} onRemove={() => setFile(null)} />
      </FileUpload>
      <FormGroup state={sourceInvalid ? 'error' : 'default'}>
        <Label htmlFor="dir-import-source">Source</Label>
        <FormGroup.TextInput
          id="dir-import-source"
          autoComplete="off"
          placeholder="hr"
          value={source}
          onValueChange={setSource}
        />
        {sourceInvalid && <FormGroup.Error role="alert">{invalidSourceText}</FormGroup.Error>}
        <FormGroup.Help>
          Importing again under the same name updates that source; another name adds a source.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="dir-import-separator">Levels in a unit path are separated by</Label>
        <FormGroup.TextInput
          id="dir-import-separator"
          autoComplete="off"
          value={separator}
          onValueChange={setSeparator}
        />
        <FormGroup.Help>
          Such as / or &gt;. Only a Unit path column is split; a Unit column stays one unit.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label>What the file means</Label>
        <Select
          aria-label="What the file means"
          items={MODES}
          value={mode}
          onValueChange={(value) => setMode(value as ImportMode)}
        />
      </FormGroup>
    </>
  )

  const columnsStep = (
    <>
      {!plan && (
        <Alert variant="warning">
          No column was recognised as the email address. Choose the column that holds it.
        </Alert>
      )}
      <p>
        Each column of the file and the field it fills. A change plans the import again, and the map
        is saved on the source when you apply it.
      </p>
      {headers.map((header) => (
        <FormGroup key={header}>
          <Label>{header}</Label>
          <Select
            aria-label={`Field for ${header}`}
            items={FIELDS}
            value={chosen(header)}
            onValueChange={(value) => setDraft((current) => ({ ...current, [header]: value }))}
          />
        </FormGroup>
      ))}
      {plan && previewChanges(plan).length > 0 && (
        <ChangeItems label={`The first ${PREVIEWED} people`} changes={previewChanges(plan)} />
      )}
    </>
  )

  const reviewStep = shown ? (
    <ReviewBody
      source={name}
      plan={shown}
      accepted={accepted}
      nudge={nudge}
      discards={shown.summary.discards ?? 0}
      reverting={revert !== null}
      onAccept={(code, on) =>
        setAccepted((current) => (on ? [...current, code] : current.filter((c) => c !== code)))
      }
    />
  ) : revertPlan.isError ? (
    <Alert variant="error">{directoryFailure(revertPlan.error)}</Alert>
  ) : revert ? (
    <StateView state="loading" message="Planning the revert…" />
  ) : null

  const doneBody = applied && (
    <>
      <p>{revert ? revertOutcome(applied) : importOutcome(applied)}</p>
      {applied.summary.without_account > 0 && (
        <p>{`${pluralize(applied.summary.without_account, 'person', 'people')} without an account yet.`}</p>
      )}
      {revert ? (
        <p>Reverted. The source holds what it held before.</p>
      ) : (
        !applied.no_change &&
        onRevert && (
          <Button
            type="button"
            variant="secondary"
            onClick={() => onRevert({ source: name, importId: applied.plan_id })}
          >
            Revert this import
          </Button>
        )
      )}
    </>
  )

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title={revert ? `Revert an import of ${revert.source}` : 'Import a file'}
      subtitle="You see who is added, changed and removed before anything is written."
      label={revert ? 'Revert steps' : 'Import steps'}
      dirty={!revert && file !== null}
      steps={
        revert
          ? [{ label: 'Review', body: reviewStep }]
          : [
              {
                label: 'Upload',
                body: uploadStep,
                validate: upload,
                clearsError: (message: string) => message === invalidSourceText,
                submitLabel: 'Read the file',
                busyLabel: 'Reading…',
              },
              {
                label: 'Columns',
                body: columnsStep,
                validate: mapColumns,
                clearsError: (message: string) => message === EMAIL_REQUIRED && hasEmail,
              },
              { label: 'Review', body: reviewStep },
            ]
      }
      finishLabel={
        revert
          ? 'Apply the revert'
          : plan?.mode === 'delete'
            ? 'Remove these people'
            : 'Apply the import'
      }
      busyLabel="Importing…"
      onFinish={finish}
      result={{ label: 'Done', body: doneBody, doneLabel: 'Done' }}
    />
  )
}
