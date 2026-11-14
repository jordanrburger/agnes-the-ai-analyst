import { Alert, Button, Checkbox, FileUpload, FormGroup, Label, Select } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { FactList, PanelSteps, Segmented, StateView, type Fact } from '../../patterns'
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
  type ImportChange,
  type ImportChangeKind,
  type ImportMode,
  type ImportPlan,
  type PlanRequest,
} from './api'
import { UploadError, uploadRequest } from './importRequest'
import { importOutcome, planCounts } from './importSummary'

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
  { value: 'kept', label: 'Kept', count: (plan) => plan.summary.unchanged },
  {
    value: 'without_account',
    label: 'Without an account',
    count: (plan) => plan.summary.without_account,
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

function ChangesList({
  source,
  plan,
  kind,
}: {
  source: string
  plan: ImportPlan
  kind: ImportChangeKind
}) {
  const query = useInfiniteQuery({
    queryKey: [...ADMIN_DIRECTORY_KEY, 'plan', plan.plan_id, kind],
    queryFn: ({ pageParam }) => readPlan(source, plan.plan_id, { kind, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more_changes ? (last.changes_cursor ?? null) : null),
  })
  const changes = query.data?.pages.flatMap((page) => page.changes ?? []) ?? []
  if (query.isPending) return <StateView state="loading" message="Loading the changes…" />
  if (query.isError) return <Alert variant="error">The changes did not load.</Alert>
  if (changes.length === 0) return <p>Nobody.</p>
  return (
    <>
      <ul aria-label={`People ${kind.replace('_', ' ')}`} className="tw:flex tw:flex-col tw:gap-4">
        {changes.map((change) => (
          <li key={change.email}>
            <p className="tw:font-medium tw:break-all">{change.email}</p>
            <FactList layout="properties" label={change.email} facts={changeFacts(change)} />
          </li>
        ))}
      </ul>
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
}: {
  source: string
  plan: ImportPlan
  accepted: string[]
  onAccept: (code: string, on: boolean) => void
  nudge: number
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

function previewFacts(plan: ImportPlan): Fact[] {
  return (plan.changes ?? [])
    .filter((change) => change.kind !== 'removed')
    .slice(0, PREVIEWED)
    .map((change) => ({
      label: change.email,
      value:
        Object.entries(change.fields ?? {})
          .map(([name, diff]) => `${name}: ${text(diff.after)}`)
          .join(' · ') || 'No fields',
    }))
}

export interface ImportWizardProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function ImportWizard({ open, onOpenChange }: ImportWizardProps) {
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [source, setSource] = useState('')
  const [mode, setMode] = useState<ImportMode>('replace')
  const [separator, setSeparator] = useState('/')
  const [request, setRequest] = useState<PlanRequest | null>(null)
  const [plan, setPlan] = useState<ImportPlan | null>(null)
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [accepted, setAccepted] = useState<string[]>([])
  const [nudge, setNudge] = useState(0)
  const [applied, setApplied] = useState<ImportPlan | null>(null)
  const [reverted, setReverted] = useState(false)
  const [reverting, setReverting] = useState(false)
  const [revertError, setRevertError] = useState<string | null>(null)
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setFile(null)
      setSource('')
      setMode('replace')
      setSeparator('/')
      setRequest(null)
      setPlan(null)
      setDraft({})
      setAccepted([])
      setNudge(0)
      setApplied(null)
      setReverted(false)
      setRevertError(null)
    }
  }

  const name = source.trim()
  const mapping = plan?.summary.columns ?? {}
  const headers = [...Object.keys(mapping), ...(plan?.summary.unmapped_columns ?? [])]
  const chosen = (header: string) => draft[header] ?? mapping[header] ?? NOT_IMPORTED

  const makePlan = async (next: PlanRequest) => {
    try {
      const made = await planImport(name, next)
      setPlan(made)
      setDraft({})
      setAccepted([])
      setNudge(0)
      return null
    } catch (failure) {
      return directoryFailure(failure)
    }
  }

  const upload = async () => {
    if (!file) return 'Choose a CSV or JSON file.'
    if (!SOURCE_PATTERN.test(name))
      return 'Name the source with 1 to 64 characters, such as hr. The names admin and sync: are taken by Agnes.'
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
    if (!request || Object.keys(draft).length === 0) return null
    const columns: Record<string, string> = {}
    for (const header of headers) {
      const field = chosen(header)
      if (field !== NOT_IMPORTED) columns[header] = field
    }
    return makePlan({ ...request, columns })
  }

  const finish = async () => {
    if (!plan) return 'Choose a file first.'
    const pending = plan.guards.filter((guard) => !accepted.includes(guard.accept))
    if (pending.length > 0) {
      setNudge((count) => count + 1)
      return 'Tick Import anyway on each warning above to apply this import, or cancel.'
    }
    try {
      const done = await applyPlan(name, plan.plan_id, accepted)
      setApplied(done)
      toast.success(importOutcome(done))
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      return null
    } catch (failure) {
      return directoryFailure(failure)
    }
  }

  const revert = async () => {
    if (!applied) return
    setReverting(true)
    setRevertError(null)
    try {
      const undo = await revertImport(name, applied.plan_id)
      await applyPlan(name, undo.plan_id, [])
      setReverted(true)
      toast.success(`Reverted the import of ${name}.`)
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    } catch (failure) {
      setRevertError(directoryFailure(failure))
    } finally {
      setReverting(false)
    }
  }

  const uploadStep = (
    <>
      <FileUpload
        accept={{ 'text/csv': ['.csv'], 'application/json': ['.json'] }}
        onFilesChange={(next) => setFile(next[0] ?? null)}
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
      <FormGroup>
        <Label htmlFor="dir-import-source">Source</Label>
        <FormGroup.TextInput
          id="dir-import-source"
          autoComplete="off"
          placeholder="hr"
          value={source}
          onValueChange={setSource}
        />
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
      {plan && previewFacts(plan).length > 0 && (
        <FactList
          layout="properties"
          wrapLabels
          label={`The first ${PREVIEWED} people`}
          facts={previewFacts(plan)}
        />
      )}
    </>
  )

  const reviewStep = plan ? (
    <ReviewBody
      source={name}
      plan={plan}
      accepted={accepted}
      nudge={nudge}
      onAccept={(code, on) =>
        setAccepted((current) => (on ? [...current, code] : current.filter((c) => c !== code)))
      }
    />
  ) : null

  const doneBody = applied && (
    <>
      <p>{importOutcome(applied)}</p>
      {applied.summary.without_account > 0 && (
        <p>{`${pluralize(applied.summary.without_account, 'person', 'people')} without an account yet.`}</p>
      )}
      {revertError && <Alert variant="error">{revertError}</Alert>}
      {reverted ? (
        <p>Reverted. The source holds what it held before.</p>
      ) : (
        !applied.no_change && (
          <Button
            type="button"
            variant="secondary"
            isLoading={reverting}
            onClick={() => void revert()}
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
      title="Import a file"
      subtitle="You see who is added, changed and removed before anything is written."
      label="Import steps"
      dirty={file !== null}
      steps={[
        {
          label: 'Upload',
          body: uploadStep,
          validate: upload,
          submitLabel: 'Read the file',
          busyLabel: 'Reading…',
        },
        { label: 'Columns', body: columnsStep, validate: mapColumns },
        { label: 'Review', body: reviewStep },
      ]}
      finishLabel={plan?.mode === 'delete' ? 'Remove these people' : 'Apply the import'}
      busyLabel="Importing…"
      onFinish={finish}
      result={{ label: 'Done', body: doneBody, doneLabel: 'Done' }}
    />
  )
}
