import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { useRun, useSet, type SetDetail } from '../../../features/brain-score/api'
import { AttemptPanel } from '../../../features/brain-score/AttemptPanel'
import { RunConfirm, StopRunConfirm } from '../../../features/brain-score/RunConfirm'
import { QuestionPanel } from '../../../features/brain-score/QuestionPanel'
import { runRoster, runSection } from '../../../features/brain-score/RunGrid'
import { RunsPanel } from '../../../features/brain-score/RunsPanel'
import { validateSetSearch, type SetSearch } from '../../../features/brain-score/search'
import {
  AddPersonDialog,
  ArchiveSetConfirm,
  RemovePersonConfirm,
  RenameSetDialog,
} from '../../../features/brain-score/SetDialogs'
import {
  activeRunOf,
  SET_NOT_FOUND,
  setAside,
  setFacts,
  setHeader,
  setNoteItems,
  useSetActions,
} from '../../../features/brain-score/setView'
import { DetailPage, Note, byUrgency } from '../../../patterns'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/knowledge/score/$set_id')({
  validateSearch: validateSetSearch,
  component: BrainScoreSetRoute,
})

type Dialog = 'run' | 'stop' | 'rename' | 'archive' | 'add-person'

function BrainScoreSetRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { set_id: setId } = Route.useParams()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const query = useSet(api, setId)
  const selectedRunId = search.run ?? query.data?.runs[0]?.id
  const run = useRun(api, selectedRunId)
  const actions = useSetActions(api, setId)
  const [dialog, setDialog] = useState<Dialog | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)
  const now = new Date()
  const open = (next: Partial<SetSearch>, replace = false) =>
    void navigate({
      replace,
      search: (prev) => ({
        ...(prev.run ? { run: prev.run } : {}),
        ...(prev.show ? { show: prev.show } : {}),
        ...next,
      }),
      resetScroll: false,
    })
  const addQuestion = () => open({ question: 'new' })
  const set = query.data
  const activeRun = set ? activeRunOf(set, run.data?.run) : undefined
  useEffect(() => {
    if (!activeRun && dialog === 'stop') setDialog(null)
  }, [activeRun, dialog])
  return (
    <DetailPage<SetDetail>
      query={query}
      nav={knowledgeNav(api, bootstrap)}
      header={(s) => ({
        ...setHeader(s, {
          now,
          activeRun,
          stop: () => setDialog('stop'),
          busy: actions.busy,
          addQuestion,
          run: () => setDialog('run'),
          rename: () => setDialog('rename'),
          pin: () => actions.pin.mutate(),
          archive: () => setDialog('archive'),
          unarchive: () => actions.unarchive.mutate(),
        }),
        facts: setFacts(s, run.data),
      })}
      notes={(s) => {
        const items = byUrgency(setNoteItems(runRoster(s, run.data).set, run.data, open))
        return items.length > 0 ? <Note items={items} /> : null
      }}
      sections={(s) => {
        const roster = runRoster(s, run.data)
        return [
          runSection(roster.set, {
            selectedRunId,
            now,
            cells: run.data?.grid,
            removed: roster.removed,
            run,
            search,
            onShow: (show) =>
              void navigate({
                search: (prev) => ({ ...prev, show: show === 'all' ? undefined : show }),
                resetScroll: false,
              }),
            open,
            addQuestion,
          }),
        ]
      }}
      aside={(s) =>
        setAside(
          s,
          run.data,
          {
            selectedRunId,
            open,
            addPerson: () => setDialog('add-person'),
            removePerson: setRemoving,
          },
          now,
        )
      }
      stickyAside
      loading="Loading set…"
      notFound={SET_NOT_FOUND}
    >
      {set && (
        <>
          <RunConfirm
            api={api}
            bootstrap={bootstrap}
            set={set}
            open={dialog === 'run'}
            onClose={() => setDialog(null)}
            onStarted={(runId) => open({ run: runId }, true)}
          />
          <StopRunConfirm
            api={api}
            run={activeRun}
            open={dialog === 'stop'}
            onClose={() => setDialog(null)}
          />
          <RenameSetDialog
            api={api}
            set={set.set}
            open={dialog === 'rename'}
            onClose={() => setDialog(null)}
          />
          <ArchiveSetConfirm
            api={api}
            set={set.set}
            open={dialog === 'archive'}
            onClose={() => setDialog(null)}
          />
          <AddPersonDialog
            api={api}
            setId={setId}
            personas={set.personas}
            open={dialog === 'add-person'}
            onClose={() => setDialog(null)}
          />
          {search.attempt && (
            <AttemptPanel
              api={api}
              bootstrap={bootstrap}
              set={runRoster(set, run.data).set}
              attemptId={search.attempt}
              onClose={() => open({})}
              onEditQuestion={(question) => open({ question })}
            />
          )}
          {search.question && (
            <QuestionPanel
              api={api}
              bootstrap={bootstrap}
              set={set}
              questionId={search.question}
              onClose={() => open({})}
              onSaved={(question) => open({ question }, true)}
            />
          )}
          {search.runs && (
            <RunsPanel
              set={set}
              selectedRunId={selectedRunId}
              onPick={(run) => open({ run })}
              onClose={() => open({})}
            />
          )}
          <RemovePersonConfirm
            api={api}
            setId={setId}
            persona={set.personas.find((p) => p.id === removing) ?? null}
            onClose={() => setRemoving(null)}
          />
        </>
      )}
    </DetailPage>
  )
}
