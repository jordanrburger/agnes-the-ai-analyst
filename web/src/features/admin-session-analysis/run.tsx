import { useQuery } from '@tanstack/react-query'
import { ConfirmAction, Note, StateView } from '../../patterns'
import { formatUsd } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import type { SessionAnalysisApi, Status } from './api'
import { fmtN } from './format'

function batchSize(status: Status | undefined): number {
  return (status?.max_conversations_per_run ?? 0) * (status?.corpora.length ?? 0)
}

function scopeText(status: Status | undefined): string {
  const cap = status?.max_conversations_per_run
  if (!status || !cap)
    return 'It analyzes conversations that are new or changed since the last run.'
  const each = status.corpora.length > 1 ? ' in each of chat and analyst' : ''
  return `It analyzes conversations that are new or changed since the last run, up to ${fmtN(cap)}${each}.`
}

function RunCost({ client, status }: { client: SessionAnalysisApi; status: Status | undefined }) {
  const conversations = batchSize(status)
  const estimate = useQuery({
    queryKey: ['admin-session-analysis', 'run-estimate', conversations],
    queryFn: () => client.runEstimate(conversations),
    enabled: conversations > 0,
  })
  if (conversations === 0)
    return <Note tone="neutral">The cost cannot be estimated because this run has no limit.</Note>
  if (estimate.isPending) return <StateView state="loading" message="Estimating the cost…" />
  const perConversation = estimate.data?.per_conversation_usd
  if (!estimate.data?.model_priced || !perConversation)
    return (
      <Note tone="neutral">
        The cost could not be estimated. The run is still limited to{' '}
        {pluralize(conversations, 'conversation', 'conversations')}.
      </Note>
    )
  const most = perConversation * conversations
  return (
    <Note tone="neutral">
      {`Analyzing them costs up to about ${formatUsd(most, most < 0.01 ? 4 : 2)}, at about ${formatUsd(perConversation, 4)} for a typical conversation. With corporate memory on, drafting memory signals costs extra and isn't included.`}
    </Note>
  )
}

export function RunConfirm({
  client,
  status,
  open,
  onCancel,
  onConfirm,
}: {
  client: SessionAnalysisApi
  status: Status | undefined
  open: boolean
  onCancel: () => void
  onConfirm: () => void
}) {
  return (
    <ConfirmAction
      open={open}
      title="Run session analysis now?"
      body={`This starts a paid run with ${status?.model || 'the configured model'}. ${scopeText(status)}`}
      confirmLabel="Start the run"
      busy={false}
      tone="primary"
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      {open && <RunCost client={client} status={status} />}
    </ConfirmAction>
  )
}
