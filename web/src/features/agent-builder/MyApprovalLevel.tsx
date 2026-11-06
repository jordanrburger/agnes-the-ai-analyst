import { FormGroup, Label, Select } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { Note } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import { toast } from '../../patterns/toast'
import {
  APPROVAL_LEVEL_HELP,
  APPROVAL_LEVEL_OPTIONS,
  approvalLevelOf,
} from '../me-profile/approvalLevelOptions'
import type { Autonomy } from './useAutonomy'

const DEFAULT = 'default'

export function MyApprovalLevel({ autonomy }: { autonomy: Autonomy }) {
  const agentId = autonomy.target?.id ?? ''
  const queryClient = useQueryClient()
  const key = ['my-approval-level', agentId]
  const query = useQuery({
    queryKey: key,
    queryFn: () => autonomy.client.myApprovalLevel(agentId),
    enabled: !!agentId,
    retry: false,
  })
  const save = useMutation({
    mutationFn: (value: string) =>
      autonomy.client.setMyApprovalLevel(
        agentId,
        value === DEFAULT ? null : approvalLevelOf(value),
      ),
    onSuccess: (fresh) => {
      queryClient.setQueryData(key, fresh)
      toast.success('Your approvals for this agent saved')
    },
    onError: () => toast.error('Could not save your approvals for this agent — try again.'),
  })
  if (query.error instanceof ApiError && query.error.status === 404) return null
  if (!query.data) return null
  const effective = APPROVAL_LEVEL_OPTIONS.find((o) => o.value === query.data.effective)?.label
  return (
    <BuilderItem title="Your approvals for this agent">
      <FormGroup>
        <Label htmlFor="my-approval-level">May act without asking you</Label>
        <Select
          id="my-approval-level"
          items={[
            { value: DEFAULT, label: 'Use my default from my profile' },
            ...APPROVAL_LEVEL_OPTIONS,
          ]}
          value={query.data.level ?? DEFAULT}
          disabled={save.isPending}
          onValueChange={(next) => save.mutate(next ?? DEFAULT)}
        />
      </FormGroup>
      <Note tone="neutral">
        {`Now: ${effective ?? 'always ask'}. ${APPROVAL_LEVEL_HELP} This applies to you only, also when the agent is shared with you. The tools pre-approved below also skip the card in your own chats with an agent you own.`}
      </Note>
    </BuilderItem>
  )
}
