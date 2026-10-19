import { Button } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { ApiError } from '../../api/errors'
import type { MeProfileApi } from './api'

const REFUSALS: Record<string, string> = {
  no_linked_entra_identity:
    'Your account is not linked to a Microsoft sign-in. Sign out and sign in with your Microsoft account, then try again.',
  feature_disabled: 'SharePoint is switched off on this instance. Ask an admin.',
  document_read_model_off:
    'SharePoint documents are not filtered per person on this instance, so there is nothing to refresh.',
  no_sharepoint_connection_for_tenant:
    'No SharePoint connection reads your Microsoft organization. Ask an admin.',
}

function failureMessage(error: unknown): string {
  const detail =
    error instanceof ApiError ? (error.detail as Record<string, unknown> | undefined) : undefined
  if (
    error instanceof ApiError &&
    error.status === 429 &&
    typeof detail?.retry_after_seconds === 'number'
  )
    return `You refreshed your access a moment ago. Try again in ${detail.retry_after_seconds} s.`
  const code = typeof detail?.error === 'string' ? detail.error : null
  if (code && REFUSALS[code]) return REFUSALS[code]
  return 'Refreshing your access failed. Try again later, or ask an admin if it keeps failing.'
}

export function SharePointAccessBody({ api }: { api: MeProfileApi }) {
  const refresh = useMutation({
    mutationFn: () => api.refreshSharePointAccess(),
    onSuccess: () =>
      toast.success(
        'Refresh started. Reload a search in a moment to see the documents your groups give you.',
      ),
    onError: (error) => toast.error(failureMessage(error)),
  })
  return (
    <div>
      <p>
        The SharePoint documents you can read follow your Microsoft groups. Added to or removed from
        a group just now? Refresh your access instead of waiting for the next scheduled update. You
        can refresh once a minute.
      </p>
      <Button variant="secondary" disabled={refresh.isPending} onClick={() => refresh.mutate()}>
        Refresh my access
      </Button>
    </div>
  )
}
