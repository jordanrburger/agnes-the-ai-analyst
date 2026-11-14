import { Alert, Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { FactList, SidePanel, Timestamp, type Fact } from '../../patterns'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import {
  ADMIN_DIRECTORY_KEY,
  applyPlan,
  directoryFailure,
  importHistory,
  revertImport,
  type ImportHistoryItem,
} from './api'

const STATUS: Record<ImportHistoryItem['status'], string> = {
  planned: 'Planned, not applied',
  applied: 'Applied',
  refused: 'Refused by a guard',
  expired: 'Expired',
  reverted: 'Reverted',
}

function describe(item: ImportHistoryItem): string {
  const { added, changed, removed } = item.summary
  const by = item.planned_by ? `, planned by ${item.planned_by}` : ''
  const undo = item.reverts ? ', undoes an earlier import' : ''
  return `${STATUS[item.status]} · ${item.mode} via ${item.channel}${by}${undo} · +${added} ~${changed} −${removed}`
}

function Item({
  item,
  source,
  onFailed,
}: {
  item: ImportHistoryItem
  source: string
  onFailed: (message: string) => void
}) {
  const queryClient = useQueryClient()
  const revert = useMutation({
    mutationFn: async () => {
      const undo = await revertImport(source, item.plan_id)
      return applyPlan(source, undo.plan_id, [])
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      toast.success(`Reverted the import of ${source}.`)
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
    onError: (failure) => onFailed(directoryFailure(failure)),
  })
  return (
    <>
      {item.revertable && (
        <Button
          type="button"
          variant="secondary"
          size="small"
          isLoading={revert.isPending}
          onClick={() => {
            onFailed('')
            revert.mutate()
          }}
        >
          Revert
        </Button>
      )}
    </>
  )
}

export function ImportHistoryPanel({ source, onClose }: { source: string; onClose: () => void }) {
  const [error, setError] = useState('')
  const history = useQuery({
    queryKey: [...ADMIN_DIRECTORY_KEY, 'history', source],
    queryFn: () => importHistory(source),
  })
  const items = history.data?.data ?? []
  const facts: Fact[] = items.map((item) => ({
    label: item.applied_at ?? item.created_at,
    key: item.plan_id,
    value: (
      <>
        {describe(item)} <Timestamp value={item.applied_at ?? item.created_at} />{' '}
        <Item item={item} source={source} onFailed={setError} />
      </>
    ),
  }))
  return (
    <SidePanel
      open
      onOpenChange={(open) => !open && onClose()}
      title={`History of ${source}`}
      subtitle="The last 20 applied imports. Revert brings the source back to what it held before."
    >
      {error && <Alert variant="error">{error}</Alert>}
      {history.isPending && <p>Loading…</p>}
      {history.isError && <Alert variant="error">The history did not load.</Alert>}
      {history.isSuccess && items.length === 0 && <p>No imports of {source} yet.</p>}
      {facts.length > 0 && (
        <FactList layout="properties" wrapLabels label={`Imports of ${source}`} facts={facts} />
      )}
    </SidePanel>
  )
}
