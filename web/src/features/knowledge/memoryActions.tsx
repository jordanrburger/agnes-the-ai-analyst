import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import { improvementApi } from '../improvement/api'
import { NoteField } from '../improvement/NoteField'
import { IMPROVEMENT_PATH } from '../improvement/paths'
import { receivedMemoryApi } from '../received-memory/api'
import { MEMORY_QUERY_KEY } from './memory'
import type { KnowledgeMemoryRow } from './memoryGroups'
import { humanError } from '../../api/errorMessages'
import { useBrand } from '../../brand'

export const DISMISS_FOR_ME = 'Dismiss for me'
export const RESTORE = 'Restore'
export const RETIRE = 'Retire'

export interface MemoryActions {
  toggle: (row: KnowledgeMemoryRow) => void
  retire: (row: KnowledgeMemoryRow) => void
  busy: boolean
  dialog: ReactNode
}

export const toggleLabel = (row: KnowledgeMemoryRow) =>
  row.item.dismissed ? RESTORE : DISMISS_FOR_ME

export const canToggle = (row: KnowledgeMemoryRow) =>
  row.item.reaches_me && row.item.state === 'active'

export function useMemoryActions(api: ApiClient): MemoryActions {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const [retiring, setRetiring] = useState<KnowledgeMemoryRow | null>(null)
  const [note, setNote] = useState('')

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: MEMORY_QUERY_KEY }),
      queryClient.invalidateQueries({ queryKey: ['memory'] }),
    ])

  const toggle = useMutation({
    mutationFn: (row: KnowledgeMemoryRow) => {
      const client = receivedMemoryApi(api)
      return row.item.dismissed ? client.restore(row.key) : client.dismiss(row.key)
    },
    onSuccess: (_result, row) =>
      toast.success(
        row.item.dismissed
          ? `Restored. ${brand.full} uses it for you again.`
          : 'Dismissed for you.',
      ),
    onError: (error: Error) => toast.error(humanError(error)),
    onSettled: refresh,
  })

  const retire = useMutation({
    mutationFn: (row: KnowledgeMemoryRow) =>
      improvementApi(api).retire(row.key, note.trim() === '' ? null : note.trim()),
    onSuccess: () => {
      toast.success('Retired. Agents no longer use it.')
      setRetiring(null)
      setNote('')
    },
    onError: (error: Error) => toast.error(humanError(error)),
    onSettled: refresh,
  })

  const cancel = () => {
    setRetiring(null)
    setNote('')
  }

  const dialog = (
    <ConfirmAction
      open={retiring !== null}
      title={`Retire “${retiring?.title ?? ''}”?`}
      body="It stops reaching everyone it reaches. Its history, evidence and checks stay."
      confirmLabel={RETIRE}
      busyLabel="Retiring…"
      busy={retire.isPending}
      tone="danger"
      onCancel={cancel}
      onConfirm={() => retiring && retire.mutate(retiring)}
    >
      <NoteField
        id="knowledge-memory-retire-note"
        label="Note (optional)"
        value={note}
        onChange={setNote}
        disabled={retire.isPending}
      />
    </ConfirmAction>
  )

  return {
    toggle: (row) => toggle.mutate(row),
    retire: setRetiring,
    busy: toggle.isPending || retire.isPending,
    dialog,
  }
}

export function memoryMenu(
  row: KnowledgeMemoryRow,
  actions: Pick<MemoryActions, 'toggle' | 'retire' | 'busy'>,
): OverflowMenuItem[] {
  return [
    ...(canToggle(row)
      ? [{ label: toggleLabel(row), disabled: actions.busy, onSelect: () => actions.toggle(row) }]
      : []),
    ...(row.item.can_retire
      ? [{ label: `${RETIRE}…`, danger: true, onSelect: () => actions.retire(row) }]
      : []),
  ]
}

export function toggleButton(row: KnowledgeMemoryRow, actions: MemoryActions): ReactNode {
  if (!canToggle(row)) return null
  return (
    <Button
      type="button"
      variant="secondary"
      size="small"
      disabled={actions.busy}
      onClick={() => actions.toggle(row)}
    >
      {toggleLabel(row)}
    </Button>
  )
}

export function OpenImprovementLink() {
  return (
    <Button asChild variant="secondary">
      <AppLink href={IMPROVEMENT_PATH}>Open Improvement</AppLink>
    </Button>
  )
}
