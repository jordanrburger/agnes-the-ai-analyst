import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { ApiClient } from '../../api/client'
import { localTimeZone } from '../../patterns/moment'
import { toast } from '../../patterns/toast'
import { BUILDER_BRIEF_KEY } from '../agents-list/builderBrief'
import {
  attachedBlock,
  fileFromText,
  imageBlock,
  imageUploadName,
  judgeFile,
  judgeText,
  longTextToFile,
  oneAtATime,
  splitLongPaste,
  visibleText,
  type ChatAttachment,
} from './attachments'
import { createBuilderEngine, EngineError, isBusy } from './builderEngine'
import {
  actOnTurnCard,
  clipMsg,
  EMPTY_CARD,
  fileTurnChangedNothing,
  handEditNote,
  MAX_MSG_CHARS,
  mergePatch,
  OPENING_DIRECTIVE,
  ownWords,
  parsePatch,
  PATCH_KEYS,
  patchFields,
  readerProse,
  recordFileTurn,
  retirePreviousUndo,
  settleTurnCard,
  trimHistory,
  type AgentPatch,
  type CardAct,
  type Opening,
  type PatchFields,
  type PatchKey,
  type TurnCard,
} from './conversation'
import {
  builderConversation,
  createTemplateSchedule,
  engineDeps,
  engineReply,
  pluginCandidates,
  startTurn,
  TurnError,
  uploadImage,
  type TurnHandle,
} from './conversationApi'
import type { MarketplaceItem } from './ingredients'
import { ingredientsApi } from './ingredientsApi'
import { agentPayload, NEW_AGENT_ID, type BuilderAgent, type PageContext } from './model'

export interface ConversationRow {
  role: 'user' | 'assistant'
  text: string
  note?: string
}

export interface TemplateSchedule {
  name: string
  cadence: string
  words: string
  prompt: string
  keep: boolean
}

export interface BuildConversationInput {
  api: ApiClient
  agent: BuilderAgent
  isNew: boolean
  readOnly: boolean
  context: PageContext
  templateId?: string
  save: () => Promise<BuilderAgent | null>
  apply: (writes: AgentPatch) => void
}

interface EngineSend {
  text: string
  file: ChatAttachment | null
  shown: string
}

interface Turn {
  seq: number
  file: string | null
  origin: PatchFields | null
  sent: PatchFields | null
  answered: boolean
  proposed: boolean
}

const FRESH_TURN: Turn = {
  seq: 0,
  file: null,
  origin: null,
  sent: null,
  answered: false,
  proposed: false,
}

export function takeBuilderBrief(): string {
  try {
    const brief = sessionStorage.getItem(BUILDER_BRIEF_KEY) ?? ''
    sessionStorage.removeItem(BUILDER_BRIEF_KEY)
    return brief
  } catch {
    return ''
  }
}

export function shouldFallBack(error: unknown): boolean {
  if (!(error instanceof EngineError)) return false
  if ([401, 403, 429, 503].includes(error.status)) return true
  return error.status === 400 && /profile/.test(error.kind)
}

function focusedField(): PatchKey | null {
  const field = document.activeElement?.closest('[data-ag-field]')?.getAttribute('data-ag-field')
  return PATCH_KEYS.find((key) => key === field) ?? null
}

export function flashFields(keys: readonly PatchKey[]) {
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
  for (const key of keys)
    document
      .querySelector(`[data-ag-field="${key}"]`)
      ?.animate(
        [{ backgroundColor: 'var(--ds-state-selected-bg)' }, { backgroundColor: 'transparent' }],
        { duration: 1400, easing: 'ease-out' },
      )
}

function openingFor(name: string, isNew: boolean, templateName: string | null): Opening {
  if (!isNew) return { kind: 'edit', name }
  if (templateName !== null) return { kind: 'template', name: templateName }
  return { kind: 'new' }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const errorText = (failure: unknown): string =>
  failure instanceof Error ? failure.message : String(failure)

export function useBuildConversation(input: BuildConversationInput) {
  const { api, agent, isNew, readOnly, context, templateId, save, apply } = input
  const prefill = templateId ? context.template_prefill : null
  const [opening, setOpening] = useState<Opening>(() =>
    openingFor(agent.name, isNew, prefill?.fields ? (prefill.fields.name ?? '') : null),
  )
  const [rows, setRows] = useState<ConversationRow[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [prefilled, setPrefilled] = useState('')
  const [file, setFile] = useState<ChatAttachment | null>(null)
  const [card, setCard] = useState<TurnCard>(EMPTY_CARD)
  const [kept, setKept] = useState<PatchKey[]>([])
  const [engineName, setEngineName] = useState<string | null>(null)
  const [noModel, setNoModel] = useState(false)
  const [engineTransport, setEngineTransport] = useState(true)
  const [fallbackShown, setFallbackShown] = useState(false)
  const [templateSchedule, setTemplateSchedule] = useState<TemplateSchedule | null>(() => {
    const suggested = prefill?.fields?.suggested_schedule
    if (!suggested?.cadence) return null
    return {
      name: (prefill?.fields?.name || 'Scheduled run').slice(0, 64),
      cadence: suggested.cadence,
      words: `${suggested.text || suggested.cadence} (your time)`,
      prompt: suggested.prompt,
      keep: true,
    }
  })

  const marketplace = useQuery({
    queryKey: ['agent-builder', 'marketplace'],
    queryFn: () => ingredientsApi(api).marketplace(),
  })
  const plugins: MarketplaceItem[] = marketplace.data?.items ?? []

  const latest = useRef({ rows, file, card, noModel, engineTransport, plugins, kept })
  latest.current = { rows, file, card, noModel, engineTransport, plugins, kept }
  const agentRef = useRef(agent)
  agentRef.current = agent
  const epoch = useRef(0)
  const turn = useRef<Turn>(FRESH_TURN)
  const lastSent = useRef<PatchFields | null>(null)
  const held = useRef(new Set<PatchKey>())
  const resumed = useRef(false)
  const lastEngineSend = useRef<EngineSend | null>(null)
  const sending = useRef(false)
  const sendGen = useRef(0)
  const patchQueue = useRef<Promise<void>>(Promise.resolve())
  const fileReadGen = useRef(0)
  const oneShot = useRef<TurnHandle | null>(null)
  const busyRef = useRef(false)
  const setBusyNow = (value: boolean) => {
    busyRef.current = value
    setBusy(value)
  }

  const candidates = () => pluginCandidates(latest.current.plugins)
  const payload = (a: BuilderAgent) => ({ ...agentPayload(a, { creating: false }) })

  const handlers = useRef({
    reply: (_raw: string): Promise<string | null> => Promise.resolve(null),
    proposal: (_patch: Record<string, unknown>) => {},
    refused: () => {},
  })

  const [engine] = useState(() =>
    createBuilderEngine(engineDeps(api), {
      label: 'agent-builder',
      noun: 'The assistant',
      resolveLabel: 'Preparing the assistant…',
      resolveSlug: () => '',
      sessionKey: () => agentRef.current.id,
      sessionExtras: () => {
        const a = agentRef.current
        return {
          profile: 'agent-builder',
          title: `Agent builder · ${a.name || 'New agent'}`,
          profile_context: {
            agent_id: a.id,
            config: payload(a),
            plugin_candidates: candidates(),
          },
        }
      },
      onAssistant: (raw) => {
        turn.current.answered = true
        return handlers.current.reply(raw)
      },
      onToolCall: (frame) => {
        if (!/agent_builder_propose$/i.test(frame.tool)) return
        const proposal = frame.args.patch
        if (isRecord(proposal)) handlers.current.proposal(proposal)
      },
      onRefused: () => handlers.current.refused(),
      onHandBack: () => {},
    }),
  )
  const engineState = useSyncExternalStore(engine.subscribe, engine.getState)

  useEffect(() => () => engine.reset(), [engine])

  const merge = (rawPatch: unknown, sent: PatchFields): { applied: boolean; kept: PatchKey[] } => {
    const a = agentRef.current
    const patch = parsePatch(rawPatch)
    if (!PATCH_KEYS.some((key) => patch[key] !== undefined))
      return { applied: false, kept: latest.current.kept }
    const result = mergePatch({
      current: patchFields(a),
      patch,
      sent,
      bound: !!a.prompt_binding,
      focused: focusedField(),
      held: held.current,
      file: turn.current.file,
      origin: turn.current.origin,
    })
    for (const key of result.released) held.current.delete(key)
    Object.assign(sent, result.sent)
    setKept(result.kept)
    const written = PATCH_KEYS.filter((key) => result.writes[key] !== undefined)
    if (written.length) {
      apply(result.writes)
      agentRef.current = { ...a, ...result.writes }
      flashFields(written)
    }
    const fileName = turn.current.file
    if (fileName) {
      const after = patchFields(agentRef.current)
      const seq = turn.current.seq
      setCard((prev) => recordFileTurn(prev, seq, fileName, after, result.before, result.offered))
    }
    return { applied: written.length > 0, kept: result.kept }
  }

  const noteFileTurn = (keptNow: readonly PatchKey[]) => {
    const fileName = turn.current.file
    const seq = turn.current.seq
    if (fileName) setCard((prev) => fileTurnChangedNothing(prev, seq, fileName, keptNow))
  }

  const handBack = (text: string) =>
    setDraft((typed) => (typed.trim() ? `${text}\n\n${typed}` : text))

  const popOptimistic = () =>
    setRows((prev) => (prev.at(-1)?.role === 'user' ? prev.slice(0, -1) : prev))

  handlers.current = {
    reply: (raw) => {
      const own = epoch.current
      return patchQueue.current.then(async () => {
        if (own !== epoch.current) return null
        const a = agentRef.current
        const sent = turn.current.sent ?? (turn.current.sent = patchFields(a))
        const seq = turn.current.seq
        try {
          const body = await engineReply(api, a.id, {
            text: raw,
            config: payload(a),
            plugin_candidates: candidates(),
          })
          if (own !== epoch.current) return null
          setEngineName(body.engine || null)
          setCard((prev) => retirePreviousUndo(prev, seq))
          const shown = clipMsg(body.reply || '')
          setRows((prev) => trimHistory([...prev, { role: 'assistant', text: shown }]))
          setBusyNow(false)
          noteFileTurn(merge(body.patch, sent).kept)
          lastSent.current = { ...sent }
          turn.current.sent = null
          return shown
        } catch {
          if (own !== epoch.current) return null
          const shown = clipMsg(raw)
          setRows((prev) => [
            ...prev,
            {
              role: 'assistant',
              text: shown,
              note: 'The configuration could not be read from this reply.',
            },
          ])
          setBusyNow(false)
          return shown
        }
      })
    },
    proposal: (rawPatch) => {
      const own = epoch.current
      patchQueue.current = patchQueue.current
        .then(async () => {
          if (own !== epoch.current) return
          const a = agentRef.current
          const sent = turn.current.sent ?? (turn.current.sent = patchFields(a))
          const body = await engineReply(api, a.id, {
            text: '',
            patch: rawPatch,
            config: payload(a),
            plugin_candidates: candidates(),
          })
          if (own !== epoch.current) return
          setEngineName(body.engine || null)
          if (merge(body.patch, sent).applied) turn.current.proposed = true
        })
        .catch(() => {})
    },
    refused: () => {
      const back = lastEngineSend.current
      lastEngineSend.current = null
      if (!back) return
      setRows((prev) => {
        const last = prev.at(-1)
        return last?.role === 'user' && last.text === back.shown ? prev.slice(0, -1) : prev
      })
      if (back.text) handBack(back.text)
      if (back.file) setFile((current) => current ?? back.file)
      turn.current.answered = true
    },
  }

  useEffect(() => {
    if (!busyRef.current || sending.current || !engineTransport) return
    if (isBusy(engineState) || engineState.question || engineState.approval) return
    setBusyNow(false)
    if (engineState.err) setErr(engineState.err)
    else if (!turn.current.answered)
      setErr(
        `That turn ended without an answer — the assistant stopped before it replied. ${
          turn.current.proposed
            ? 'What it proposed is in the configuration, unsaved — keep it, or try again.'
            : 'Nothing was changed; try again.'
        }`,
      )
  }, [engineState, engineTransport])

  useEffect(() => {
    setCard((prev) => {
      const settled = settleTurnCard(prev, patchFields(agent))
      return settled.undo === prev.undo && settled.offer === prev.offer ? prev : settled
    })
  }, [agent])

  const restoredFor = useRef<string | null>(null)
  useEffect(() => {
    if (isNew || readOnly || !engineTransport || restoredFor.current === agent.id) return
    restoredFor.current = agent.id
    const own = epoch.current
    const restorable = () =>
      own === epoch.current &&
      !busyRef.current &&
      !engine.getState().session &&
      latest.current.rows.length === 0
    builderConversation(api, agent.id)
      .then((found) => {
        if (!found || !restorable()) return
        const restored = found.messages.flatMap((message): ConversationRow[] => {
          if (message.role !== 'user' && message.role !== 'assistant') return []
          const text =
            message.role === 'user' ? ownWords(message.content) : readerProse(message.content)
          return text ? [{ role: message.role, text }] : []
        })
        if (!restored.length) return
        setRows(restored)
        resumed.current = true
        engine.adopt({ id: found.sessionId })
      })
      .catch(() => {})
  }, [api, agent.id, isNew, readOnly, engineTransport, engine])

  const previousId = useRef(agent.id)
  useEffect(() => {
    const was = previousId.current
    previousId.current = agent.id
    if (was === agent.id) return
    if (was === NEW_AGENT_ID) {
      restoredFor.current = agent.id
      setPrefilled('')
      const schedule = templateSchedule
      setTemplateSchedule(null)
      if (schedule?.keep && agent.slug)
        createTemplateSchedule(api, agent.slug, {
          name: schedule.name,
          cadence: schedule.cadence,
          prompt: schedule.prompt,
          timezone: localTimeZone(),
        }).catch((failure: unknown) =>
          toast.error(
            `Saved, but the suggested schedule could not be added: ${errorText(failure)}`,
          ),
        )
      return
    }
    epoch.current += 1
    oneShot.current?.stop()
    engine.reset()
    setRows([])
    setBusyNow(false)
    setErr(null)
    setDraft('')
    setFile(null)
    setCard(EMPTY_CARD)
    setKept([])
    setEngineTransport(true)
    setFallbackShown(false)
    setOpening(openingFor(agent.name, false, null))
    fileReadGen.current += 1
    sending.current = false
    sendGen.current += 1
    turn.current = FRESH_TURN
    lastSent.current = null
    held.current = new Set()
    resumed.current = false
    patchQueue.current = Promise.resolve()
    restoredFor.current = null
  }, [agent.id, agent.name, agent.slug, api, engine, templateSchedule])

  const sendOneShot = (text: string, sentFile: ChatAttachment | null) => {
    const a = agentRef.current
    const own = epoch.current
    const history = latest.current.rows
    setRows((prev) => [...prev, { role: 'user', text: visibleText(text, sentFile) }])
    setBusyNow(true)
    setErr(null)
    const sent = patchFields(a)
    const seq = turn.current.seq
    const handle = startTurn(api, a.id, {
      message: text,
      history,
      apply: false,
      config: payload(a),
      plugin_candidates: candidates(),
      attachments:
        sentFile?.kind === 'text'
          ? [{ name: sentFile.name, text: sentFile.text, total_chars: sentFile.totalChars }]
          : [],
    })
    oneShot.current = handle
    handle.promise
      .then((body) => {
        if (own !== epoch.current) return
        setRows((prev) =>
          trimHistory([...prev, { role: 'assistant', text: clipMsg(body.reply || '') }]),
        )
        setEngineName(body.engine || null)
        setCard((prev) => retirePreviousUndo(prev, seq))
        noteFileTurn(merge(body.patch, sent).kept)
        setBusyNow(false)
      })
      .catch((failure: unknown) => {
        if (own !== epoch.current) return
        const kind = failure instanceof TurnError ? failure.kind : ''
        const latched = kind === 'llm_unavailable'
        if (latched) setNoModel(true)
        setBusyNow(false)
        setErr(kind === 'stopped' ? null : errorText(failure))
        if (text) handBack(text)
        if (text || sentFile) popOptimistic()
        if (sentFile && !latched) setFile(sentFile)
      })
      .finally(() => {
        if (oneShot.current === handle) oneShot.current = null
      })
  }

  const sendEngine = (text: string, sentFile: ChatAttachment | null) => {
    const a = agentRef.current
    const own = epoch.current
    const relay = handEditNote(patchFields(a), lastSent.current, resumed.current)
    for (const key of relay.held) held.current.add(key)
    const directive =
      !latest.current.rows.some((row) => row.role === 'user') && !sentFile ? OPENING_DIRECTIVE : ''
    const shown = visibleText(text, sentFile)
    lastEngineSend.current = { text, file: sentFile, shown }
    setRows((prev) => [...prev, { role: 'user', text: shown }])
    setBusyNow(true)
    setErr(null)
    turn.current = { ...turn.current, answered: false, proposed: false, sent: patchFields(a) }
    if (!lastSent.current) lastSent.current = patchFields(a)
    const gen = ++sendGen.current
    sending.current = true
    const message =
      sentFile?.kind === 'image'
        ? engine
            .connect()
            .then(() => {
              const session = engine.getState().session
              if (!session) throw new Error('The conversation could not be opened for the image.')
              return uploadImage(api, session.id, sentFile.file, sentFile.name)
            })
            .then((upload) => {
              if (own !== epoch.current) throw new EngineError('cancelled', 'cancelled')
              if (upload.warning) toast.info(upload.warning, { timeout: 9000 })
              return shown + imageBlock(upload.path) + relay.note + directive
            })
        : Promise.resolve(
            shown +
              (sentFile?.kind === 'text' ? attachedBlock(sentFile) : '') +
              relay.note +
              directive,
          )
    message
      .then((body) => engine.send(body))
      .then(() => {
        if (gen === sendGen.current) sending.current = false
      })
      .catch((failure: unknown) => {
        if (gen === sendGen.current) sending.current = false
        if (own !== epoch.current) return
        if (failure instanceof EngineError && failure.kind === 'cancelled') return
        setBusyNow(false)
        popOptimistic()
        if (shouldFallBack(failure)) {
          setEngineTransport(false)
          setFallbackShown(true)
          if (sentFile?.kind === 'image') {
            toast.error(
              'The assistant cannot run as a chat here, so the screenshot was not sent — say in words what it shows.',
              { timeout: 9000 },
            )
            if (text) handBack(text)
            return
          }
          sendOneShot(text, sentFile)
          return
        }
        const stopped = failure instanceof EngineError && failure.kind === 'stopped'
        setErr(stopped ? null : errorText(failure))
        if (text) handBack(text)
        if (sentFile) setFile(sentFile)
      })
  }

  const dispatch = (text: string, sentFile: ChatAttachment | null) => {
    if (latest.current.engineTransport) sendEngine(text, sentFile)
    else sendOneShot(text, sentFile)
  }

  const send = (raw: string): boolean => {
    if (busyRef.current) return false
    let text = raw
    let sentFile = latest.current.file
    if (text.length > MAX_MSG_CHARS) {
      const converted = longTextToFile(text, !!sentFile)
      if (!converted.ok) {
        toast.error(converted.message, { timeout: 9000 })
        return false
      }
      toast.info(converted.notice, { timeout: 6000 })
      sentFile = converted.file
      text = ''
    }
    if (!text && !sentFile) return false
    if (sentFile?.kind === 'image' && !latest.current.engineTransport) {
      toast.error(
        'The assistant is not running as a chat any more, so a screenshot cannot be sent — remove it and say in words what it shows.',
        { timeout: 9000 },
      )
      return false
    }
    setFile(null)
    setDraft('')
    turn.current = {
      ...turn.current,
      seq: turn.current.seq + 1,
      file: sentFile?.kind === 'text' ? sentFile.name : null,
      origin: patchFields(agentRef.current),
    }
    setCard((prev) => ({ ...prev, note: null }))
    setKept([])
    if (agentRef.current.id === NEW_AGENT_ID) {
      const own = epoch.current
      setBusyNow(true)
      setRows((prev) => [...prev, { role: 'user', text: visibleText(text, sentFile) }])
      void save().then((saved) => {
        popOptimistic()
        setBusyNow(false)
        if (own !== epoch.current) return
        if (!saved) {
          if (text) handBack(text)
          if (sentFile) setFile(sentFile)
          return
        }
        agentRef.current = { ...agentRef.current, id: saved.id, slug: saved.slug }
        dispatch(text, sentFile)
      })
      return true
    }
    dispatch(text, sentFile)
    return true
  }

  const stop = () => {
    if (latest.current.engineTransport) {
      turn.current.answered = true
      engine.cancel()
      return
    }
    oneShot.current?.stop()
  }

  const takeFile = (picked: File, others: readonly string[] = []): boolean => {
    const verdict = judgeFile(picked, {
      busy: busyRef.current,
      noModel: latest.current.noModel,
      engine: latest.current.engineTransport,
    })
    if (verdict.take === false) {
      toast(verdict.message, verdict.tone, { timeout: verdict.tone === 'info' ? 4000 : 9000 })
      return false
    }
    const gen = ++fileReadGen.current
    if (verdict.take === 'image') {
      setFile({
        kind: 'image',
        name: imageUploadName(picked, Date.now()),
        file: picked,
        size: picked.size,
      })
      return true
    }
    const own = epoch.current
    picked
      .text()
      .then((content) => {
        if (own !== epoch.current || gen !== fileReadGen.current) return
        const problem = judgeText(content)
        if (problem) {
          toast.error(problem, { timeout: 9000 })
          return
        }
        setFile(fileFromText(picked.name, content))
        const note = oneAtATime(picked.name, others)
        if (note) toast.info(note, { timeout: 9000 })
      })
      .catch(() => toast.error('Could not read that file.'))
    return true
  }

  const removeFile = () => {
    fileReadGen.current += 1
    setFile(null)
  }

  const pasteText = (value: string, start: number, end: number, pasted: string): string | null => {
    if (busyRef.current || latest.current.noModel) return null
    const split = splitLongPaste(value, start, end, pasted)
    if (!split) return null
    const converted = longTextToFile(split.notes, !!latest.current.file)
    if (!converted.ok) {
      toast.error(converted.message, { timeout: 9000 })
      return value
    }
    toast.info(converted.notice, { timeout: 6000 })
    setFile(converted.file)
    return split.keep
  }

  const act = (action: CardAct) => {
    const outcome = actOnTurnCard(latest.current.card, action, patchFields(agentRef.current))
    setCard(outcome.card)
    const writes = outcome.writes
    if (!writes) return
    apply(writes)
    agentRef.current = { ...agentRef.current, ...writes }
    flashFields(PATCH_KEYS.filter((key) => writes[key] !== undefined))
  }

  const sendRef = useRef(send)
  sendRef.current = send
  const briefTaken = useRef(false)
  useEffect(() => {
    if (briefTaken.current || !isNew || templateId) return
    briefTaken.current = true
    const brief = takeBuilderBrief()
    if (!brief) return
    if (!latest.current.noModel && sendRef.current(brief)) {
      setOpening({ kind: 'brief', sent: true })
      return
    }
    setOpening({ kind: 'brief', sent: false })
    setDraft(brief)
    setPrefilled(brief)
  }, [isNew, templateId])

  return {
    opening,
    rows,
    busy,
    err,
    draft,
    setDraft,
    prefilled,
    file,
    card,
    kept,
    engineName,
    noModel,
    engineTransport,
    fallbackShown,
    engine: engineState,
    templateSchedule,
    keepTemplateSchedule: (keep: boolean) =>
      setTemplateSchedule((current) => (current ? { ...current, keep } : current)),
    send,
    stop,
    takeFile,
    removeFile,
    pasteText,
    act,
    answer: (requestId: string, answers: Record<string, string> | null) =>
      engine.answerQuestion(requestId, answers),
    decide: (requestId: string, decision: 'allow' | 'deny') =>
      engine.decideApproval(requestId, decision),
    nameOf: (key: PatchKey, id: string) => itemName(key, id, context, plugins),
  }
}

function itemName(
  key: PatchKey,
  id: string,
  context: PageContext,
  plugins: readonly MarketplaceItem[],
): string {
  const pool =
    key === 'knowledge'
      ? context.knowledge.map((source) => ({ id: source.id, name: source.name }))
      : plugins.map((plugin) => ({ id: plugin.id, name: plugin.name }))
  return pool.find((entry) => entry.id === id)?.name || id
}

export type BuildConversation = ReturnType<typeof useBuildConversation>
