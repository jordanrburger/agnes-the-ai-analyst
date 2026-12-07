import { ButtonInline } from '@keboola/design'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { isForbiddenError, isNotFoundError } from '../../api/errorMessages'
import { ReadMore, StateView, stepKind, StepKindIcon } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { ProseInline } from '../../patterns/ProseView'
import { agentsListApi } from '../agents-list/api'
import { useRunTranscript } from '../agents-list/Transcript'
import { activityOf } from './activityModel'
import { QUEUED_LINE } from './runs'
import type { AgentRunRef } from './types'

const FORBIDDEN =
  'Only the person the agent worked for, or an admin who may read transcripts, can see what the agent did.'
const NOT_FOUND = "You can't open this agent."

export function StepActivity({
  api,
  agent,
  working,
  queued,
  onOpenTranscript,
}: {
  api: ApiClient
  agent: AgentRunRef
  working: boolean
  queued: boolean
  onOpenTranscript: (agent: AgentRunRef) => void
}) {
  const client = useMemo(() => agentsListApi(api), [api])
  const pages = useRunTranscript(client, agent.agent_id, agent.agent_run_id)
  const model = useMemo(
    () => activityOf((pages.data?.pages ?? []).flatMap((page) => page.messages)),
    [pages.data],
  )
  if (pages.isPending) return <StateView state="loading" message="Loading what the agent did…" />
  if (pages.isError) {
    if (isForbiddenError(pages.error)) return <StateView state="blocked" message={FORBIDDEN} />
    if (isNotFoundError(pages.error)) return <StateView state="blocked" message={NOT_FOUND} />
    return (
      <StateView
        state="failed"
        message="Couldn't load what the agent did."
        action={<ButtonInline onClick={() => void pages.refetch()}>Try again</ButtonInline>}
      />
    )
  }
  const empty = model.task === null && model.tools.length === 0 && model.reply === null
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {empty && !working && !queued ? (
        <StateView state="empty" message="This agent run didn't keep a conversation." />
      ) : (
        <ol className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
          {model.task !== null && (
            <li className="tw:flex tw:flex-col tw:gap-1">
              <span className="tw:text-xs tw:text-muted-foreground">The task the agent got</span>
              <ReadMore lines={3}>
                <span className="tw:text-sm tw:wrap-anywhere">{model.task}</span>
              </ReadMore>
            </li>
          )}
          {model.tools.map((tool) => (
            <li key={tool.key} className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
              <span className="tw:inline-flex tw:size-4 tw:shrink-0 tw:*:size-4">
                <StepKindIcon kind={stepKind(tool.tool, tool.command)} problem={tool.failed} />
              </span>
              <span className="tw:min-w-0 tw:truncate" title={tool.name}>
                {tool.failed ? `${tool.name} failed` : `Ran ${tool.name}`}
              </span>
            </li>
          ))}
          {queued ? (
            <li className="tw:text-sm tw:text-muted-foreground">{QUEUED_LINE}</li>
          ) : working ? (
            <li className="tw:text-sm tw:text-muted-foreground">Working…</li>
          ) : (
            model.reply !== null && (
              <li className="tw:flex tw:flex-col tw:gap-1">
                <span className="tw:text-xs tw:text-muted-foreground">The agent's reply</span>
                <ReadMore lines={6}>
                  <ProseInline source={model.reply} />
                </ReadMore>
              </li>
            )
          )}
        </ol>
      )}
      <span className="tw:text-xs tw:text-muted-foreground">
        {pluralize(model.tools.length, 'tool call')}
        {pages.hasNextPage ? ' so far' : ''}
      </span>
      <div>
        <ButtonInline onClick={() => onOpenTranscript(agent)}>Open full transcript</ButtonInline>
      </div>
    </div>
  )
}
