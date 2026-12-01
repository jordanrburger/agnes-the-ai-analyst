import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { toast } from '../../../patterns/toast'
import { BulkBar, ConfirmAction, IndexPage, ViewTabs } from '../../../patterns'
import { ApiError } from '../../../api/errors'
import { decisionsApi } from '../../../features/decisions/api'
import { improvementApi } from '../../../features/improvement/api'
import { NoteField } from '../../../features/improvement/NoteField'
import { questionAside } from '../../../features/improvement/QuestionPanel'
import { DecideDialog } from '../../../features/improvement/DecideDialog'
import { ImprovementsDialog } from '../../../features/improvement/ImprovementsDialog'
import {
  REVIEW_GUIDE_MENU,
  QUESTIONS_PATH,
  curatorRoutingOn,
  metricNotesOn,
  questionDecideOn,
  topicFindingsOn,
} from '../../../features/improvement/paths'
import {
  AnswerDialog,
  questionSearchText,
  questionColumns,
  QUESTION_VIEWS,
  ROUTED_QUESTION_VIEWS,
  inQuestionView,
  questionActions,
  type QuestionView,
} from '../../../features/improvement/question-columns'
import {
  listSearch,
  openHref,
  useListState,
  viewHref,
  type ListSearch,
} from '../../../patterns/listState'
import type {
  OpenQuestion,
  OpenQuestionWording,
  QuestionResolution,
  QuestionResolutionBody,
} from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'
import { humanError } from '../../../api/errorMessages'
import { pluralize } from '../../../patterns/pluralize'
import { ImprovementTabs, WAITING_TABS_KEY } from '../../../features/improvement/ImprovementTabs'
import { useValidatedSearch } from '../../../useValidatedSearch'

const SUBTITLE =
  'What people needed the organisation to have decided or written down, gathered from the conversations that ran into it. An answer goes to Review as a proposal; a question that needs a decision can go to the people who decide.'

const CURATOR_SUBTITLE =
  'What people needed written down in the domains you own, gathered from the conversations that ran into it. Admins answer or dismiss these questions; if you know an answer, send it to one of them.'

type QuestionSearch = { view?: QuestionView; open?: string } & ListSearch

function validateSearch(raw: Record<string, unknown>): QuestionSearch {
  return {
    ...listSearch(raw),
    ...viewSearch(raw),
    ...(typeof raw.open === 'string' && raw.open !== '' ? { open: raw.open } : {}),
  }
}

function viewSearch(raw: Record<string, unknown>): { view?: QuestionView } {
  const view = ROUTED_QUESTION_VIEWS.find((v) => v.id === raw.view)?.id
  return view && view !== 'open' ? { view } : {}
}

export const Route = createFileRoute('/admin/improvement/questions')({
  validateSearch,
  component: QuestionsRoute,
})

function QuestionsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const decisions = useMemo(() => decisionsApi(api), [api])
  const navigate = Route.useNavigate()
  const queryClient = useQueryClient()
  const routed = useValidatedSearch(Route)
  const search = useMemo(() => validateSearch(routed), [routed])
  const readOnly = !(bootstrap.user.is_admin && bootstrap.user.can_read_transcripts)
  const routing = curatorRoutingOn(bootstrap)
  const views = routing ? ROUTED_QUESTION_VIEWS : QUESTION_VIEWS
  const requested = search.view ?? 'open'
  const view = readOnly || !views.some((v) => v.id === requested) ? 'open' : requested
  const update = useCallback(
    (patch: ListSearch) =>
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, ...patch }),
        replace: true,
      }),
    [navigate],
  )
  const { term, setTerm } = useListState(search, update)
  const columns = useMemo(
    () => questionColumns((id) => openHref(QUESTIONS_PATH, search, id), topicFindingsOn(bootstrap)),
    [search, bootstrap],
  )
  const deciding = questionDecideOn(bootstrap) && !readOnly
  const [decidingOn, setDecidingOn] = useState<OpenQuestion | null>(null)
  const [improvementsOpen, setImprovementsOpen] = useState(false)
  const [answering, setAnswering] = useState<OpenQuestion | null>(null)
  const [dismissing, setDismissing] = useState<OpenQuestion | null>(null)
  const [note, setNote] = useState('')
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())

  const queryKey = ['improvement', 'questions', readOnly ? 'curated' : 'all']
  const questions = useQuery({
    queryKey,
    queryFn: () => (readOnly ? client.curatedQuestions() : client.openQuestions(true)),
  })
  const decisionsOn = useQuery({
    enabled: !readOnly,
    queryKey: ['decisions', 'available'],
    queryFn: () =>
      decisions.decisionDomains().then(
        () => true,
        (error: unknown) => {
          if (error instanceof ApiError && error.status === 404) return false
          throw error
        },
      ),
  })
  const domains = useQuery({
    queryKey: ['improvement', 'domains'],
    queryFn: () => client.domains(),
  })
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey }),
      queryClient.invalidateQueries({ queryKey: WAITING_TABS_KEY }),
    ])
  const openQuestion = (id: string | undefined) =>
    void navigate({ resetScroll: false, search: (prev) => ({ ...prev, open: id }) })

  const answer = useMutation({
    mutationFn: ({ id, text }: { id: string; text: string }) => client.answer(id, text),
    onSuccess: () => {
      setAnswering(null)
      toast('Sent to review as a proposal after the next improvement run.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not send the answer: ' + humanError(e), 'error'),
  })
  const dismiss = useMutation({
    mutationFn: ({ id, text }: { id: string; text: string }) =>
      client.dismissQuestion(id, text.trim() || null),
    onSuccess: () => {
      setDismissing(null)
      setNote('')
      toast('Dismissed.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not dismiss it: ' + humanError(e), 'error'),
  })
  const merge = useMutation({
    mutationFn: (ids: string[]) => client.mergeQuestions(ids),
    onSuccess: (merged) => {
      setSelected(new Set())
      toast(`Merged into one question with ${merged.wordings.length} wordings.`, 'success')
      openQuestion(merged.question_id)
      return refresh()
    },
    onError: (e: Error) => toast('Could not merge them: ' + humanError(e), 'error'),
  })
  const split = useMutation({
    mutationFn: (wording: OpenQuestionWording) => client.splitQuestion(wording.question_id),
    onSuccess: () => {
      toast('Split out. It is now a question of its own.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not split it out: ' + humanError(e), 'error'),
  })
  const unsplit = useMutation({
    mutationFn: (wording: OpenQuestionWording) => client.unsplitQuestion(wording.question_id),
    onSuccess: () => {
      toast('It can be grouped with its other wordings again.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not group it again: ' + humanError(e), 'error'),
  })
  const setDomain = useMutation({
    mutationFn: ({ id, domainId }: { id: string; domainId: string | null }) =>
      client.setQuestionDomain(id, domainId),
    onSuccess: () => {
      toast('Domain saved.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not set the domain: ' + humanError(e), 'error'),
  })
  const confirmDomains = useMutation({
    mutationFn: (ids: string[]) => client.confirmQuestionDomains(ids),
    onSuccess: (confirmed) => {
      setSelected(new Set())
      toast(
        `Confirmed ${pluralize(confirmed, 'suggested domain')}. Their domain owners see these questions now.`,
        'success',
      )
      return refresh()
    },
    onError: (e: Error) => toast('Could not confirm the domains: ' + humanError(e), 'error'),
  })
  const reopen = useMutation({
    mutationFn: (id: string) => client.reopenQuestion(id),
    onSuccess: () => {
      toast('Reopened.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not reopen it: ' + humanError(e), 'error'),
  })

  const resolve = useMutation({
    mutationFn: ({ id, body }: { id: string; body: QuestionResolutionBody }) =>
      client.resolveQuestion(id, body),
    onSuccess: (result: QuestionResolution) => {
      setDecidingOn(null)
      const told =
        result.notified > 0
          ? ` ${pluralize(result.notified, 'person', 'people')} who asked will be told.`
          : ''
      const done =
        result.target === 'decision'
          ? 'Decision recorded and the question closed.'
          : result.target === 'metric'
            ? 'Proposed on the metric for review, and the question closed.'
            : 'Sent to Review as a proposal after the next improvement run. The people who asked are told once it is approved.'
      toast(done + told, 'success')
      return Promise.all([
        refresh(),
        queryClient.invalidateQueries({ queryKey: ['improvement', 'question-detail'] }),
      ])
    },
  })

  const all = questions.data
  const rows = all?.filter((row) => inQuestionView(row, view, routing))
  const opened = all?.find((row) => row.wordings.some((v) => v.question_id === search.open))
  const chosen = (rows ?? []).filter((row) => selected.has(row.question_id))
  const suggested = chosen.filter((row) => row.domain_suggested)
  const detail = useQuery({
    enabled: deciding && opened !== undefined,
    queryKey: ['improvement', 'question-detail', opened?.question_id],
    queryFn: () => client.questionDetail(opened?.question_id ?? ''),
  })

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={readOnly ? CURATOR_SUBTITLE : SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      secondaryAction={
        deciding
          ? { label: 'Improvement summary', onClick: () => setImprovementsOpen(true) }
          : undefined
      }
      tabs={<ImprovementTabs api={api} bootstrap={bootstrap} path={QUESTIONS_PATH} />}
      views={
        readOnly ? undefined : (
          <ViewTabs
            views={views.map((v) => ({
              id: v.id,
              label: v.label,
              count: all?.filter((row) => inQuestionView(row, v.id, routing)).length,
              href: viewHref(QUESTIONS_PATH, search, v.id === 'open' ? undefined : v.id),
            }))}
            activeId={view}
            onSelect={(id) =>
              void navigate({
                resetScroll: false,
                search: (prev) => ({
                  ...prev,
                  view: id === 'open' ? undefined : (id as QuestionView),
                }),
              })
            }
          />
        )
      }
      search={{
        label: 'Search questions',
        placeholder: 'Search questions',
        value: term,
        onChange: setTerm,
        searchText: questionSearchText,
      }}
      query={{
        data: rows,
        isPending: questions.isPending,
        isError: questions.isError,
        error: questions.error,
      }}
      body={{
        columns,
        rowKey: (row) => row.question_id,
        selectedKey: opened?.question_id,
        onRowActivate: (row) => openQuestion(row.question_id),
        selection:
          view === 'open' && !readOnly
            ? {
                selected,
                onChange: setSelected,
                label: (row) => `Select ${row.subject}`,
              }
            : undefined,
        rowActions: readOnly
          ? undefined
          : (row) =>
              questionActions(
                row,
                {
                  answer: setAnswering,
                  dismiss: (q) => {
                    setNote('')
                    setDismissing(q)
                  },
                  reopen: (q) => reopen.mutate(q.question_id),
                },
                decisionsOn.data === true,
              ),
        messages: {
          loading: 'Loading open questions',
          empty: readOnly
            ? 'No open question in the domains you own. Questions appear here when conversations run into something undecided in these domains.'
            : view === 'open'
              ? 'No open question right now.'
              : view === 'not_question'
                ? 'Every open entry asks something. Entries that only state something is missing land here.'
                : 'None yet.',
          failed: questions.error ? 'Failed to load: ' + questions.error.message : undefined,
        },
      }}
      aside={questionAside(
        opened,
        domains.isError ? 'failed' : (domains.data ?? 'loading'),
        decisionsOn.data === true,
        bootstrap.user.can_chat === true,
        {
          answer: setAnswering,
          dismiss: (q) => {
            setNote('')
            setDismissing(q)
          },
          reopen: (q) => reopen.mutate(q.question_id),
          split: (wording) => split.mutate(wording),
          unsplit: (wording) => unsplit.mutate(wording),
          setDomain: (q, domainId) => setDomain.mutate({ id: q.question_id, domainId }),
          merge: (ids) => merge.mutate(ids),
          close: () => openQuestion(undefined),
        },
        readOnly,
        deciding
          ? {
              askers: detail.isError
                ? 'failed'
                : detail.data
                  ? (detail.data.askers ?? { named: [], others: 0 })
                  : 'loading',
              retryAskers: () => void detail.refetch(),
              decide: (q) => {
                resolve.reset()
                setDecidingOn(q)
              },
            }
          : undefined,
      )}
    >
      {chosen.length > 0 ? (
        <BulkBar
          count={chosen.length}
          label="Actions for selected questions"
          busy={merge.isPending || confirmDomains.isPending}
          onClear={() => setSelected(new Set())}
          actions={[
            {
              label: 'Merge into one question',
              disabled: chosen.length < 2,
              disabledReason: 'Select at least two questions to merge.',
              onClick: () => merge.mutate(chosen.map((row) => row.question_id)),
            },
            ...(routing
              ? [
                  {
                    label: 'Confirm suggested domains',
                    disabled: suggested.length === 0,
                    disabledReason: 'None of the selected questions has a suggested domain.',
                    onClick: () => confirmDomains.mutate(suggested.map((row) => row.question_id)),
                  },
                ]
              : []),
          ]}
        />
      ) : null}
      <AnswerDialog
        question={answering}
        busy={answer.isPending}
        onCancel={() => setAnswering(null)}
        onAnswer={(text) => answering && answer.mutate({ id: answering.question_id, text })}
      />
      {deciding ? (
        <>
          <DecideDialog
            question={decidingOn}
            metricNotes={metricNotesOn(bootstrap)}
            decisions={decisionsOn.data === true}
            busy={resolve.isPending}
            error={resolve.error ? 'Could not decide it: ' + humanError(resolve.error) : undefined}
            onDraft={(q) => client.draftQuestionAnswer(q.question_id)}
            onCancel={() => setDecidingOn(null)}
            onDecide={(body) => decidingOn && resolve.mutate({ id: decidingOn.question_id, body })}
          />
          <ImprovementsDialog
            open={improvementsOpen}
            client={client}
            onClose={() => setImprovementsOpen(false)}
          />
        </>
      ) : null}
      <ConfirmAction
        open={dismissing !== null}
        title="Dismiss this question?"
        body="It leaves the open list with every wording grouped with it. It comes back if someone asks it again in a new conversation."
        confirmLabel="Dismiss"
        busyLabel="Dismissing…"
        busy={dismiss.isPending}
        tone="primary"
        onCancel={() => setDismissing(null)}
        onConfirm={() => dismissing && dismiss.mutate({ id: dismissing.question_id, text: note })}
      >
        <NoteField id="imp-dismiss-note" label="Note (optional)" value={note} onChange={setNote} />
      </ConfirmAction>
    </IndexPage>
  )
}
