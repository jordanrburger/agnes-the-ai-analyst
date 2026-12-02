import { FormGroup, Label, Select } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { guardOn } from '../../bootstrap'
import { Note, StateView } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import { toast } from '../../patterns/toast'
import {
  APPROVAL_LEVEL_OPTIONS,
  APPROVAL_LEVEL_QUERY_KEY,
  approvalLevelOf,
  approvalLevelOptionsWithin,
  withLimitNote,
  heldToLimit,
} from '../me-profile/approvalLevelOptions'
import type { autonomyApi } from '../agent-settings/autonomyApi'

const DEFAULT = 'default'

export function MyApprovalLevel({
  agentId,
  client,
  owner,
}: {
  agentId: string
  client: ReturnType<typeof autonomyApi>
  owner: boolean
}) {
  const queryClient = useQueryClient()
  const key = ['my-approval-level', agentId]
  const [levelsOn] = useState(() => guardOn('approval_levels'))
  const query = useQuery({
    queryKey: key,
    queryFn: () => client.myApprovalLevel(agentId),
    enabled: !!agentId && levelsOn,
    retry: false,
  })
  const save = useMutation({
    mutationFn: (value: string) =>
      client.setMyApprovalLevel(agentId, value === DEFAULT ? null : approvalLevelOf(value)),
    onSuccess: (fresh) => {
      queryClient.setQueryData(key, fresh)
      void queryClient.invalidateQueries({ queryKey: APPROVAL_LEVEL_QUERY_KEY })
      toast.success('Your approvals for this agent saved')
    },
    onError: () => toast.error('Could not save your approvals for this agent — try again.'),
  })
  if (!levelsOn || (query.error instanceof ApiError && query.error.status === 404)) return null
  if (query.isError)
    return (
      <Note tone="danger" actions={[{ label: 'Try again', onClick: () => void query.refetch() }]}>
        Could not load your approvals for this agent.
      </Note>
    )
  if (!query.data) return <StateView state="loading" message="Loading your approvals…" />
  const { level, limit } = query.data
  const effective = APPROVAL_LEVEL_OPTIONS.find((o) => o.value === query.data.effective)?.label
  return (
    <BuilderItem title="Your approvals for this agent">
      <FormGroup>
        <Label htmlFor="my-approval-level">May act without asking you</Label>
        <Select
          id="my-approval-level"
          items={[
            { value: DEFAULT, label: 'Use my default from Settings' },
            ...approvalLevelOptionsWithin(limit),
          ]}
          value={level ? heldToLimit(level, limit) : DEFAULT}
          disabled={save.isPending}
          onValueChange={(next) => save.mutate(next ?? DEFAULT)}
        />
      </FormGroup>
      <Note tone="neutral">
        {withLimitNote(
          `Now: ${effective ?? 'Always ask'}. Saved as soon as you choose, separate from Save at the top. This applies to you only, also when the agent is shared with you.${owner ? ' Tools pre-approved below also skip the card in your own chats with this agent.' : ''}`,
          limit,
        )}
      </Note>
    </BuilderItem>
  )
}
