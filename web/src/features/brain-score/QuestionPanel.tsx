import { Button, ButtonInline, FormGroup, Label, Textarea } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import type { components } from '../../api/schema'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { humanError, placeErrors, type PlacedErrors } from '../../api/errorMessages'
import type { Bootstrap } from '../../bootstrap'
import { brandNames } from '../../brand'
import {
  ConfirmAction,
  DebouncedSearchInput,
  IconButton,
  ListRow,
  Note,
  ResourceChip,
  SidePanel,
  StateView,
  TagChip,
  type OverflowMenuItem,
} from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import {
  brainScoreKeys,
  useDefinitions,
  type DefinitionOption,
  type SetDetail,
  type SetPersona,
  type SetQuestion,
} from './api'
import { personaName, useRefreshSet } from './setView'

type TrustedPath = NonNullable<SetQuestion['trusted_path']>
type CreateBody = components['schemas']['BrainScoreQuestionCreateIn']
type EditBody = components['schemas']['BrainScoreQuestionEditIn']

export interface QuestionPanelProps {
  api: ApiClient
  bootstrap: Bootstrap
  set: SetDetail
  questionId: string | 'new'
  onClose: () => void
  onSaved: (questionId: string) => void
}

interface Draft {
  question: string
  shared: string
  sharedBase: string
  perPerson: boolean
  per: Record<string, string>
  asked: string[]
  path: TrustedPath | null
}

interface Loaded {
  draft: Draft
  hidden: ReadonlySet<string>
  versions: Record<string, number>
  summaries: Record<string, string>
}

const QUESTION_MAX = 2000
const EXPECTED_MAX = 16000
const PATH_KIND_WORD: Record<TrustedPath['kind'], string> = {
  certified_query: 'certified query',
  metric: 'metric',
}
function staleMessage(set: SetDetail, personaId: string | undefined): string {
  const persona = set.personas.find((p) => p.id === personaId)
  const what = persona ? `${personaName(persona)}'s expected answer` : 'this question'
  return `Someone changed ${what} while you edited. Reload it to see their version.`
}

function loadedFrom(set: SetDetail, question: SetQuestion | null): Loaded {
  const known = new Set(set.personas.map((p) => p.id))
  if (!question) {
    return {
      draft: {
        question: '',
        shared: '',
        sharedBase: '',
        perPerson: false,
        per: {},
        asked: set.personas.filter((p) => p.may_view).map((p) => p.id),
        path: null,
      },
      hidden: new Set(),
      versions: {},
      summaries: {},
    }
  }
  const expectations = question.expectations.filter((e) => known.has(e.persona_id))
  const byPersona = new Map(expectations.map((e) => [e.persona_id, e]))
  const visible = expectations.filter((e) => !e.content_hidden)
  const hidden = new Set(expectations.filter((e) => e.content_hidden).map((e) => e.persona_id))
  const texts = visible.map((e) => e.expected_text ?? '')
  return {
    draft: {
      question: question.question,
      shared: texts[0] ?? '',
      sharedBase: texts[0] ?? '',
      perPerson: hidden.size > 0 || new Set(texts).size > 1,
      per: Object.fromEntries(visible.map((e) => [e.persona_id, e.expected_text ?? ''])),
      asked: set.personas.filter((p) => byPersona.has(p.id)).map((p) => p.id),
      path: question.trusted_path,
    },
    hidden,
    versions: Object.fromEntries(visible.map((e) => [e.persona_id, e.version])),
    summaries: Object.fromEntries(
      visible.flatMap((e) => (e.checks_summary ? [[e.persona_id, e.checks_summary]] : [])),
    ),
  }
}

const answerOf = (draft: Draft, personaId: string): string =>
  draft.perPerson ? (draft.per[personaId] ?? draft.shared) : draft.shared

const pathKey = (path: TrustedPath | null): string => (path ? `${path.kind}:${path.id}` : '')

function fingerprint(draft: Draft, hidden: ReadonlySet<string>): string {
  return JSON.stringify({
    question: draft.question,
    asked: draft.asked,
    path: pathKey(draft.path),
    answers: draft.asked.filter((id) => !hidden.has(id)).map((id) => [id, answerOf(draft, id)]),
  })
}

function missingReason(draft: Draft, hidden: ReadonlySet<string>): string | undefined {
  if (!draft.question.trim()) return 'Write the question first.'
  if (draft.asked.length === 0) return 'Choose at least one person who asks it.'
  const open = draft.asked.filter((id) => !hidden.has(id))
  if (open.some((id) => !answerOf(draft, id).trim())) return 'Write the expected answer first.'
  return undefined
}

function staleOf(error: unknown): { personaId: string | undefined } | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const detail = error.detail
  if (typeof detail !== 'object' || detail === null) return null
  const { error: code, persona_id: personaId } = detail as {
    error?: unknown
    persona_id?: unknown
  }
  if (code !== 'expectation_changed') return null
  return { personaId: typeof personaId === 'string' ? personaId : undefined }
}

function Summary({ text }: { text: string | undefined }) {
  if (!text) return null
  return (
    <div className="tw:rounded-md tw:bg-muted tw:px-3 tw:py-2 tw:text-sm tw:text-muted-foreground">
      {text}
    </div>
  )
}

function AnswerField({
  id,
  label,
  value,
  placeholder,
  help,
  error,
  summary,
  onChange,
}: {
  id: string
  label: string
  value: string
  placeholder?: string
  help?: ReactNode
  error: string | undefined
  summary: string | undefined
  onChange: (next: string) => void
}) {
  const errorId = `${id}-error`
  const helpId = `${id}-help`
  const described = [error ? errorId : null, help ? helpId : null].filter(Boolean).join(' ')
  return (
    <FormGroup state={error ? 'error' : 'default'}>
      <Label htmlFor={id}>{label}</Label>
      <Textarea
        id={id}
        value={value}
        maxLength={EXPECTED_MAX}
        minRows={3}
        placeholder={placeholder}
        aria-describedby={described || undefined}
        onValueChange={onChange}
      />
      {error && (
        <FormGroup.Error id={errorId} role="alert">
          {error}
        </FormGroup.Error>
      )}
      {help && <FormGroup.Help id={helpId}>{help}</FormGroup.Help>}
      <Summary text={summary} />
    </FormGroup>
  )
}

function PathPicker({
  api,
  path,
  error,
  onChange,
  onListed,
}: {
  api: ApiClient
  path: TrustedPath | null
  error: string | undefined
  onChange: (next: TrustedPath | null) => void
  onListed: (listed: boolean) => void
}) {
  const listId = useId()
  const labelId = useId()
  const helpId = useId()
  const [term, setTerm] = useState('')
  const [dismissed, setDismissed] = useState<string | null>(null)
  const [active, setActive] = useState(-1)
  const found = useDefinitions(api, term)
  const options: DefinitionOption[] = found.data?.options ?? []
  const searching = term.trim().length >= 2 && dismissed !== term
  const listed = !path && searching && options.length > 0
  useEffect(() => {
    onListed(listed)
  }, [listed, onListed])
  const at = listed && active < options.length ? active : -1
  const pick = (option: DefinitionOption) => {
    onChange({ kind: option.kind, id: option.id, name: option.name })
    setTerm('')
    setActive(-1)
  }
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && listed) {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive(
        at < 0
          ? step > 0
            ? 0
            : options.length - 1
          : (at + step + options.length) % options.length,
      )
      return
    }
    if (event.key === 'Enter' && at >= 0) {
      event.preventDefault()
      const option = options[at]
      if (option) pick(option)
      return
    }
    if (event.key === 'Escape' && listed) {
      event.preventDefault()
      setDismissed(term)
    }
  }
  return (
    <FormGroup
      state={error ? 'error' : 'default'}
      role="group"
      aria-labelledby={labelId}
      aria-describedby={helpId}
    >
      <Label id={labelId}>
        Should use <span className="tw:font-normal tw:text-muted-foreground">(optional)</span>
      </Label>
      {path ? (
        <div className="tw:flex tw:items-center tw:gap-1">
          <ResourceChip
            kind={path.kind === 'metric' ? 'metric' : 'data'}
            name={path.name}
            title={`${path.name} · ${PATH_KIND_WORD[path.kind]}`}
          />
          <IconButton
            variant="invisible"
            size="icon-xs"
            label={`Clear ${path.name}`}
            onClick={() => onChange(null)}
          >
            <X aria-hidden size={12} />
          </IconButton>
        </div>
      ) : (
        <>
          <DebouncedSearchInput
            q={term}
            label="Should use"
            placeholder="Search certified queries and metrics"
            maxLength={200}
            suggestions={{
              listId,
              open: listed,
              activeId: at >= 0 ? `${listId}-${at}` : undefined,
              onKeyDown,
            }}
            onCommit={(next) => {
              setTerm(next)
              setDismissed(null)
              setActive(-1)
            }}
          />
          {listed ? (
            <div id={listId} role="listbox" aria-label="Definitions">
              {options.map((option, index) => (
                <ListRow
                  key={`${option.kind}:${option.id}`}
                  id={`${listId}-${index}`}
                  role="option"
                  tabIndex={-1}
                  selected={index === at}
                  title={option.name}
                  meta={PATH_KIND_WORD[option.kind]}
                  onMouseMove={() => index !== at && setActive(index)}
                  onClick={() => pick(option)}
                />
              ))}
            </div>
          ) : searching && found.isError ? (
            <StateView
              state="failed"
              message="The search failed."
              action={
                <Button variant="secondary" size="small" onClick={() => void found.refetch()}>
                  Try again
                </Button>
              }
            />
          ) : searching && found.isSuccess && !found.isPlaceholderData ? (
            <StateView
              state="nothing_found"
              message={
                found.data?.approvedOnly
                  ? 'Only approved metrics and certified queries are listed. Try another word, or leave this empty to accept any approved definition.'
                  : 'No certified queries or metrics match.'
              }
            />
          ) : searching ? (
            <StateView state="loading" message="Searching certified queries and metrics" />
          ) : null}
        </>
      )}
      {error && <FormGroup.Error role="alert">{error}</FormGroup.Error>}
      <FormGroup.Help id={helpId}>
        Leave empty and any approved definition counts as the right path.
      </FormGroup.Help>
    </FormGroup>
  )
}

function AskedAs({
  personas,
  draft,
  hidden,
  brand,
  error,
  onToggle,
}: {
  personas: readonly SetPersona[]
  draft: Draft
  hidden: ReadonlySet<string>
  brand: string
  error: string | undefined
  onToggle: (personaId: string) => void
}) {
  const labelId = useId()
  const noteId = useId()
  const lockedNames = personas
    .filter((persona) => !persona.may_view || hidden.has(persona.id))
    .map(personaName)
  return (
    <FormGroup
      state={error ? 'error' : 'default'}
      role="group"
      aria-labelledby={labelId}
      aria-describedby={lockedNames.length > 0 ? noteId : undefined}
    >
      <Label id={labelId}>Asked as</Label>
      {personas.length === 0 ? (
        <p className="tw:text-sm tw:text-muted-foreground">Add a person to the set first.</p>
      ) : (
        <div className="tw:flex tw:flex-wrap tw:gap-1">
          {personas.map((persona) => {
            const name = personaName(persona)
            const active = draft.asked.includes(persona.id)
            const locked = !persona.may_view || hidden.has(persona.id)
            return locked ? (
              <TagChip
                key={persona.id}
                active={active}
                title={`You may not view ${brand} as ${name}, so you can't change whether they ask it.`}
              >
                {name}
              </TagChip>
            ) : (
              <TagChip
                key={persona.id}
                active={active}
                selectLabel={`Ask as ${name}`}
                onSelect={() => onToggle(persona.id)}
              >
                {name}
              </TagChip>
            )
          })}
        </div>
      )}
      {lockedNames.length > 0 && (
        <p id={noteId} className="tw:text-sm tw:text-muted-foreground">
          You may not view {brand} as {lockedNames.join(', ')}, so you can&apos;t change whether
          they ask it.
        </p>
      )}
      {error && <FormGroup.Error role="alert">{error}</FormGroup.Error>}
    </FormGroup>
  )
}

function ExpectedAnswers({
  set,
  draft,
  loaded,
  saved,
  brand,
  server,
  setDraft,
}: {
  set: SetDetail
  draft: Draft
  loaded: Loaded
  saved: boolean
  brand: string
  server: PlacedErrors
  setDraft: (update: (prev: Draft) => Draft) => void
}) {
  const baseId = useId()
  const asked = set.personas.filter((p) => draft.asked.includes(p.id))
  const forced = asked.some((p) => loaded.hidden.has(p.id))
  if (!draft.perPerson) {
    const personaError = asked.map((p) => server.at(p.id)).find(Boolean)
    const firstSummary = asked.map((p) => loaded.summaries[p.id]).find(Boolean)
    return (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <AnswerField
          id={`${baseId}-shared`}
          label="Expected answer"
          value={draft.shared}
          placeholder="Write it the way you'd explain it to a colleague: the answer, where it comes from, and what would be wrong."
          help={saved ? undefined : `${brand} will say what it checks after you save.`}
          error={server.at('expected_text') ?? personaError}
          summary={saved ? firstSummary : undefined}
          onChange={(shared) => setDraft((prev) => ({ ...prev, shared }))}
        />
        <div>
          <ButtonInline
            onClick={() =>
              setDraft((prev) => ({
                ...prev,
                perPerson: true,
                per:
                  prev.shared === prev.sharedBase
                    ? prev.per
                    : Object.fromEntries(prev.asked.map((id) => [id, prev.shared] as const)),
              }))
            }
          >
            Different answer per person
          </ButtonInline>
        </div>
      </div>
    )
  }
  const groupError = server.at('expected_text')
  const headingId = `${baseId}-per-heading`
  const helpId = `${baseId}-per-help`
  const errorId = `${baseId}-per-error`
  return (
    <div
      className="tw:flex tw:flex-col tw:gap-3"
      role="group"
      aria-labelledby={headingId}
      aria-describedby={groupError ? `${errorId} ${helpId}` : helpId}
    >
      <div>
        <p id={headingId} className="tw:text-sm tw:font-medium">
          Expected answer, per person
        </p>
        <p id={helpId} className="tw:text-sm tw:text-muted-foreground">
          Write each in plain words. Say &quot;Should refuse&quot; where someone must not get an
          answer.
        </p>
      </div>
      {groupError && (
        <FormGroup state="error">
          <FormGroup.Error id={errorId} role="alert">
            {groupError}
          </FormGroup.Error>
        </FormGroup>
      )}
      {asked.map((persona) => {
        const name = personaName(persona)
        if (loaded.hidden.has(persona.id)) {
          return (
            <div key={persona.id} className="tw:flex tw:flex-col tw:gap-1">
              <p className="tw:text-sm tw:font-medium">{name}</p>
              <p className="tw:text-sm tw:text-muted-foreground">
                You can&apos;t see {name}&apos;s expected answer.
              </p>
            </div>
          )
        }
        return (
          <AnswerField
            key={persona.id}
            id={`${baseId}-${persona.id}`}
            label={name}
            value={answerOf(draft, persona.id)}
            error={server.at(persona.id)}
            summary={loaded.summaries[persona.id]}
            onChange={(text) =>
              setDraft((prev) => ({ ...prev, per: { ...prev.per, [persona.id]: text } }))
            }
          />
        )
      })}
      {!forced && (
        <div>
          <ButtonInline
            onClick={() =>
              setDraft((prev) => {
                const shared =
                  prev.shared ||
                  (prev.asked.map((id) => prev.per[id]).find((text) => text?.trim()) ?? '')
                return { ...prev, perPerson: false, shared, sharedBase: shared }
              })
            }
          >
            Same answer for everyone
          </ButtonInline>
        </div>
      )}
    </div>
  )
}

function QuestionForm({
  api,
  bootstrap,
  set,
  questionId,
  initial,
  onClose,
  onSaved,
  onReload,
}: {
  api: ApiClient
  bootstrap: Bootstrap
  set: SetDetail
  questionId: string
  initial: SetQuestion | null
  onClose: () => void
  onSaved: (question: SetQuestion) => void
  onReload: () => Promise<void>
}) {
  const brand = brandNames(bootstrap.instance).full
  const refresh = useRefreshSet(set.set.id)
  const questionFieldId = useId()
  const [loaded, setLoaded] = useState(() => loadedFrom(set, initial))
  const [draft, setDraftState] = useState(loaded.draft)
  const [savedId, setSavedId] = useState(initial?.id ?? null)
  const [removing, setRemoving] = useState(false)
  const [reloading, setReloading] = useState(false)
  const [listing, setListing] = useState(false)
  const passing = useRef(false)
  useEffect(() => {
    passing.current = false
  }, [questionId])
  const dirty = fingerprint(draft, loaded.hidden) !== fingerprint(loaded.draft, loaded.hidden)
  const missing = missingReason(draft, loaded.hidden)

  const save = useMutation({
    mutationFn: (draft: Draft): Promise<SetQuestion> => {
      const open = draft.asked.filter((id) => !loaded.hidden.has(id))
      const answers: Pick<CreateBody, 'expected_text' | 'per_persona'> = draft.perPerson
        ? { per_persona: Object.fromEntries(open.map((id) => [id, answerOf(draft, id)])) }
        : { expected_text: draft.shared }
      const sentPath = draft.path ? { kind: draft.path.kind, id: draft.path.id } : null
      if (!savedId) {
        const body: CreateBody = {
          question: draft.question,
          persona_ids: draft.asked,
          repeats: 1,
          trusted_path: sentPath,
          ...answers,
        }
        return unwrap(
          api.POST('/api/admin/brain-score/sets/{set_id}/questions', {
            params: { path: { set_id: set.set.id } },
            body,
          }),
        )
      }
      const unticked = loaded.draft.asked.filter((id) => !draft.asked.includes(id))
      const body: EditBody = {
        question: draft.question,
        persona_ids: draft.asked,
        ...(unticked.length > 0 ? { remove_persona_ids: unticked } : {}),
        versions: loaded.versions,
        ...answers,
        ...(pathKey(draft.path) !== pathKey(loaded.draft.path) ? { trusted_path: sentPath } : {}),
      }
      return unwrap(
        api.PATCH('/api/admin/brain-score/questions/{question_id}', {
          params: { path: { question_id: savedId } },
          body,
        }),
      )
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (question, sent) => {
      const next = loadedFrom(set, question)
      const perPerson = sent.perPerson || next.draft.perPerson
      const settled = { ...next, draft: { ...next.draft, perPerson } }
      const sentPrint = fingerprint(sent, loaded.hidden)
      setLoaded(settled)
      setDraftState((current) =>
        fingerprint(current, loaded.hidden) === sentPrint ? settled.draft : current,
      )
      setSavedId(question.id)
      refresh()
      if (question.id !== questionId) passing.current = true
      onSaved(question)
    },
  })

  const remove = useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/admin/brain-score/questions/{question_id}', {
          params: { path: { question_id: id } },
        }),
      ),
    meta: { success: 'Question removed.', errorShownInline: true },
    onSuccess: () => {
      setRemoving(false)
      refresh()
      passing.current = true
      onClose()
    },
  })

  const setDraft = (update: (prev: Draft) => Draft) => setDraftState(update)
  const toggle = (personaId: string) =>
    setDraft((prev) => {
      if (prev.asked.includes(personaId))
        return { ...prev, asked: prev.asked.filter((id) => id !== personaId) }
      const asked = set.personas
        .map((p) => p.id)
        .filter((id) => id === personaId || prev.asked.includes(id))
      const per =
        prev.perPerson && prev.per[personaId] === undefined
          ? { ...prev.per, [personaId]: prev.shared }
          : prev.per
      return { ...prev, asked, per }
    })

  const personaIds = set.personas.map((p) => p.id)
  const server = placeErrors(save.error, {
    question: [],
    expected_text: [],
    persona_ids: [],
    trusted_path: [],
    ...Object.fromEntries(personaIds.map((id) => [id, [] as string[]])),
  })
  const stale = staleOf(save.error)
  const leave = () => {
    passing.current = true
    onClose()
  }
  const submit = () => {
    if (!missing && !save.isPending) save.mutate(draft)
  }
  const reload = async () => {
    setReloading(true)
    try {
      await onReload()
    } finally {
      setReloading(false)
    }
  }
  const menu: OverflowMenuItem[] = savedId
    ? [{ label: 'Remove question', danger: true, onSelect: () => setRemoving(true) }]
    : []
  const questionError = server.at('question')

  return (
    <SidePanel
      open
      onOpenChange={(next) => !next && leave()}
      title={savedId ? 'Question' : 'New question'}
      dirty={dirty}
      lockEscape={removing || listing}
      bar={menu.length > 0 ? { menu } : undefined}
      footer={
        <div className="tw:flex tw:justify-end tw:gap-2">
          <Button variant="invisible" onClick={leave} disabled={save.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={save.isPending}
            disabledReason={missing}
            onClick={submit}
          >
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </div>
      }
    >
      <LeaveGuard dirty={dirty} allows={() => passing.current} />
      <div className="tw:flex tw:flex-col tw:gap-4">
        {stale ? (
          <Note
            tone="danger"
            role="alert"
            action={{ label: reloading ? 'Reloading…' : 'Reload', onClick: () => void reload() }}
          >
            {staleMessage(set, stale.personaId)}
          </Note>
        ) : (
          server.rest && (
            <Note tone="danger" role="alert">
              {server.rest}
            </Note>
          )
        )}
        <FormGroup state={questionError ? 'error' : 'default'}>
          <Label htmlFor={questionFieldId}>Question</Label>
          <Textarea
            id={questionFieldId}
            value={draft.question}
            maxLength={QUESTION_MAX}
            minRows={2}
            placeholder="Write it the way a person would ask."
            aria-describedby={questionError ? `${questionFieldId}-error` : undefined}
            onValueChange={(question) => setDraft((prev) => ({ ...prev, question }))}
          />
          {questionError && (
            <FormGroup.Error id={`${questionFieldId}-error`} role="alert">
              {questionError}
            </FormGroup.Error>
          )}
        </FormGroup>
        <ExpectedAnswers
          set={set}
          draft={draft}
          loaded={loaded}
          saved={savedId !== null}
          brand={brand}
          server={server}
          setDraft={setDraft}
        />
        <AskedAs
          personas={set.personas}
          draft={draft}
          hidden={loaded.hidden}
          brand={brand}
          error={server.at('persona_ids')}
          onToggle={toggle}
        />
        <PathPicker
          api={api}
          path={draft.path}
          error={server.at('trusted_path')}
          onChange={(path) => setDraft((prev) => ({ ...prev, path }))}
          onListed={setListing}
        />
      </div>
      <ConfirmAction
        open={removing}
        tone="danger"
        title="Remove this question?"
        body="Its past results stay in old runs."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={remove.isPending}
        error={remove.error ? humanError(remove.error) : undefined}
        onCancel={() => {
          remove.reset()
          setRemoving(false)
        }}
        onConfirm={() => savedId && remove.mutate(savedId)}
      />
    </SidePanel>
  )
}

export function QuestionPanel({
  api,
  bootstrap,
  set,
  questionId,
  onClose,
  onSaved,
}: QuestionPanelProps) {
  const queryClient = useQueryClient()
  const [held, setHeld] = useState<SetQuestion | null>(null)
  const [seed, setSeed] = useState(questionId)
  const [reloads, setReloads] = useState(0)
  if (questionId !== seed && questionId !== held?.id) {
    setSeed(questionId)
    setHeld(null)
  }
  const initial =
    questionId === 'new'
      ? null
      : held?.id === questionId
        ? held
        : (set.questions.find((q) => q.id === questionId) ?? null)
  if (questionId !== 'new' && !initial) {
    return (
      <SidePanel open onOpenChange={(next) => !next && onClose()} title="Question">
        <StateView state="not_found" message="This question is no longer in the set." />
      </SidePanel>
    )
  }
  return (
    <QuestionForm
      key={`${seed}:${reloads}`}
      api={api}
      bootstrap={bootstrap}
      set={set}
      questionId={questionId}
      initial={initial}
      onClose={onClose}
      onSaved={(question) => {
        setHeld(question)
        if (question.id !== questionId) onSaved(question.id)
      }}
      onReload={async () => {
        await queryClient.invalidateQueries({ queryKey: brainScoreKeys.set(set.set.id) })
        setHeld(null)
        setReloads((n) => n + 1)
      }}
    />
  )
}
