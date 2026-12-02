import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../../api/errorMessages'
import { ApiError } from '../../../api/errors'
import { OutcomeView } from '../../../patterns'
import { peopleApi } from '../../people/api'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'

export interface CorrectionConfirmPanelProps {
  item: NotificationItem
  correctionId: string
  onOpenPage: (item: NotificationItem, href: string) => void
}

export const CONFIRMED_LINE =
  'Confirmed. The admins who decide this report see that you stand behind it.'

function failureText(error: unknown): string {
  if (error instanceof ApiError && error.status === 409)
    return 'An admin already decided this report, so there is nothing left to confirm.'
  if (error instanceof ApiError && error.code === 'correction_confirm_own_report')
    return 'You reported this yourself, so someone else has to confirm it.'
  if (error instanceof ApiError && error.status === 403)
    return 'Only the manager of this person can confirm the report.'
  return humanError(error)
}

export function CorrectionConfirmPanel({
  item,
  correctionId,
  onOpenPage,
}: CorrectionConfirmPanelProps) {
  const queryClient = useQueryClient()
  const confirm = useMutation({
    mutationFn: () => peopleApi.confirmCorrection(correctionId),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['notifications'] }),
  })
  const done = confirm.isSuccess
  return (
    <OutcomeView
      mark={<InboxMark kind={item.kind} size={44} classic={{ size: 64, glyph: 28, radius: 16 }} />}
      title={item.title}
      description={item.body ?? undefined}
      actions={
        done ? null : (
          <>
            <Button variant="primary" disabled={confirm.isPending} onClick={() => confirm.mutate()}>
              Confirm
            </Button>
            {item.url && (
              <Button
                variant="secondary"
                disabled={confirm.isPending}
                onClick={() => onOpenPage(item, item.url ?? '')}
              >
                Open their card
              </Button>
            )}
          </>
        )
      }
      footnote={confirm.isError ? failureText(confirm.error) : done ? CONFIRMED_LINE : undefined}
    />
  )
}
