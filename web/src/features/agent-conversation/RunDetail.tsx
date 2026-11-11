import { Button, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ChevronLeftIcon, Maximize2Icon, Minimize2Icon } from '@keboola/design/icons'
import { AppLink, dateTime, FactList, Note, relativeAgo, STATUS_WORDS } from '../../patterns'
import { useAsideWidth } from '../../patterns/AsideWidth'
import { ProseBlock } from '../../patterns/ProseView'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentRun, AgentsListApi } from '../agents-list/api'
import { fixesConnection, plainError } from '../agents-list/errors'
import { duration, isFailed, runStuck } from '../agents-list/RunDrawer'
import { Transcript } from '../agents-list/Transcript'
import { reviewFacts } from '../agents-list/review'
import { elapsed } from '../agents-list/when'
import { conversationApi } from './api'
import { sectionFix } from './SchedulesList'
import { runMoment, runTone, type IndexRun } from './runIndex'

function startedBy(run: AgentRun, schedule: ScheduleRow | undefined, owner: string): string {
  if (run.trigger_kind === 'schedule' || schedule) return 'Scheduled'
  if (run.started_by === 'you') return 'Started by you'
  if (run.started_by === 'owner') return `Started by ${owner}`
  return run.trigger_kind === 'chat' ? 'Started in a chat' : 'Started by someone else'
}

export function runTitle(run: IndexRun, schedule: ScheduleRow | undefined, owner: string): string {
  return [
    startedBy(run, schedule, owner),
    schedule?.name,
    runMoment(run) ? dateTime(runMoment(run)!) : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

export function RunDetail({
  run,
  schedule,
  owner,
  slug,
  client,
  onBack,
  onRunAgain,
  onStop = null,
  facts = false,
}: {
  run: AgentRun
  schedule: ScheduleRow | undefined
  owner: string
  slug: string
  client: AgentsListApi
  onBack: () => void
  onRunAgain: ((s: ScheduleRow) => void) | null
  onStop?: ((runId: string) => void) | null
  facts?: boolean
}) {
  const [transcriptOpen, setTranscriptOpen] = useState(false)
  const width = useAsideWidth()
  const collapse = width?.collapse
  useEffect(() => () => collapse?.(), [collapse])
  const failed = isFailed(run.status)
  const error = failed ? plainError(run.error_message, run.error_code) : null
  const took = duration(run.duration_ms)
  const review = run.review ? reviewFacts(run.review, duration(run.review.duration_ms)) : []
  const issue = fixesConnection(error) ? schedule?.connection_issues[0] : undefined
  const known = issue ? null : sectionFix(run.fix)
  const retryHelps = !issue && !known && error?.cause !== 'ai_setup'
  const reported = run as IndexRun
  const card = useQuery({
    queryKey: ['conversation-run-card', slug, run.id, run.status],
    queryFn: () => conversationApi.run(slug, run.id),
    enabled: !facts && run.trigger_kind === 'schedule' && !run.content_withheld,
    retry: false,
  })
  const transcriptToggle = (
    <ButtonInline
      variant="link-reverse"
      aria-expanded={transcriptOpen}
      onClick={() => setTranscriptOpen((o) => !o)}
    >
      {transcriptOpen ? 'Hide transcript' : 'Show transcript'}
    </ButtonInline>
  )
  const chat =
    run.session_id && !run.content_withheld
      ? `/chat?session=${encodeURIComponent(run.session_id)}`
      : null
  const continueInChat = chat ? (
    <ButtonInline variant="link" asChild>
      <AppLink href={chat}>Continue in chat</AppLink>
    </ButtonInline>
  ) : null
  const headline = card.data?.headline ?? reported.headline
  const findings = card.data?.body ?? card.data?.summary ?? null
  const files = card.data?.files ?? []
  return (
    <div className="agent-panel-run" data-variant={facts ? 'facts' : undefined}>
      {facts ? null : (
        <div className="agent-panel-run__bar">
          <Button
            variant="invisible"
            size="small"
            onClick={onBack}
            className="agent-panel-run__back"
          >
            <ChevronLeftIcon aria-hidden size={16} />
            Runs
          </Button>
          {width ? (
            <Button
              variant="invisible"
              size="small"
              onClick={width.toggle}
              aria-label={width.wide ? 'Collapse panel' : 'Expand panel'}
              aria-pressed={width.wide}
            >
              {width.wide ? (
                <Minimize2Icon aria-hidden size={16} />
              ) : (
                <Maximize2Icon aria-hidden size={16} />
              )}
            </Button>
          ) : null}
        </div>
      )}
      {facts ? null : <h3 className="agent-panel-run__title">{runTitle(run, schedule, owner)}</h3>}
      {headline && !facts ? <p className="agent-panel-run__headline">{headline}</p> : null}
      {!facts && findings && findings.trim() !== (headline ?? '').trim() ? (
        <div className="agent-panel-run__findings">
          <ProseBlock source={findings} />
        </div>
      ) : null}
      {files.length > 0 ? (
        <ul className="agent-panel-run__files" aria-label="Files from this run">
          {files.map((f) => (
            <li key={f.url}>
              <AppLink href={f.url} download={f.name}>
                {f.name}
              </AppLink>
            </li>
          ))}
        </ul>
      ) : null}
      {facts ? (
        <>
          <p className="agent-panel-run__facts-line">
            {[
              runTone(reported).label,
              took ?? (run.status === 'running' && run.started_at ? elapsed(run.started_at) : null),
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
          {review.length > 0 ? (
            <FactList layout="columns" label="Review of its answer" facts={review} />
          ) : null}
        </>
      ) : (
        <FactList
          layout="columns"
          facts={[
            { label: 'Status', value: runTone(reported).label },
            ...(took || (run.status === 'running' && run.started_at)
              ? [{ label: 'Duration', value: took ?? elapsed(run.started_at!) }]
              : []),
            ...review,
          ]}
        />
      )}
      {failed && facts ? (
        <div className="agent-panel-run__fixes">
          {issue ? (
            <ButtonInline variant="link" asChild>
              <AppLink href={issue.href}>
                {`${issue.kind === 'expired' ? 'Reconnect' : 'Connect'} ${issue.name}`}
              </AppLink>
            </ButtonInline>
          ) : null}
          {known ? (
            <ButtonInline variant="link" asChild>
              <AppLink href={known.href}>{known.label}</AppLink>
            </ButtonInline>
          ) : null}
          {schedule && onRunAgain && retryHelps ? (
            <ButtonInline variant="link" onClick={() => onRunAgain(schedule)}>
              Run again
            </ButtonInline>
          ) : null}
          {continueInChat}
          {transcriptToggle}
        </div>
      ) : failed ? (
        <Note
          tone="danger"
          heading="It stopped before finishing"
          actions={[
            ...(issue
              ? [
                  {
                    label: `${issue.kind === 'expired' ? 'Reconnect' : 'Connect'} ${issue.name}`,
                    href: issue.href,
                  },
                ]
              : []),
            ...(known ? [{ label: known.label, href: known.href }] : []),
            ...(schedule && onRunAgain && retryHelps
              ? [{ label: 'Run again', onClick: () => onRunAgain(schedule) }]
              : []),
          ]}
        >
          {error?.text ?? 'The conversation below shows where it stopped.'}
          {error && error.raw !== error.text ? (
            <span className="agent-panel-run__raw">{error.raw}</span>
          ) : null}
        </Note>
      ) : run.status === 'running' && run.can_cancel && onStop ? (
        <Note
          tone={runStuck(run) ? 'warn' : 'neutral'}
          heading={runStuck(run) ? STATUS_WORDS.stuck : 'Still running'}
          actions={[{ label: 'Stop', onClick: () => onStop(run.id) }]}
        >
          {run.started_at ? `Started ${relativeAgo(run.started_at)}.` : 'It started a moment ago.'}
        </Note>
      ) : run.status === 'needs_input' && run.attention_reason ? (
        <Note tone="warn" heading="It asked you">
          {run.attention_reason}
        </Note>
      ) : null}
      {facts ? (
        failed ? null : (
          <div className="agent-panel-run__fixes">
            {continueInChat}
            {transcriptToggle}
          </div>
        )
      ) : (
        <>
          {continueInChat ? <div className="agent-panel-run__fixes">{continueInChat}</div> : null}
          <h4 className="agent-panel-run__heading">Transcript</h4>
        </>
      )}
      {facts && !transcriptOpen ? null : run.content_withheld ? (
        <p className="run-transcript__notice">Its conversation is private to whoever ran it.</p>
      ) : (
        <Transcript
          key={run.id}
          client={client}
          slug={slug}
          runId={run.id}
          kept={Boolean(run.session_id)}
        />
      )}
    </div>
  )
}
