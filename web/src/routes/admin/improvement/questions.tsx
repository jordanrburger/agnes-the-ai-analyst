import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { toast } from '../../../patterns/toast'
import { ConfirmAction, IndexPage, SectionTabs, ViewTabs } from '../../../patterns'
import { ApiError } from '../../../api/errors'
import { decisionsApi } from '../../../features/decisions/api'
import { improvementApi } from '../../../features/improvement/api'
import { NoteField } from '../../../features/improvement/NoteField'
import { improvementTabs, QUESTIONS_PATH } from '../../../features/improvement/paths'
import {
  AnswerDialog,
  questionSearchText,
  QUESTION_COLUMNS,
  QUESTION_VIEWS,
  questionActions,
  type QuestionView,
} from '../../../features/improvement/question-columns'
import {
  listSearch,
  useListState,
  viewHref,
  type ListSearch,
} from '../../../features/improvement/listState'
import type { OpenQuestion } from '../../../features/improvement/types'

const SUBTITLE =
  'What people needed the organisation to have decided or written down, and it had not, gathered from every conversation that ran into it. An answer goes to review as a proposal; a question that needs a decision can go to the people who decide.'

function validateSearch(raw: Record<string, unknown>): { view?: QuestionView } & ListSearch {
  return { ...listSearch(raw), ...viewSearch(raw) }
}

function viewSearch(raw: Record<string, unknown>): { view?: QuestionView } {
  const view = QUESTION_VIEWS.find((v) => v.id === raw.view)?.id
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
  const search = Route.useSearch()
  const view = search.view ?? 'open'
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
  const [answering, setAnswering] = useState<OpenQuestion | null>(null)
  const [dismissing, setDismissing] = useState<OpenQuestion | null>(null)
  const [note, setNote] = useState('')

  const queryKey = ['improvement', 'questions']
  const questions = useQuery({ queryKey, queryFn: () => client.openQuestions(true) })
  const decisionsOn = useQuery({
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
  const refresh = () => queryClient.invalidateQueries({ queryKey })

  const answer = useMutation({
    mutationFn: ({ id, text }: { id: string; text: string }) => client.answer(id, text),
    onSuccess: () => {
      setAnswering(null)
      toast('Sent to review as a proposal after the next improvement run.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not send the answer: ' + e.message, 'error'),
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
    onError: (e: Error) => toast('Could not dismiss it: ' + e.message, 'error'),
  })
  const reopen = useMutation({
    mutationFn: (id: string) => client.reopenQuestion(id),
    onSuccess: () => {
      toast('Reopened.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not reopen it: ' + e.message, 'error'),
  })

  const all = questions.data
  const rows = all?.filter((row) => row.status === view)

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, QUESTIONS_PATH)} />}
      views={
        <ViewTabs
          views={QUESTION_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            count: all?.filter((row) => row.status === v.id).length,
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
        columns: QUESTION_COLUMNS,
        rowKey: (row) => row.question_id,
        rowActions: (row) =>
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
          empty: view === 'open' ? 'No open question right now.' : 'None yet.',
          failed: questions.error ? 'Failed to load: ' + questions.error.message : undefined,
        },
      }}
    >
      <AnswerDialog
        question={answering}
        busy={answer.isPending}
        onCancel={() => setAnswering(null)}
        onAnswer={(text) => answering && answer.mutate({ id: answering.question_id, text })}
      />
      <ConfirmAction
        open={dismissing !== null}
        title="Dismiss this question?"
        body="It leaves the open list. It comes back if someone asks it again in a new conversation."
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
