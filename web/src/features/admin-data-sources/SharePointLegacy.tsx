import {
  Button,
  ButtonInline,
  Checkbox,
  FormGroup,
  Label,
  Select,
  TextInput,
} from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, DialogShell, FactList, Note, SidePanelSection } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { AdminDataSourcesClient } from './api'
import {
  EMPTY_SPLIT,
  consolidateBody,
  consolidatePreview,
  looseFilesText,
  mergePreview,
  splitApplyBody,
  splitPlan,
  splitPlanQuery,
  splitProblem,
  type ConsolidatePreview,
  type MergePreview,
  type SplitForm,
  type SplitPlanView,
} from './spLegacy'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

function message(error: unknown, fallback: string): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const detail = error.detail as { message?: unknown; error?: unknown }
    if (detail.error === 'no_siblings_found')
      return "No sibling connections found (named like this one's own split family) — nothing to merge."
    if (detail.error === 'sibling_already_merged')
      return 'A sibling connection was already merged into another target.'
    if (typeof detail.message === 'string') return detail.message
    if (typeof detail.error === 'string') return detail.error
  }
  if (error instanceof ApiError && typeof error.detail === 'string') return error.detail
  return error instanceof Error && error.message ? error.message : fallback
}

type Dialog = 'split' | 'consolidate' | 'merge' | null

interface Props {
  connectionId: string
  client: AdminDataSourcesClient
}

export function SharePointLegacy({ connectionId, client }: Props) {
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<Dialog>(null)
  const done = () => {
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    void queryClient.invalidateQueries({ queryKey: ['admin-source-connection', connectionId] })
  }
  const close = () => setDialog(null)
  return (
    <>
      <SidePanelSection
        title="Legacy tools"
        description="For sites split by hand before crawls were sharded automatically."
        end={
          <>
            <ButtonInline onClick={() => setDialog('split')}>Split…</ButtonInline>
            <ButtonInline onClick={() => setDialog('consolidate')}>Consolidate…</ButtonInline>
            <ButtonInline onClick={() => setDialog('merge')}>Merge back…</ButtonInline>
          </>
        }
      />
      {dialog === 'split' && (
        <SplitDialog client={client} connectionId={connectionId} onClose={close} onDone={done} />
      )}
      {dialog === 'consolidate' && (
        <ConsolidateDialog
          client={client}
          connectionId={connectionId}
          onClose={close}
          onDone={done}
        />
      )}
      {dialog === 'merge' && (
        <MergeDialog client={client} connectionId={connectionId} onClose={close} onDone={done} />
      )}
    </>
  )
}

interface DialogProps {
  client: AdminDataSourcesClient
  connectionId: string
  onClose: () => void
  onDone: () => void
}

const CHOICE_UNCHANGED = 'unchanged'

function SplitDialog({ client, connectionId, onClose, onDone }: DialogProps) {
  const [form, setForm] = useState<SplitForm>(EMPTY_SPLIT)
  const [plan, setPlan] = useState<SplitPlanView | null>(null)
  const [start, setStart] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const update = (patch: Partial<SplitForm>) => {
    setForm({ ...form, ...patch })
    setPlan(null)
  }
  const preview = () => {
    const problem = splitProblem(form)
    if (problem) {
      setError(problem)
      return
    }
    setBusy(true)
    setError(null)
    client
      .spSplitPlan(connectionId, splitPlanQuery(form))
      .then((body) => setPlan(splitPlan(body)))
      .catch((e: unknown) => setError(message(e, 'The split plan could not be computed.')))
      .finally(() => setBusy(false))
  }
  const create = () => {
    setBusy(true)
    setError(null)
    client
      .spSplit(connectionId, splitApplyBody(form, start))
      .then((body) => {
        const created = Array.isArray((body as { connections?: unknown })?.connections)
          ? (body as { connections: unknown[] }).connections.length
          : 0
        toast.success(`Created ${pluralize(created, 'connection')}.`)
        onDone()
        onClose()
      })
      .catch((e: unknown) => setError(message(e, 'The split could not be created.')))
      .finally(() => setBusy(false))
  }
  const loose = plan ? looseFilesText(plan.looseFiles, false) : null
  return (
    <DialogShell
      open
      size="large"
      title="Split into connections (deprecated)"
      onDismiss={onClose}
      error={error ?? undefined}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          {plan && plan.parts.length > 0 ? (
            <Button type="button" variant="primary" disabled={busy} onClick={create}>
              {busy ? 'Creating…' : `Create ${pluralize(plan.parts.length, 'connection')}`}
            </Button>
          ) : (
            <Button type="button" variant="primary" disabled={busy} onClick={preview}>
              {busy ? 'Computing…' : 'Preview split'}
            </Button>
          )}
        </>
      }
    >
      <p>
        Large sites shard themselves automatically when a crawl runs. Use this only to split a site
        into separate connections by hand.
      </p>
      <FormGroup>
        <Label htmlFor="sp-split-n">Number of parts</Label>
        <TextInput
          id="sp-split-n"
          inputMode="numeric"
          value={form.n}
          onValueChange={(n) => update({ n })}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sp-split-since">
          Only count and crawl documents modified on/after (optional)
        </Label>
        <TextInput
          id="sp-split-since"
          type="date"
          value={form.minModified}
          onValueChange={(minModified) => update({ minModified })}
        />
      </FormGroup>
      <FormGroup>
        <Label>Claim extraction transport for every part (optional)</Label>
        <Select
          aria-label="Claim extraction transport for every part"
          items={[
            { value: CHOICE_UNCHANGED, label: 'Unchanged' },
            { value: 'sync', label: 'Sync' },
            { value: 'batch', label: 'Batch' },
          ]}
          value={form.transport || CHOICE_UNCHANGED}
          onValueChange={(v: string) => update({ transport: v === CHOICE_UNCHANGED ? '' : v })}
        />
      </FormGroup>
      <FormGroup>
        <Label>Retry mode for every part (optional)</Label>
        <Select
          aria-label="Retry mode for every part"
          items={[
            { value: CHOICE_UNCHANGED, label: 'Unchanged' },
            { value: 'off', label: 'Off' },
            { value: 'on_gate_fail', label: 'On gate fail' },
            { value: 'always', label: 'Always' },
          ]}
          value={form.retryMode || CHOICE_UNCHANGED}
          onValueChange={(v: string) => update({ retryMode: v === CHOICE_UNCHANGED ? '' : v })}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sp-split-collection-id">
          Route to an existing collection (optional — overrides the default)
        </Label>
        <TextInput
          id="sp-split-collection-id"
          value={form.collectionId}
          onValueChange={(collectionId) => update({ collectionId })}
          placeholder="collection id"
          autoComplete="off"
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sp-split-collection-name">…or create a new collection with this name</Label>
        <TextInput
          id="sp-split-collection-name"
          value={form.collectionName}
          onValueChange={(collectionName) => update({ collectionName })}
          placeholder="e.g. Contracts Site"
          autoComplete="off"
        />
      </FormGroup>
      <Checkbox
        id="sp-split-per-folder"
        checked={form.perFolder}
        onCheckedChange={(on) => update({ perFolder: on === true })}
      >
        One collection per folder instead (old default) — forks the site across as many collections
        as there are folders
      </Checkbox>
      {plan && (
        <>
          {plan.parts.length > 0 ? (
            <FactList
              layout="properties"
              label="Parts"
              facts={plan.parts.map((p) => ({
                key: p.key,
                label: p.name,
                value: `${pluralize(p.folders, 'folder')} · ${pluralize(p.documents, 'document')}`,
              }))}
            />
          ) : (
            <Note tone="neutral">
              No folders found at the drive root, so there is nothing to split. Add folders to the
              site, or use Consolidate or Merge back for a site already split.
            </Note>
          )}
          <p>{`Total documents across all folders: ${formatNumber(plan.total)}`}</p>
          {plan.collection && <p>{plan.collection}</p>}
          {loose && <Note tone="warn">{loose}</Note>}
          {plan.parts.length > 0 && (
            <Checkbox
              id="sp-split-start"
              checked={start}
              onCheckedChange={(on) => setStart(on === true)}
            >
              Start each part&apos;s crawl immediately after creating it
            </Checkbox>
          )}
        </>
      )}
    </DialogShell>
  )
}

function ConsolidateDialog({ client, connectionId, onClose, onDone }: DialogProps) {
  const [name, setName] = useState('')
  const [targetId, setTargetId] = useState('')
  const [siblings, setSiblings] = useState(false)
  const [preview, setPreview] = useState<ConsolidatePreview | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const form = { name, targetId, siblings }
  const reset = () => setPreview(null)
  const run = (dryRun: boolean) => {
    const body = consolidateBody(form, dryRun)
    if (typeof body === 'string') {
      setError(body)
      return
    }
    setBusy(true)
    setError(null)
    client
      .spConsolidate(connectionId, body)
      .then((raw) => {
        if (dryRun) {
          setPreview(consolidatePreview(raw))
          return
        }
        const r = raw as { sources?: unknown[]; target?: { name?: string }; files_moved?: number }
        toast.success(
          `Folded ${pluralize((r.sources ?? []).length, 'collection')} into “${r.target?.name ?? name}” (${pluralize(r.files_moved ?? 0, 'document')}).`,
        )
        onDone()
        onClose()
      })
      .catch((e: unknown) => {
        setConfirming(false)
        setError(message(e, 'The consolidation failed.'))
      })
      .finally(() => setBusy(false))
  }
  const executable = preview !== null && preview.sources > 0 && preview.problems.length === 0
  return (
    <>
      <DialogShell
        open
        size="large"
        title="Consolidate collections"
        onDismiss={onClose}
        error={error ?? undefined}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={onClose}>
              Cancel
            </Button>
            {executable ? (
              <Button
                type="button"
                variant="primary"
                disabled={busy}
                onClick={() => setConfirming(true)}
              >
                {`Execute — fold ${pluralize(preview.sources, 'collection')}`}
              </Button>
            ) : (
              <Button type="button" variant="primary" disabled={busy} onClick={() => run(true)}>
                {busy ? 'Checking…' : 'Preview'}
              </Button>
            )}
          </>
        }
      >
        <p>
          The after-the-fact fix for a site already split across many per-scope collections: fold
          this connection&apos;s collections into one target.
        </p>
        <FormGroup>
          <Label htmlFor="sp-consolidate-name">New collection name</Label>
          <TextInput
            id="sp-consolidate-name"
            value={name}
            onValueChange={(v) => {
              setName(v)
              reset()
            }}
            placeholder="e.g. Contracts Site"
            autoComplete="off"
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="sp-consolidate-target">…or fold into an existing collection id</Label>
          <TextInput
            id="sp-consolidate-target"
            value={targetId}
            onValueChange={(v) => {
              setTargetId(v)
              reset()
            }}
            placeholder="collection id"
            autoComplete="off"
          />
        </FormGroup>
        <Checkbox
          id="sp-consolidate-siblings"
          checked={siblings}
          onCheckedChange={(on) => {
            setSiblings(on === true)
            reset()
          }}
        >
          Also fold every other connection from the same site split into this target
        </Checkbox>
        {preview && (
          <>
            <p>{preview.summary}</p>
            {preview.problems.map((p) => (
              <Note key={p} tone="danger">
                {p}
              </Note>
            ))}
          </>
        )}
      </DialogShell>
      <ConfirmAction
        open={confirming}
        title="Consolidate the collections?"
        body="This moves documents, chunks and claims into the target and cannot be undone."
        confirmLabel="Consolidate"
        busyLabel="Consolidating…"
        busy={busy}
        onCancel={() => setConfirming(false)}
        onConfirm={() => run(false)}
      />
    </>
  )
}

function MergeDialog({ client, connectionId, onClose, onDone }: DialogProps) {
  const [name, setName] = useState('')
  const [preview, setPreview] = useState<MergePreview | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const run = (dryRun: boolean) => {
    const target = name.trim()
    if (!target) {
      setError('Name the target collection first.')
      return
    }
    setBusy(true)
    setError(null)
    client
      .spMergeSplits(connectionId, target, dryRun)
      .then((raw) => {
        if (dryRun) {
          setPreview(mergePreview(raw, target))
          return
        }
        const r = raw as { siblings?: unknown[]; target?: { name?: string } }
        toast.success(
          `Merged ${pluralize((r.siblings ?? []).length, 'sibling connection')} into “${r.target?.name ?? target}”.`,
        )
        onDone()
        onClose()
      })
      .catch((e: unknown) => {
        setConfirming(false)
        setError(message(e, 'The merge failed.'))
      })
      .finally(() => setBusy(false))
  }
  return (
    <>
      <DialogShell
        open
        title="Merge split parts back"
        onDismiss={onClose}
        error={error ?? undefined}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={onClose}>
              Cancel
            </Button>
            {preview?.ok ? (
              <Button
                type="button"
                variant="primary"
                disabled={busy}
                onClick={() => setConfirming(true)}
              >
                {`Execute — merge ${pluralize(preview.siblings, 'connection')}`}
              </Button>
            ) : (
              <Button type="button" variant="primary" disabled={busy} onClick={() => run(true)}>
                {busy ? 'Checking…' : 'Preview'}
              </Button>
            )}
          </>
        }
      >
        <p>Folds every sibling connection from this site&apos;s split back into this connection.</p>
        <FormGroup>
          <Label htmlFor="sp-merge-name">Target collection name (a new one is created)</Label>
          <TextInput
            id="sp-merge-name"
            value={name}
            onValueChange={(v) => {
              setName(v)
              setPreview(null)
            }}
            placeholder="e.g. Contracts Site"
            autoComplete="off"
          />
        </FormGroup>
        {preview && <Note tone={preview.ok ? 'neutral' : 'warn'}>{preview.text}</Note>}
      </DialogShell>
      <ConfirmAction
        open={confirming}
        title="Merge the split parts back?"
        body={preview?.text}
        confirmLabel="Merge"
        busyLabel="Merging…"
        busy={busy}
        onCancel={() => setConfirming(false)}
        onConfirm={() => run(false)}
      />
    </>
  )
}
