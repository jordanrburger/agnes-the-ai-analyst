import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  FactList,
  FactStrip,
  Note,
  StateView,
  StatusMark,
  Timestamp,
  formatNumber,
  runStatus,
  type Fact,
} from '../../patterns'
import { FailedState } from './FailedState'
import {
  INVENTORY_ERRORS,
  type InventoryProgress,
  KNOWLEDGE_IMPORT_KEY,
  STAGE_LABELS,
  importErrorMessage,
  isRunning,
  progressOf,
  type KnowledgeImportRow,
  type knowledgeImportApi,
} from './knowledgeImportApi'

type Api = ReturnType<typeof knowledgeImportApi>

const STAGE_STATE_WORDS = {
  done: 'Read',
  partial: 'Partly read',
  running: 'Reading',
  pending: 'Waiting',
  not_covered: 'Not covered',
} as const

export function inventoryRunStatus(row: Pick<KnowledgeImportRow, 'state' | 'error'>) {
  if (row.state === 'inventory_queued') return runStatus('queued')
  if (row.state === 'inventory_running') return runStatus('running')
  if (row.state === 'inventory_done') return runStatus('completed', null)
  if (row.state === 'inventory_failed')
    return runStatus(row.error === 'cancelled' ? 'cancelled' : 'failed')
  return null
}

const STAGE_UNITS: Record<string, string> = {
  containers: 'folders and boards',
  attachment_versions: 'attachments',
}

function runningWord(progress: InventoryProgress | null, stage: string): string {
  const counts = progress?.stage_counts?.[stage]
  if (!counts) return STAGE_STATE_WORDS.running
  if (counts.open) return `Read ${formatNumber(counts.done)} so far`
  if (counts.total <= 0) return STAGE_STATE_WORDS.running
  return `Reading ${formatNumber(counts.done)} of ${formatNumber(counts.total)} ${STAGE_UNITS[stage] ?? 'items'}`
}

function stageFacts(row: KnowledgeImportRow): Fact[] {
  const progress = progressOf(row)
  const stages = progress?.stages ?? []
  const done = new Set(progress?.done ?? [])
  const notCovered = progress?.not_covered ?? {}
  return stages.map((stage) => {
    let state: keyof typeof STAGE_STATE_WORDS = 'pending'
    if (stage in notCovered) state = 'not_covered'
    else if (done.has(stage)) state = 'done'
    else if (progress?.stage === stage && isRunning(row)) state = 'running'
    const value = state === 'running' ? runningWord(progress, stage) : STAGE_STATE_WORDS[state]
    return { label: STAGE_LABELS[stage] ?? stage, value }
  })
}

export function startLabel(row: KnowledgeImportRow): string {
  if (row.state === 'inventory_done') return 'Run the inventory again'
  if (row.state === 'inventory_failed' || progressOf(row)?.done?.length)
    return 'Resume the inventory'
  return 'Start the inventory'
}

export interface InventoryStepProps {
  api: Api
  open: KnowledgeImportRow | undefined
}

export function InventoryStep({ api, open }: InventoryStepProps) {
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: KNOWLEDGE_IMPORT_KEY })
  const start = useMutation({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: (id: string) => api.startInventory(id),
    onSuccess: () => void refresh(),
  })
  const cancel = useMutation({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: (id: string) => api.cancelInventory(id),
    onSuccess: () => void refresh(),
  })

  if (!open || open.state === 'connecting') {
    return <StateView state="empty" message="Connect Confluence on the previous step first." />
  }
  const running = isRunning(open)
  const progress = progressOf(open)
  const counts = progress?.counts ?? {}
  const messages = Array.from(
    new Set([start.error, cancel.error].filter(Boolean).map(importErrorMessage)),
  )
  const status = inventoryRunStatus(open)
  const cancelling = running && open.state === 'inventory_running' && cancel.isSuccess
  const error = open.error
    ? (INVENTORY_ERRORS[open.error] ?? 'The inventory stopped on an error.')
    : null

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <Note tone="neutral">
        The inventory only reads. It lists the spaces, pages and attachments the connected account
        can see, and counts them. Page restrictions are read later, in the permissions step. No page
        content is copied.
      </Note>
      {open.state === 'needs_reconnect' && (
        <Note tone="warn" heading="Atlassian refused the saved sign-in">
          Reconnect Confluence on the previous step. The inventory keeps what it found if you
          reconnect with the same account.
        </Note>
      )}
      {error && !running && <Note tone="warn">{error}</Note>}
      {status && <StatusMark tone={status.tone} label={status.label} size="md" />}
      {progress?.wait_until && running && (
        <Note tone="neutral">
          Atlassian asked the inventory to slow down. It continues at{' '}
          <Timestamp value={progress.wait_until} mode="absolute" />.
        </Note>
      )}
      {(running || open.state === 'inventory_done' || open.state === 'inventory_failed') && (
        <FactStrip
          label="Found so far"
          facts={[
            { label: 'Spaces', value: formatNumber(counts.space ?? 0) },
            { label: 'Pages', value: formatNumber(counts.page ?? 0) },
            { label: 'Attachments', value: formatNumber(counts.attachment ?? 0) },
            { label: 'Requests', value: formatNumber(progress?.requests ?? 0) },
          ]}
        />
      )}
      {(running || progress?.done?.length) && <FactList label="Parts" facts={stageFacts(open)} />}
      {progress?.capped && (
        <Note tone="warn">The inventory reached its item limit, so what it found is partial.</Note>
      )}
      {messages.map((message) => (
        <FailedState
          key={message}
          message={message}
          onRetry={() => (start.isError ? start.mutate(open.id) : cancel.mutate(open.id))}
        />
      ))}
      <div className="tw:flex tw:gap-2">
        {running ? (
          <Button
            type="button"
            variant="secondary"
            disabled={cancel.isPending || cancelling}
            onClick={() => cancel.mutate(open.id)}
          >
            {cancelling ? 'Cancelling…' : 'Cancel the inventory'}
          </Button>
        ) : (
          open.state !== 'needs_reconnect' && (
            <Button
              type="button"
              variant="primary"
              disabled={start.isPending}
              onClick={() => start.mutate(open.id)}
            >
              {startLabel(open)}
            </Button>
          )
        )}
      </div>
    </div>
  )
}
