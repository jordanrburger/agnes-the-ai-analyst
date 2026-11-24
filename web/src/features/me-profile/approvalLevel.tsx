import { useQueryClient } from '@tanstack/react-query'
import type { FormSections } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { profileKeys, type ApprovalLevel, type MeProfileApi, type Profile } from './api'
import {
  APPROVAL_LEVEL_HELP,
  approvalLevelOf,
  approvalLevelOptionsWithin,
  approvalLimitNote,
  heldToLimit,
} from './approvalLevelOptions'

export function ApprovalLevelBody({
  profile,
  api,
  form,
}: {
  profile: Profile
  api: MeProfileApi
  form: FormSections
}) {
  const queryClient = useQueryClient()
  const limit = profile.approval_level_limit
  const current: ApprovalLevel = heldToLimit(profile.approval_level ?? 'ask', limit)
  return form.body(
    {
      id: 'approval-level',
      title: 'Agent approvals',
      fields: [
        {
          kind: 'select',
          name: 'level',
          label: 'Agents may act without asking',
          options: approvalLevelOptionsWithin(limit),
          help: [APPROVAL_LEVEL_HELP, approvalLimitNote(limit)].filter(Boolean).join(' '),
        },
      ],
      values: { level: current },
      submitLabel: 'Save',
      onSubmit: async (values) => {
        await api.setApprovalLevel(approvalLevelOf(values.level))
        await queryClient.invalidateQueries({ queryKey: profileKeys.profile })
        toast.success('Agent approvals saved')
      },
    },
    current,
  )
}
