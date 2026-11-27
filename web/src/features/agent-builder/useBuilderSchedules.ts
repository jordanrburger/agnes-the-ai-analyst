import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import type { ApiClient } from '../../api/client'
import { localTimeZone } from '../../patterns'
import { toast } from '../../patterns/toast'
import { followRun, runOutcomeMessage } from '../agent-schedules/runs'
import { syncAgentsBadge } from '../agents-list/pendingAcks'
import {
  askedQuestion,
  blankDraft,
  builderSchedulesApi,
  changedFields,
  createBody,
  draftFrom,
  draftProblem,
  isUntouched,
  runNowFailure,
  scheduleErrorMessage,
  schedulesFailure,
  skillKey,
  skillPromptFor,
  withCadence,
  withOutcome,
  type AgentSchedule,
  type AgentSchedules,
  type ScheduleDraft,
} from './schedules'
import type { Cadence } from '../../patterns/cadence'

export interface ScheduleDeepLink {
  schedule?: string
  newSchedule?: boolean
  focus?: string
}

export interface BuilderSchedulesInput {
  api: ApiClient
  agentId: string
  slug: string | null
  enabled: boolean
  link: ScheduleDeepLink
}

const RUN_POLL = { firstDelayMs: 3000, delayMs: 3000, maxTries: 200 }
const FOCUS_RETRIES_MS = [400, 1200]
const NO_ROWS: AgentSchedule[] = []
const SKILLS_KEY = ['agent-builder', 'skills'] as const

const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

export function focusField(target: () => HTMLElement | null, scrollTo?: () => HTMLElement | null) {
  const go = () => {
    const field = target()
    if (!field) return
    const anchor = scrollTo?.() ?? field
    anchor.scrollIntoView({ block: 'center', behavior: reducedMotion() ? 'auto' : 'smooth' })
    field.focus({ preventScroll: true })
  }
  requestAnimationFrame(go)
  for (const ms of FOCUS_RETRIES_MS)
    window.setTimeout(() => {
      const active = document.activeElement
      if (!active || active === document.body || active === target()) go()
    }, ms)
}

type FormField = 'name' | 'prompt'

interface FormRefs {
  nameRef: RefObject<HTMLInputElement | null>
  promptRef: RefObject<HTMLTextAreaElement | null>
  formRef: RefObject<HTMLDivElement | null>
}

function focusScheduleForm({ nameRef, promptRef, formRef }: FormRefs, field: FormField) {
  focusField(
    () => (field === 'prompt' ? promptRef.current : nameRef.current),
    () => (field === 'prompt' ? promptRef.current : formRef.current),
  )
}

export function useBuilderSchedules({ api, agentId, slug, enabled, link }: BuilderSchedulesInput) {
  const client = useMemo(() => builderSchedulesApi(api), [api])
  const queryClient = useQueryClient()
  const key = useMemo(() => ['agent-builder', 'schedules', agentId, slug] as const, [agentId, slug])
  const list = useQuery({
    queryKey: key,
    queryFn: () => client.list(slug ?? ''),
    enabled: enabled && !!slug,
    retry: false,
  })
  const skills = useQuery({
    queryKey: SKILLS_KEY,
    queryFn: () => client.skills().catch(() => []),
    enabled,
    staleTime: Infinity,
  })

  const runsAvailable = list.data?.runs_available
  const zoneForNew = () => (runsAvailable === true ? localTimeZone() : '')
  const [draft, setDraft] = useState<ScheduleDraft>(() => blankDraft('', new Date()))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [switching, setSwitching] = useState<readonly string[]>([])
  const [running, setRunning] = useState<readonly string[]>([])
  const [deleting, setDeleting] = useState<AgentSchedule | null>(null)
  const nameRef = useRef<HTMLInputElement>(null)
  const promptRef = useRef<HTMLTextAreaElement>(null)
  const formRef = useRef<HTMLDivElement>(null)
  const refs = useMemo(() => ({ nameRef, promptRef, formRef }), [])
  const linked = useRef(false)
  const alive = useRef(true)
  const generation = useRef(0)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  useEffect(() => {
    generation.current += 1
  }, [key])

  useEffect(() => {
    if (runsAvailable !== true) return
    setDraft((current) =>
      isUntouched(current) ? blankDraft(localTimeZone(), new Date()) : current,
    )
  }, [runsAvailable])

  const rows = enabled ? (list.data?.data ?? null) : NO_ROWS
  const setRows = (update: (rows: AgentSchedule[]) => AgentSchedule[]) =>
    queryClient.setQueryData<AgentSchedules>(key, (current) =>
      current ? { ...current, data: update(current.data) } : current,
    )

  const focusForm = (field: FormField = 'name') => focusScheduleForm(refs, field)

  useEffect(() => {
    if (linked.current || !rows) return
    linked.current = true
    const field = link.focus === 'prompt' ? 'prompt' : 'name'
    const target = link.schedule ? rows.find((row) => row.id === link.schedule) : undefined
    if (target) {
      setDraft(draftFrom(target, new Date()))
      focusScheduleForm(refs, field)
    } else if (link.newSchedule) focusScheduleForm(refs, field)
  }, [rows, link.focus, link.schedule, link.newSchedule, refs])

  const reset = () => {
    setDraft(blankDraft(zoneForNew(), new Date()))
    setError(null)
  }

  const startEdit = (row: AgentSchedule) => {
    setDraft(draftFrom(row, new Date()))
    setError(null)
    focusForm()
  }

  const pickSkill = (keyValue: string) => {
    const skill = skills.data?.find((entry) => skillKey(entry) === keyValue)
    setDraft((current) => ({
      ...current,
      skill: keyValue,
      ...(skill ? { prompt: skillPromptFor(skill) } : {}),
    }))
  }

  const setCadence = (cadence: Cadence) =>
    setDraft((current) => withCadence(current, cadence, new Date()))

  const save = () => {
    if (!slug || busy) return
    const problem = draftProblem(draft)
    if (problem) {
      setError(problem)
      return
    }
    const original = draft.editing ? rows?.find((row) => row.id === draft.editing) : undefined
    if (draft.editing && !original) return
    const body = original ? changedFields(draft, original) : null
    if (original && body && !Object.keys(body).length) {
      reset()
      return
    }
    const gen = generation.current
    setBusy(true)
    setError(null)
    const request = original
      ? client.update(slug, original.id, body ?? {}).then((updated) => {
          if (gen !== generation.current) return
          setRows((current) =>
            current.map((row) => (row.id === original.id ? withOutcome(updated, row) : row)),
          )
          toast.success('Schedule saved.')
        })
      : client.create(slug, createBody(draft)).then(() => {
          if (gen !== generation.current) return
          return list.refetch()
        })
    request
      .then(() => {
        if (gen === generation.current) reset()
      })
      .catch((failure: unknown) => {
        if (gen === generation.current) setError(scheduleErrorMessage(failure))
      })
      .finally(() => setBusy(false))
  }

  const toggle = (row: AgentSchedule) => {
    if (!slug) return
    const gen = generation.current
    setSwitching((now) => [...now, row.id])
    client
      .update(slug, row.id, { enabled: !row.enabled })
      .then((updated) => {
        if (gen !== generation.current) return
        setRows((current) => current.map((r) => (r.id === row.id ? withOutcome(updated, r) : r)))
      })
      .catch((failure: unknown) =>
        toast.error(`Could not update the schedule: ${scheduleErrorMessage(failure)}`),
      )
      .finally(() => setSwitching((now) => now.filter((id) => id !== row.id)))
  }

  const remove = () => {
    const row = deleting
    if (!slug || !row) return
    const gen = generation.current
    setBusy(true)
    client
      .remove(slug, row.id)
      .then(() => {
        if (gen !== generation.current) return
        setRows((current) => current.filter((r) => r.id !== row.id))
        if (draft.editing === row.id) reset()
      })
      .catch((failure: unknown) =>
        toast.error(`Could not delete the schedule: ${scheduleErrorMessage(failure)}`),
      )
      .finally(() => {
        setBusy(false)
        setDeleting(null)
      })
  }

  const runNow = (row: AgentSchedule) => {
    if (!slug) return
    const gen = generation.current
    setRunning((now) => [...now, row.id])
    const done = () => setRunning((now) => now.filter((id) => id !== row.id))
    client
      .runNow(slug, row.id)
      .then(async (started) => {
        if (!started.run_id) {
          toast.error(`Couldn’t start ${row.name} — try again.`)
          return
        }
        const runId = started.run_id
        const finished = await followRun(() => client.run(slug, runId), {
          ...RUN_POLL,
          isCancelled: () => !alive.current || gen !== generation.current,
        })
        if (!finished) return
        const outcome = runOutcomeMessage(row.name, finished)
        toast(outcome.text, outcome.kind)
        void list.refetch()
        void client
          .attentionCount()
          .then((count) => {
            if (count !== null) syncAgentsBadge(count)
          })
          .catch(() => undefined)
      })
      .catch((failure: unknown) => {
        const outcome = runNowFailure(failure, row.name)
        toast(outcome.text, outcome.kind)
      })
      .finally(done)
  }

  const editingRow = draft.editing ? rows?.find((row) => row.id === draft.editing) : undefined

  return {
    rows,
    runsAvailable: runsAvailable !== false,
    failure: schedulesFailure(list.error),
    skills: skills.data ?? null,
    draft,
    editedName: editingRow?.name ?? '',
    asked: askedQuestion(editingRow),
    busy,
    error,
    switching,
    running,
    deleting,
    nameRef,
    promptRef,
    formRef,
    zone: draft.timezone || localTimeZone(),
    setDraft,
    setCadence,
    pickSkill,
    save,
    reset,
    startEdit,
    toggle,
    askDelete: setDeleting,
    remove,
    runNow,
  }
}

export type BuilderSchedules = ReturnType<typeof useBuilderSchedules>
