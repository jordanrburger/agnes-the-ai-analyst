import { ButtonInline } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, PanelSteps, StateView, type PanelStep } from '../../patterns'
import { FailedState } from './FailedState'
import { ConnectStep, signInState } from './ConnectStep'
import { ImportStep, useImportRuns } from './ImportStep'
import { InventoryReportView } from './InventoryReportView'
import { InventoryStep } from './InventoryStep'
import {
  KNOWLEDGE_IMPORT_KEY,
  KNOWLEDGE_IMPORT_REPORT_KEY,
  importErrorMessage,
  isRunActive,
  isRunning,
  knowledgeImportApi,
  type KnowledgeImportRow,
} from './knowledgeImportApi'

const POLL_MS = 3000

export interface ImportKnowledgePanelProps {
  client: ApiClient
  open: boolean
  onOpenChange: (open: boolean) => void
  outcome?: string | null
}

const hasInventory = (row: KnowledgeImportRow | undefined): boolean =>
  row !== undefined &&
  (row.state === 'inventory_done' || (row.state === 'inventory_failed' && row.report != null))

function ReportStep({
  api,
  row,
}: {
  api: ReturnType<typeof knowledgeImportApi>
  row: KnowledgeImportRow | undefined
}) {
  const id = row?.id
  const report = useQuery({
    queryKey: [...KNOWLEDGE_IMPORT_REPORT_KEY, id, row?.updated_at],
    queryFn: () => api.report(id as string),
    enabled: id !== undefined,
  })
  if (!row) return <StateView state="empty" message="There is no import yet." />
  if (report.isPending) return <StateView state="loading" />
  if (report.isError)
    return (
      <FailedState
        message={importErrorMessage(report.error)}
        onRetry={() => void report.refetch()}
      />
    )
  const body = report.data.report
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {body ? (
        <InventoryReportView report={body} />
      ) : (
        <StateView state="empty" message="The inventory has not produced a report yet." />
      )}
    </div>
  )
}

export function ImportKnowledgePanel({
  client,
  open,
  onOpenChange,
  outcome,
}: ImportKnowledgePanelProps) {
  const api = useMemo(() => knowledgeImportApi(client), [client])
  const queryClient = useQueryClient()
  const [confirmEnd, setConfirmEnd] = useState(false)
  const list = useQuery({
    queryKey: KNOWLEDGE_IMPORT_KEY,
    queryFn: () => api.list(),
    enabled: open,
    refetchInterval: (query) =>
      isRunning(query.state.data?.imports.find((row) => row.state !== 'closed')) ? POLL_MS : false,
  })
  const end = useMutation({
    meta: { errorShownInline: true, success: 'Import ended. Confluence is disconnected.' },
    mutationFn: (id: string) => api.close(id),
    onSuccess: () => {
      setConfirmEnd(false)
      void queryClient.invalidateQueries({ queryKey: KNOWLEDGE_IMPORT_KEY })
    },
  })

  const openRow = list.data?.imports.find((row) => row.state !== 'closed')
  const connected = signInState(openRow) === 'connected'
  const running = isRunning(openRow)
  const runs = useImportRuns(api, openRow, open)
  const importing = runs.data?.runs.some(isRunActive) ?? false

  const endImport = openRow ? (
    <div>
      <ButtonInline type="button" onClick={() => setConfirmEnd(true)}>
        End import
      </ButtonInline>
      {end.isError && (
        <FailedState message={importErrorMessage(end.error)} onRetry={() => setConfirmEnd(true)} />
      )}
    </div>
  ) : null

  let connectBody: ReactNode
  if (list.isPending) connectBody = <StateView state="loading" />
  else if (list.isError)
    connectBody = (
      <FailedState message={importErrorMessage(list.error)} onRetry={() => void list.refetch()} />
    )
  else
    connectBody = (
      <ConnectStep
        api={api}
        setup={list.data.setup}
        open={openRow}
        outcome={outcome}
        endImport={endImport}
      />
    )

  const steps: PanelStep[] = [
    {
      label: 'Connect',
      body: connectBody,
      validate: () => (connected ? null : 'Connect Confluence to continue.'),
    },
    {
      label: 'Inventory',
      body: <InventoryStep api={api} open={openRow} />,
      holding: running,
      validate: () => {
        if (running) return 'The inventory is still running. Wait for it or cancel it.'
        return hasInventory(openRow) ? null : 'Run the inventory to see its report.'
      },
    },
    { label: 'Report', body: <ReportStep api={api} row={openRow} /> },
    {
      label: 'Import',
      body: <ImportStep api={api} open={openRow} runs={runs} />,
      holding: importing,
      validate: () =>
        importing ? 'The Space import is still running. Wait for it or stop it.' : null,
    },
  ]

  return (
    <>
      <PanelSteps
        open={open}
        onOpenChange={onOpenChange}
        title="Import knowledge"
        subtitle="Connect Confluence, see what it holds, then import one Space."
        label="Import steps"
        steps={steps}
        finishLabel="Done"
        onFinish={() => onOpenChange(false)}
      />
      <ConfirmAction
        open={confirmEnd}
        title="End this import?"
        body="Ending the import disconnects Confluence and wipes the stored credentials for good. The report is kept for a while. A new import can be started afterwards."
        confirmLabel="End import"
        busyLabel="Ending…"
        busy={end.isPending}
        onCancel={() => setConfirmEnd(false)}
        onConfirm={() => openRow && end.mutate(openRow.id)}
      />
    </>
  )
}
