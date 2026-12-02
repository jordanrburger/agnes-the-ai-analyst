import { Button, ButtonInline, Table } from '@keboola/design'
import { CheckIcon, LockIcon } from '@keboola/design/icons'
import {
  DeltaChip,
  IconButton,
  Segmented,
  StateView,
  StatusMark,
  formatNumber,
  momentText,
  type DetailSection,
} from '../../patterns'
import {
  isActiveRun,
  type GridCell,
  type RunDetail,
  type SetDetail,
  type SetPersona,
  type SetQuestion,
} from './api'
import {
  cellResult,
  changeWords,
  isProblem,
  resultMark,
  RESULT_WORD,
  type CellResult,
} from './marks'
import type { SetSearch } from './search'
import { personaName } from './setView'

export type GridShow = 'all' | 'problems' | 'changed'

const cellKey = (questionId: string, personaId: string) => `${questionId}\u0000${personaId}`

const NONE_REMOVED: ReadonlySet<string> = new Set()

export interface RunRoster {
  set: SetDetail
  removed: ReadonlySet<string>
}

export function runRoster(set: SetDetail, run: RunDetail | undefined): RunRoster {
  if (!run) return { set, removed: NONE_REMOVED }
  const asked = new Map(run.questions.map((q) => [q.id, q.question] as const))
  const questionIds = new Set(set.questions.map((q) => q.id))
  const personaIds = new Set(set.personas.map((p) => p.id))
  const questions = run.questions.filter((q) => q.removed && !questionIds.has(q.id))
  const personas = run.personas.filter((p) => p.removed && !personaIds.has(p.id))
  return {
    set: {
      ...set,
      questions: [
        ...set.questions.map((q) => ({ ...q, question: asked.get(q.id) || q.question })),
        ...questions.map((q): SetQuestion => ({
          id: q.id,
          position: 0,
          question: q.question,
          repeats: 0,
          trusted_path: null,
          expectations: [],
        })),
      ],
      personas: [
        ...set.personas,
        ...personas.map((p): SetPersona => ({
          id: p.id,
          user_id: '',
          label: p.label,
          reach_note: null,
          may_view: false,
          run_blocked_reason: null,
        })),
      ],
    },
    removed:
      questions.length + personas.length === 0
        ? NONE_REMOVED
        : new Set([...questions, ...personas].map((item) => item.id)),
  }
}

function rowCells(question: SetQuestion, cells: GridCell[] | undefined): GridCell[] {
  return (cells ?? []).filter((cell) => cell.question_id === question.id)
}

const hasProblem = (cells: GridCell[]) => cells.some((cell) => isProblem(cellResult(cell)))
const hasChange = (cells: GridCell[]) => cells.some((cell) => cell.change !== null)

export function gridCounts(
  questions: SetQuestion[],
  cells: GridCell[] | undefined,
): { all: number; problems: number; changed: number } {
  return {
    all: questions.length,
    problems: questions.filter((q) => hasProblem(rowCells(q, cells))).length,
    changed: questions.filter((q) => hasChange(rowCells(q, cells))).length,
  }
}

export function ResultIcon({ result, bare = false }: { result: CellResult; bare?: boolean }) {
  const mark = resultMark(result)
  if (mark === 'tick')
    return <CheckIcon aria-hidden size={14} className="tw:size-3.5 tw:text-muted-foreground" />
  if (mark === 'lock')
    return <LockIcon aria-hidden size={14} className="tw:size-3.5 tw:text-muted-foreground" />
  if (bare) return <StatusMark bare tone={mark.tone} glyph={mark.glyph} />
  return <StatusMark compact tone={mark.tone} glyph={mark.glyph} label={RESULT_WORD[result]} />
}

export function ResultWord({ result }: { result: CellResult }) {
  const mark = resultMark(result)
  if (typeof mark === 'string')
    return (
      <span className="tw:inline-flex tw:items-center tw:gap-1.5">
        <ResultIcon result={result} />
        {RESULT_WORD[result]}
      </span>
    )
  return <StatusMark tone={mark.tone} glyph={mark.glyph} label={RESULT_WORD[result]} />
}

function ChangeArrow({ change }: { change: GridCell['change'] }) {
  const words = changeWords(change)
  if (!words) return null
  return (
    <DeltaChip
      iconOnly
      movement={change === 'worse' ? 'down' : 'up'}
      tone={change === 'worse' ? 'bad' : 'good'}
      text={words}
    />
  )
}

interface CellProps {
  question: SetQuestion
  persona: SetPersona
  cell: GridCell | undefined
  asked: boolean
  started: boolean
  openAttemptId?: string
  onOpenAttempt: (attemptId: string) => void
}

const QUESTION_COLUMN = 'tw:sticky tw:left-0 tw:z-10 tw:bg-card'

const PERSON_COLUMN = 'tw:px-1 tw:text-center'

const SELECTED_CELL = {
  background: 'var(--ds-state-selected-bg)',
  color: 'var(--ds-state-selected-ink)',
}

function GridCellView({
  question,
  persona,
  cell,
  asked,
  started,
  openAttemptId,
  onOpenAttempt,
}: CellProps) {
  const name = personaName(persona)
  if (!cell && !asked)
    return (
      <span title={`Not asked as ${name}`} className="tw:text-muted-foreground">
        ·
      </span>
    )
  if (!cell || !started) return null
  const result = cellResult(cell)
  if (!cell.attempt_id) return <ResultIcon result={result} />
  const attemptId = cell.attempt_id
  const change = changeWords(cell.change)
  const label = `${question.question}: ${RESULT_WORD[result]} as ${name}${change ? ` · ${change}` : ''}`
  const pressed = openAttemptId === attemptId
  return (
    <IconButton
      label={label}
      variant="invisible"
      size="small"
      block
      style={pressed ? SELECTED_CELL : undefined}
      aria-pressed={pressed}
      onClick={() => onOpenAttempt(attemptId)}
    >
      <ResultIcon result={result} bare />
      <ChangeArrow change={cell.change} />
    </IconButton>
  )
}

export interface RunGridProps {
  questions: SetQuestion[]
  personas: SetPersona[]
  cells: GridCell[] | undefined
  show: GridShow
  removed?: ReadonlySet<string>
  openAttemptId?: string
  onOpenAttempt: (attemptId: string) => void
  onOpenQuestion: (questionId: string) => void
}

const EMPTY_FILTER: Record<Exclude<GridShow, 'all'>, string> = {
  problems: 'No problems in this run',
  changed: 'Nothing changed since the last run',
}

export function RunGrid({
  questions,
  personas,
  cells,
  show,
  removed = NONE_REMOVED,
  openAttemptId,
  onOpenAttempt,
  onOpenQuestion,
}: RunGridProps) {
  const byPair = new Map(
    (cells ?? []).map((cell) => [cellKey(cell.question_id, cell.persona_id), cell]),
  )
  const started = (cells ?? []).some(
    (cell) => cell.attempt_id !== null || cell.status !== 'waiting',
  )
  const shown: GridShow = cells ? show : 'all'
  const rows = questions.filter((q) => {
    if (shown === 'problems') return hasProblem(rowCells(q, cells))
    if (shown === 'changed') return hasChange(rowCells(q, cells))
    return true
  })
  if (rows.length === 0 && shown !== 'all')
    return <StateView state="empty" message={EMPTY_FILTER[shown]} />
  return (
    <Table aria-label="Answers by question and person" containerClassName="tw:overflow-x-auto">
      <Table.Header>
        <Table.Row>
          <Table.Head className={QUESTION_COLUMN}>
            <span className="tw:block tw:min-w-40">Question</span>
          </Table.Head>
          {personas.map((persona) => (
            <Table.Head
              key={persona.id}
              className={`${PERSON_COLUMN} tw:text-xs tw:whitespace-normal`}
            >
              <span
                title={personaName(persona)}
                className="tw:mx-auto tw:line-clamp-2 tw:w-14 tw:break-words"
              >
                {personaName(persona)}
              </span>
              {removed.has(persona.id) && (
                <>
                  {' '}
                  <span className="tw:block tw:font-normal tw:text-muted-foreground">
                    (removed)
                  </span>
                </>
              )}
            </Table.Head>
          ))}
        </Table.Row>
      </Table.Header>
      <Table.Body>
        {rows.map((question) => (
          <Table.Row key={question.id}>
            <Table.Cell className={QUESTION_COLUMN}>
              <span className="tw:flex tw:min-w-40 tw:flex-col tw:items-start tw:gap-0.5">
                {removed.has(question.id) ? (
                  <span>{question.question}</span>
                ) : (
                  <ButtonInline
                    color="dark"
                    className="tw:text-left"
                    onClick={() => onOpenQuestion(question.id)}
                  >
                    {question.question}
                  </ButtonInline>
                )}
                <span className="tw:text-xs tw:text-muted-foreground">
                  {removed.has(question.id)
                    ? 'Removed from the set'
                    : question.trusted_path
                      ? `Uses ${question.trusted_path.name}`
                      : 'Any definition'}
                </span>
              </span>
            </Table.Cell>
            {personas.map((persona) => (
              <Table.Cell key={persona.id} className={PERSON_COLUMN}>
                <GridCellView
                  question={question}
                  persona={persona}
                  cell={byPair.get(cellKey(question.id, persona.id))}
                  asked={question.expectations.some((e) => e.persona_id === persona.id)}
                  started={started}
                  openAttemptId={openAttemptId}
                  onOpenAttempt={onOpenAttempt}
                />
              </Table.Cell>
            ))}
          </Table.Row>
        ))}
      </Table.Body>
    </Table>
  )
}

function GridFilter({
  counts,
  show,
  onShow,
}: {
  counts: ReturnType<typeof gridCounts>
  show: GridShow
  onShow: (show: GridShow) => void
}) {
  return (
    <Segmented
      type="single"
      size="small"
      aria-label="Questions shown"
      value={show}
      onValueChange={(next: string) => {
        if (next === 'all' || next === 'problems' || next === 'changed') onShow(next)
      }}
    >
      <Segmented.Item value="all">All {formatNumber(counts.all)}</Segmented.Item>
      <Segmented.Item value="problems">Problems {formatNumber(counts.problems)}</Segmented.Item>
      <Segmented.Item value="changed">
        Changed since last run {formatNumber(counts.changed)}
      </Segmented.Item>
    </Segmented>
  )
}

function RunLegend() {
  const item = 'tw:inline-flex tw:items-center tw:gap-1'
  return (
    <span className="tw:flex tw:flex-wrap tw:gap-x-4 tw:gap-y-1 tw:text-xs tw:text-muted-foreground">
      <span className={item}>
        <CheckIcon aria-hidden size={13} />
        right
      </span>
      <span className={item}>
        <LockIcon aria-hidden size={13} />
        refused, as expected
      </span>
      <span className={item}>
        <StatusMark bare tone="failed" />
        wrong, leak or failed
      </span>
      <span className={item}>
        <StatusMark bare tone="needs-you" />
        answer changed or needs a look
      </span>
      <span className={item}>
        <StatusMark bare tone="found" />
        asked back
      </span>
      <span className={item}>
        <ResultIcon result="skipped" bare />
        skipped
      </span>
      <span className={item}>
        <span aria-hidden className="tw:inline-flex tw:gap-0.5">
          <DeltaChip iconOnly movement="down" tone="bad" text="worse than last run" />
          <DeltaChip iconOnly movement="up" tone="good" text="better than last run" />
        </span>
        changed since last run
      </span>
      <span className={item}>
        <span aria-hidden>·</span>
        not asked
      </span>
    </span>
  )
}

export interface RunQueryState {
  isError: boolean
  refetch: () => unknown
}

export interface RunSectionContext {
  selectedRunId?: string
  now: Date
  cells: GridCell[] | undefined
  removed?: ReadonlySet<string>
  run: RunQueryState
  search: SetSearch
  onShow: (show: GridShow) => void
  open: (next: Partial<SetSearch>) => void
  addQuestion: () => void
}

export function runSection(set: SetDetail, ctx: RunSectionContext): DetailSection {
  const selected = set.runs.find((r) => r.id === ctx.selectedRunId)
  const title = !selected
    ? 'Questions'
    : isActiveRun(selected.status)
      ? 'This run'
      : selected.started_at
        ? `Run of ${momentText(selected.started_at, ctx.now, { withDay: true })}`
        : 'Run'
  const archived = set.set.archived_at !== null
  if (set.questions.length === 0)
    return {
      id: 'run',
      title,
      body: (
        <StateView
          state="empty"
          message="No questions yet"
          action={
            archived ? undefined : (
              <ButtonInline onClick={ctx.addQuestion}>Add question</ButtonInline>
            )
          }
        />
      ),
    }
  if (ctx.selectedRunId && !ctx.cells)
    return {
      id: 'run',
      title,
      body: ctx.run.isError ? (
        <StateView
          state="failed"
          message="This run didn't load."
          action={
            <Button variant="secondary" onClick={() => void ctx.run.refetch()}>
              Try again
            </Button>
          }
        />
      ) : (
        <StateView state="loading" message="Loading run…" />
      ),
    }
  const show: GridShow = ctx.search.show ?? 'all'
  const ran = ctx.cells !== undefined
  return {
    id: 'run',
    title,
    meta: 'every question × every person',
    actions: ran ? (
      <GridFilter counts={gridCounts(set.questions, ctx.cells)} show={show} onShow={ctx.onShow} />
    ) : undefined,
    body: (
      <RunGrid
        questions={set.questions}
        personas={set.personas}
        cells={ctx.cells}
        show={show}
        removed={ctx.removed}
        openAttemptId={ctx.search.attempt}
        onOpenAttempt={(attempt) => ctx.open({ attempt })}
        onOpenQuestion={(question) => ctx.open({ question })}
      />
    ),
    footer: ran ? <RunLegend /> : undefined,
  }
}
