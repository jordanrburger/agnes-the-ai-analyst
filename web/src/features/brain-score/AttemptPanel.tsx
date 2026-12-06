import { Button, ButtonInline, Collapsible } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import type { TranscriptEvent } from '../../patterns/TranscriptView'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { brandNames } from '../../brand'
import {
  AppLink,
  FactList,
  ResourceChip,
  SidePanel,
  SidePanelSection,
  StateView,
  TranscriptView,
  formatUsd,
  pluralize,
  type ResourceKind,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import type { JsonValue } from '../../api/chatFrames'
import {
  attemptDrift,
  attemptTools,
  attemptTranscript,
  brainScoreKeys,
  decideDrift,
  sendToReview,
  useAttempt,
  type AttemptDetail,
  type AttemptDrift,
  type AttemptTool,
  type Diagnosis,
  type DriftDecision,
  type SetDetail,
} from './api'
import { stepLabels } from '../chat/stepLabels'
import { stripTrailerFences } from '../chat/trailerFences'
import { proposalPath } from '../improvement/paths'
import { cellResult, type CellResult } from './marks'
import { ResultWord } from './RunGrid'
import { personaName, useRefreshSet } from './setView'

export interface AttemptPanelProps {
  api: ApiClient
  bootstrap: Bootstrap
  set: SetDetail
  attemptId: string
  onClose: () => void
  onEditQuestion: (questionId: string) => void
}

const PATH_WORD: Record<string, string> = {
  trusted: 'Trusted',
  sourced: 'Sourced',
  improvised: 'Improvised',
}

const DEFINITION_KIND: Record<AttemptDrift['kind'], string> = {
  certified_query: 'certified query',
  metric: 'metric',
}

const TOOL_KIND: Record<string, ResourceKind> = {
  certified_query_run: 'data',
  metric_get: 'metric',
  query: 'table',
  glossary_search: 'memory',
}

const ANSWERED: ReadonlySet<string> = new Set(['done', 'error'])

const muted = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

const NOT_MISSED: ReadonlySet<CellResult> = new Set(['right', 'refused'])

const resultOf = (attempt: AttemptDetail): CellResult =>
  cellResult({ grade: attempt.answer_grade, leak: attempt.leak, status: attempt.status })

const missDiagnosis = (attempt: AttemptDetail): Diagnosis | null =>
  NOT_MISSED.has(resultOf(attempt)) ? null : (attempt.diagnosis ?? null)

function toolName(tool: AttemptTool): string {
  const past = stepLabels(tool.tool, tool.params as Record<string, JsonValue>).past
  return tool.terms.length > 0 ? `${past} for “${tool.terms.join('”, “')}”` : past
}

function toolDetail(tool: AttemptTool): string | undefined {
  const sql = tool.params.sql
  if (typeof sql === 'string') return sql
  return Object.keys(tool.params).length > 0 ? JSON.stringify(tool.params) : undefined
}

function StatusLine({ attempt, persona }: { attempt: AttemptDetail; persona: string }) {
  const parts = [
    attempt.path_grade ? (PATH_WORD[attempt.path_grade] ?? null) : null,
    `as ${persona}`,
    attempt.steps === null ? null : pluralize(attempt.steps, 'step'),
    attempt.cost_usd === null ? null : formatUsd(attempt.cost_usd),
  ].filter(Boolean)
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-1.5">
      <ResultWord result={resultOf(attempt)} />
      <span className="tw:text-sm tw:text-muted-foreground">· {parts.join(' · ')}</span>
    </div>
  )
}

const FAILURE_WORDS: Record<string, string> = {
  turn_failed: 'The chat stopped before it answered.',
  sandbox_full: 'The server had no free sandbox for this answer.',
  concurrency_cap: 'Too many conversations were running at once.',
  chat_limit: 'The chat reached a usage limit.',
  attempt_failed: 'Grading this answer failed.',
}

function FailureSection({ attempt }: { attempt: AttemptDetail }) {
  if (attempt.status !== 'error') return null
  const code = (attempt.error ?? '').split(':')[0] ?? ''
  return (
    <SidePanelSection title="Why it failed">
      <Text>{FAILURE_WORDS[code] ?? 'The answer failed before it could be graded.'}</Text>
      {attempt.error_message && (
        <Collapsible>
          <Collapsible.Trigger className="tw:text-sm tw:text-muted-foreground">
            Details
          </Collapsible.Trigger>
          <Collapsible.Content>
            <code className="tw:block tw:text-xs tw:whitespace-pre-wrap tw:break-words">
              {attempt.error_message}
            </code>
          </Collapsible.Content>
        </Collapsible>
      )}
    </SidePanelSection>
  )
}

function Text({ children }: { children: ReactNode }) {
  return <p className="tw:m-0 tw:text-sm tw:whitespace-pre-wrap">{children}</p>
}

function AnswerText({ source }: { source: string }) {
  return (
    <div className="tw:text-sm">
      <ProseBlock source={source} />
    </div>
  )
}

function AnswerSection({ attempt, brand }: { attempt: AttemptDetail; brand: string }) {
  const answer = attempt.answer ? stripTrailerFences(attempt.answer) || null : null
  if (attempt.answer_grade === 'asked_back' && answer) {
    return (
      <SidePanelSection title={`${brand} asked`}>
        <AnswerText source={answer} />
        <p className={muted}>
          Asked back counts as not right. Making the question more specific usually fixes it.
        </p>
      </SidePanelSection>
    )
  }
  const expected = attempt.expected_text ?? null
  if (!expected && !answer) return null
  const leaked = attempt.leak ? (attempt.leaked ?? []).filter((figure) => figure.trim()) : []
  return (
    <SidePanelSection title="Answer">
      <FactList
        layout="stacked"
        label="Answer"
        facts={[
          ...(expected ? [{ label: 'Expected', value: <Text>{expected}</Text> }] : []),
          ...(answer ? [{ label: `${brand} said`, value: <AnswerText source={answer} /> }] : []),
          ...(leaked.length > 0
            ? [{ label: 'Leaked', value: <Text>{leaked.join(', ')}</Text> }]
            : []),
        ]}
      />
      {leaked.length > 0 && (
        <p className={muted}>
          Leaked figures come from this question&apos;s list of what must not appear.
        </p>
      )}
    </SidePanelSection>
  )
}

function DriftSections({
  drift,
  persona,
  open,
}: {
  drift: AttemptDrift
  persona: string
  open: boolean
}) {
  const period = drift.period?.trim()
  return (
    <>
      <SidePanelSection title="Why this looks like moved data, not a mistake">
        <ul className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:pl-5 tw:text-sm">
          <li>
            Same {DEFINITION_KIND[drift.kind]}, {drift.definition_name}, as the last right answer
          </li>
          <li>Its definition hasn&apos;t changed since then</li>
          <li>
            {period
              ? `Same period, ${period}, and the same people's access`
              : "The same people's access"}
          </li>
        </ul>
      </SidePanelSection>
      <SidePanelSection title="What the query returned">
        <Text>{drift.returned_text}</Text>
        {open && (
          <p className={muted}>
            Confirming updates the expected answer for {persona} only. This run keeps its original
            grade in the history.
          </p>
        )}
      </SidePanelSection>
    </>
  )
}

function ToolsSection({ tools, brand }: { tools: AttemptTool[]; brand: string }) {
  const seen = new Map<string, AttemptTool>()
  for (const tool of tools) {
    const name = toolName(tool)
    const earlier = seen.get(name)
    if (!earlier || (!earlier.ok && tool.ok)) seen.set(name, tool)
  }
  return (
    <SidePanelSection title={`How ${brand} got there`}>
      {seen.size === 0 ? (
        <p className={muted}>{brand} answered without using a tool.</p>
      ) : (
        <div className="tw:flex tw:flex-wrap tw:gap-1.5">
          {[...seen].map(([name, tool]) => (
            <ResourceChip
              key={name}
              kind={TOOL_KIND[tool.tool] ?? 'data'}
              name={name}
              title={toolDetail(tool)}
              size="sm"
              state={tool.ok ? undefined : 'broken'}
              stateLabel={tool.ok ? undefined : 'Failed'}
            />
          ))}
        </div>
      )}
    </SidePanelSection>
  )
}

function shownEvents(events: TranscriptEvent[]): TranscriptEvent[] {
  return events.flatMap((event) => {
    if (event.kind !== 'text' || event.role === 'user') return [event]
    const text = stripTrailerFences(event.text)
    return text ? [{ ...event, text }] : []
  })
}

function ConversationSection({ attempt }: { attempt: AttemptDetail }) {
  if (attempt.transcript === undefined) return null
  const events = attemptTranscript(attempt)
  if (events === null && !ANSWERED.has(attempt.status)) return null
  if (events === null)
    return (
      <SidePanelSection title="Conversation">
        <p className={muted}>This conversation is no longer kept.</p>
      </SidePanelSection>
    )
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>Conversation</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <TranscriptView events={shownEvents(events)} linkable={false} />
      </Collapsible.Content>
    </Collapsible>
  )
}

function Content({
  attempt,
  set,
  brand,
}: {
  attempt: AttemptDetail
  set: SetDetail
  brand: string
}) {
  const persona = set.personas.find((p) => p.id === attempt.persona_id)
  const name = persona ? personaName(persona) : 'Someone'
  const question = set.questions.find((q) => q.id === attempt.question_id)
  const drift = attemptDrift(attempt)
  const tools = attemptTools(attempt)
  const diagnosis = missDiagnosis(attempt)
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <StatusLine attempt={attempt} persona={name} />
      {question && (
        <SidePanelSection title="Question">
          <Text>{question.question}</Text>
        </SidePanelSection>
      )}
      {attempt.content_hidden ? (
        <p className={muted}>
          You can&apos;t see {name}&apos;s answers: you may not view {brand} as {name}. You see the
          grade and the path.
        </p>
      ) : (
        <>
          <AnswerSection attempt={attempt} brand={brand} />
          <FailureSection attempt={attempt} />
          {drift && (
            <DriftSections drift={drift} persona={name} open={attempt.drift_state === 'open'} />
          )}
          {tools && <ToolsSection tools={tools} brand={brand} />}
          {diagnosis && (
            <SidePanelSection title={attempt.leak ? 'Why it happened' : 'Why it missed'}>
              <Text>{diagnosis.explanation}</Text>
              {diagnosis.suggested_fix.trim() && (
                <p className={muted}>Suggested fix: {diagnosis.suggested_fix}</p>
              )}
            </SidePanelSection>
          )}
          <ConversationSection attempt={attempt} />
        </>
      )}
    </div>
  )
}

function useAttemptActions(api: ApiClient, set: SetDetail, attempt: AttemptDetail | undefined) {
  const queryClient = useQueryClient()
  const router = useRouter()
  const refreshSet = useRefreshSet(set.set.id)
  const persona = set.personas.find((p) => p.id === attempt?.persona_id)
  const name = persona ? personaName(persona) : 'this person'
  const refreshAttempt = () => {
    if (!attempt) return
    void queryClient.invalidateQueries({ queryKey: brainScoreKeys.attempt(attempt.id) })
  }
  const review = useMutation({
    mutationFn: () => sendToReview(api, attempt!.id),
    onSuccess: (sent) => {
      refreshAttempt()
      toast.success('Sent to review.', {
        action: {
          label: 'Open',
          onClick: () =>
            void router.navigate({
              href: sent.proposal_url,
            }),
        },
      })
    },
  })
  const drift = useMutation({
    mutationFn: (action: DriftDecision) =>
      decideDrift(api, attempt!.id, action, attempt!.expectation_version!),
    meta: {
      success: (data: unknown) =>
        (data as { drift_state?: string } | undefined)?.drift_state === 'confirmed'
          ? `Expected answer updated for ${name}.`
          : 'Counted as wrong.',
    },
    onSuccess: () => {
      refreshAttempt()
      refreshSet()
      if (attempt)
        void queryClient.invalidateQueries({ queryKey: brainScoreKeys.run(attempt.run_id) })
    },
  })
  return { review, drift }
}

function Footer({
  attempt,
  actions,
  onEditQuestion,
}: {
  attempt: AttemptDetail
  actions: ReturnType<typeof useAttemptActions>
  onEditQuestion: (questionId: string) => void
}) {
  const drift = attemptDrift(attempt)
  const proposal = attempt.review_proposal_id
  const diagnosis = missDiagnosis(attempt)
  const fixesSet = diagnosis?.target === 'set'
  const sent = actions.review.data
  const busy = actions.drift.isPending
  const items: ReactNode[] = []
  if (proposal) {
    items.push(
      <span key="sent" className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
        <span className="tw:text-muted-foreground">Sent to review</span>
        <AppLink href={sent?.proposal_id === proposal ? sent.proposal_url : proposalPath(proposal)}>
          Open
        </AppLink>
      </span>,
    )
  } else if (fixesSet) {
    items.push(
      <Button
        key="expected"
        variant="secondary"
        onClick={() => onEditQuestion(attempt.question_id)}
      >
        Edit expected answer
      </Button>,
    )
  } else if (diagnosis?.suggested_fix.trim()) {
    items.push(
      <Button
        key="review"
        variant="secondary"
        disabled={actions.review.isPending}
        onClick={() => actions.review.mutate()}
      >
        Send to review
      </Button>,
    )
  }
  if (drift && attempt.drift_state === 'open') {
    const noVersion =
      attempt.expectation_version === null
        ? 'This answer has no expected answer to update'
        : undefined
    items.push(
      <Button
        key="reject"
        variant="invisible"
        disabled={busy}
        disabledReason={noVersion}
        onClick={() => actions.drift.mutate('reject')}
      >
        Count as wrong
      </Button>,
      <Button
        key="confirm"
        variant="primary"
        disabled={busy}
        disabledReason={noVersion}
        onClick={() => actions.drift.mutate('confirm')}
      >
        Confirm {drift.new_value_text}
      </Button>,
    )
  }
  if (attempt.answer_grade === 'asked_back' && !fixesSet) {
    items.push(
      <Button key="edit" variant="secondary" onClick={() => onEditQuestion(attempt.question_id)}>
        Edit question
      </Button>,
    )
  }
  if (items.length === 0) return null
  return <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-end tw:gap-2">{items}</div>
}

export function AttemptPanel({
  api,
  bootstrap,
  set,
  attemptId,
  onClose,
  onEditQuestion,
}: AttemptPanelProps) {
  const attempt = useAttempt(api, attemptId)
  const data = attempt.isFetchedAfterMount && !attempt.isError ? attempt.data : undefined
  const actions = useAttemptActions(api, set, data)
  const brand = brandNames(bootstrap.instance).full
  const question = data ? set.questions.find((q) => q.id === data.question_id) : undefined
  return (
    <SidePanel
      open
      onOpenChange={(next) => !next && onClose()}
      title={question?.question ?? 'Answer'}
      footer={
        data ? (
          <Footer attempt={data} actions={actions} onEditQuestion={onEditQuestion} />
        ) : undefined
      }
    >
      {attempt.isError ? (
        <StateView
          state="failed"
          message="This answer didn't load."
          action={
            <Button variant="secondary" onClick={() => void attempt.refetch()}>
              Try again
            </Button>
          }
        />
      ) : !data ? (
        <StateView state="loading" message="Loading answer…" />
      ) : (
        <Content attempt={data} set={set} brand={brand} />
      )}
    </SidePanel>
  )
}
