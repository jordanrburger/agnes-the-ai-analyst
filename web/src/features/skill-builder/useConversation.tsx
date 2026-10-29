import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import {
  PATCH_FIELDS,
  TURN_TIMEOUT_MS,
  attachTranscriptLine,
  chatFileFrom,
  clipMsg,
  fieldWords,
  mergePatch,
  patchFrom,
  patchNote,
  readable,
  trimHistory,
  turnFailure,
  type ChatFile,
  type Offer,
  type PatchField,
  type Row,
  type TurnFailure,
  type Undo,
} from './conversation'
import { MD_EXT_RE, isBlank, type Draft } from './model'
import { SKILL_ZIP_HINT } from './problems'
import { TYPES, type BuilderType } from './types'
import type { SkillBuilder } from './useSkillBuilder'

type PerType<T> = Record<BuilderType, T>

const perType = <T,>(value: () => T): PerType<T> => ({
  skill: value(),
  plugin: value(),
  agent: value(),
})

const fieldsOf = (draft: Draft): Record<PatchField, string> => ({
  name: draft.name,
  description: draft.description,
  category: draft.category,
  body: draft.body,
})

export function resumedMessage(type: BuilderType): string {
  return `Picking up your ${TYPES[type].label.toLowerCase()} draft — it is on the right. Tell me what to change, or keep editing it by hand.`
}

export function useConversation(builder: SkillBuilder) {
  const { client, type, latest, epoch, builderLlmReady } = builder
  const [rows, setRows] = useState<PerType<Row[]>>(() => perType(() => []))
  const [files, setFiles] = useState<PerType<ChatFile | null>>(() => perType(() => null))
  const [trimmed, setTrimmed] = useState<PerType<boolean>>(() => perType(() => false))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [composer, setComposer] = useState('')
  const [offer, setOffer] = useState<Offer | null>(null)
  const [undo, setUndo] = useState<Undo | null>(null)
  const [strip, setStrip] = useState<string | null>(null)
  const [diffOpen, setDiffOpen] = useState(false)
  const [peekOpen, setPeekOpen] = useState(false)
  const [engine, setEngine] = useState<string | null>(null)
  const [llmUnavailable, setLlmUnavailable] = useState(false)
  const opened = useRef(new Set<BuilderType>())
  const inflight = useRef<{ controller: AbortController; stopped: boolean } | null>(null)
  const state = useRef({ rows, files, offer, undo })
  state.current = { rows, files, offer, undo }
  const noModel = llmUnavailable || (builder.guardrailsLoaded && !builderLlmReady)

  const transcript = type ? rows[type] : []
  const pending = type ? files[type] : null
  const authorSpoke = transcript.some((row) => row.role === 'user')
  const blank = builder.blank

  function withdraw(keys: readonly PatchField[], keepUndo = false) {
    const { offer: open, undo: back } = state.current
    if (!keepUndo && back && keys.some((key) => back.names.includes(key))) setUndo(null)
    if (!open || !keys.some((key) => open.names.includes(key))) return
    setOffer(null)
    state.current.offer = null
    setStrip(
      `Withdrew the offer on ${fieldWords(open.names)} — ${open.names.length > 1 ? 'they have' : 'it has'} changed since.`,
    )
  }

  function writeOwn(next: Draft, fields: readonly PatchField[]) {
    own.current = true
    builder.writeFields(next, fields)
  }

  function clearPanelUpload(draft: Draft, fileName: string | null): Draft {
    const next = draft.source_file
      ? { ...draft, source_file: null, source_mode: 'write' as const }
      : { ...draft }
    if (fileName) next.drafted_from = fileName
    return next
  }

  async function send(text: string) {
    const sentType = latest.current.type
    if (!sentType || busy) return
    const sentFile = state.current.files[sentType]
    const history = state.current.rows[sentType]
    const opening = !text && !sentFile && history.length === 0
    if (!text && !sentFile && !opening) return
    const message = text
    if (Array.from(message).length > 20000) {
      setError(
        `That message is ${Array.from(message).length} characters and the limit is 20000. Shorten it, or put the long part in the configuration on the right.`,
      )
      return
    }
    const userRow: Row | null = opening
      ? null
      : {
          role: 'user',
          text: sentFile
            ? [text, attachTranscriptLine(sentFile)].filter(Boolean).join('\n\n')
            : text,
        }
    if (userRow) setRows((now) => ({ ...now, [sentType]: [...now[sentType], userRow] }))
    if (sentFile) {
      setFiles((now) => ({ ...now, [sentType]: null }))
      builder.storeDraft({ ...latest.current.draft, pending_file_name: null })
    }
    const priorOffer = state.current.offer
    const sentDraft = structuredClone(latest.current.draft)
    setBusy(true)
    setError(null)
    setComposer('')
    setStrip(null)
    const controller = new AbortController()
    const run = { controller, stopped: false }
    inflight.current = run
    let timedOut = false
    const timer = window.setTimeout(() => {
      timedOut = true
      controller.abort()
    }, TURN_TIMEOUT_MS)
    try {
      const reply = await client.turn(
        {
          type: sentType,
          message,
          history: opening
            ? []
            : trimHistory(history).map((row) => ({ role: row.role, text: row.text })),
          attachments: sentFile
            ? [{ name: sentFile.name, text: sentFile.text, total_chars: sentFile.totalChars }]
            : [],
          draft: {
            name: sentDraft.name,
            description: sentDraft.description,
            category: sentDraft.category,
            body: sentDraft.body,
          },
        },
        controller.signal,
      )
      const replyRow: Row = { role: 'assistant', text: clipMsg(reply.reply ?? '') }
      setEngine(reply.engine ?? null)
      const finish = (row: Row) =>
        setRows((now) => {
          const all = [...now[sentType], row]
          const kept = trimHistory(all)
          if (kept.length !== all.length) setTrimmed((was) => ({ ...was, [sentType]: true }))
          return { ...now, [sentType]: kept }
        })
      if (latest.current.type !== sentType) {
        finish({
          ...replyRow,
          note: 'Nothing was written — you moved to another type while this was answering. Ask again and it will draft into the panel.',
        })
        return
      }
      const merge = mergePatch(
        latest.current.draft,
        sentDraft,
        patchFrom(reply.patch),
        builder.focusedField(),
        sentFile !== null,
      )
      let nextOffer: Offer | null = priorOffer
      let withdrawn: string | null = null
      if (merge.applied.length) {
        setUndo({
          fields: merge.before,
          names: merge.applied,
          file: sentFile?.name ?? null,
          offer: null,
        })
        setDiffOpen(false)
      }
      if (merge.offeredNames.length) {
        nextOffer = {
          fields: merge.offered,
          names: merge.offeredNames,
          file: sentFile?.name ?? null,
        }
        setPeekOpen(false)
      } else if (priorOffer && merge.applied.some((key) => priorOffer.names.includes(key))) {
        nextOffer = null
        withdrawn = `Withdrew the offer on ${fieldWords(priorOffer.names)} — ${priorOffer.names.length > 1 ? 'they have' : 'it has'} changed since.`
      }
      setOffer(nextOffer)
      state.current.offer = nextOffer
      const offerOpen = nextOffer !== null && !nextOffer.dismissed
      let note =
        opening || (offerOpen && !merge.applied.length && !merge.kept.length)
          ? null
          : patchNote(merge.applied, merge.kept)
      if (withdrawn) note = note ? `${withdrawn} ${note}` : withdrawn
      finish({ ...replyRow, note })
      if (merge.applied.length) {
        const written =
          sentFile && merge.applied.includes('body')
            ? clearPanelUpload(merge.draft, sentFile.name)
            : merge.draft
        writeOwn(written, merge.applied)
      }
    } catch (failure) {
      const known: TurnFailure = turnFailure(
        failure,
        failure instanceof ApiError ? failure.status : null,
        failure instanceof ApiError ? failure.detail : undefined,
        { timedOut, stopped: run.stopped },
      )
      const noLlm = known.kind === 'llm_unavailable'
      if (noLlm) setLlmUnavailable(true)
      setError(known.kind === 'stopped' ? null : known.message)
      if (sentFile && !noLlm) setFiles((now) => ({ ...now, [sentType]: sentFile }))
      else if (sentFile)
        toast.error(
          `Put ${sentFile.name} aside — there is no model here to read it. The panel on the right is still yours to fill in.`,
          { timeout: 9000 },
        )
      if (userRow) {
        setComposer(text)
        setRows((now) => {
          const list = now[sentType]
          return list[list.length - 1] === userRow ? { ...now, [sentType]: list.slice(0, -1) } : now
        })
      }
    } finally {
      window.clearTimeout(timer)
      if (inflight.current === run) inflight.current = null
      setBusy(false)
    }
  }

  function stop() {
    if (!inflight.current) return
    inflight.current.stopped = true
    inflight.current.controller.abort()
  }

  function takeChatFile(file: File, count = 1, others: readonly string[] = []) {
    const current = latest.current.type
    if (!current) return
    if (busy) {
      toast.info('One moment — the assistant is still answering.', { timeout: 4000 })
      return
    }
    if (/\.zip$/i.test(file.name)) {
      if (current === 'skill') {
        toast.error(SKILL_ZIP_HINT, { timeout: 12000 })
        return
      }
      if (TYPES[current].source !== 'bundle') {
        toast.error('A .zip is a plugin bundle — switch the type to Plugin to use one.', {
          timeout: 7000,
        })
        return
      }
      if (builder.takeBundle(file)) {
        builder.setPluginSource('upload')
        setRows((now) => ({
          ...now,
          [current]: [
            ...now[current],
            {
              role: 'assistant',
              page: true,
              text: `Put ${file.name} in Contents on the right — a bundle is not something this conversation can read inside, but it can help with how it reads in the Library. What does it add?`,
            },
          ],
        }))
      }
      return
    }
    if (noModel) {
      const panelTakesIt = TYPES[current].source !== 'bundle' && MD_EXT_RE.test(file.name)
      toast.error(
        panelTakesIt
          ? 'No AI is configured here, so nothing can read it — but "Upload a .md file" in the panel on the right takes it.'
          : 'No AI is configured here, so a file cannot be read. Fill the panel on the right by hand.',
        { timeout: 8000 },
      )
      return
    }
    const refusal = readable(file)
    if (refusal) {
      toast.error(refusal, { timeout: 10000 })
      return
    }
    file
      .text()
      .then((text) => {
        if (latest.current.type !== current) {
          toast.info(
            `Did not attach ${file.name} — you switched to ${TYPES[latest.current.type ?? current].label.toLowerCase()} while it was being read. Drop it again if you want it here.`,
            { timeout: 9000 },
          )
          return
        }
        const read = chatFileFrom(file.name, text)
        if (typeof read === 'string') {
          toast.error(read, { timeout: 9000 })
          return
        }
        setFiles((now) => ({ ...now, [current]: read }))
        builder.storeDraft({ ...latest.current.draft, pending_file_name: file.name })
        if (count > 1)
          toast.info(
            `Took ${file.name} — one file at a time${others.length ? `, so ${others.join(', ')} ${count === 2 ? 'was' : 'were'} not attached.` : '.'} Drop another when this one is sent.`,
            { timeout: 9000 },
          )
      })
      .catch(() => toast.error('Could not read that file.'))
  }

  function removeFile() {
    const current = latest.current.type
    if (!current) return
    setFiles((now) => ({ ...now, [current]: null }))
    builder.storeDraft({ ...latest.current.draft, pending_file_name: null })
  }

  function takeOffer() {
    const open = state.current.offer
    if (!open) return
    const previous: Undo['fields'] = {}
    let next: Draft = { ...latest.current.draft }
    for (const key of open.names) {
      previous[key] = next[key]
      next[key] = open.fields[key] ?? next[key]
    }
    if (open.names.includes('body')) next = clearPanelUpload(next, open.file)
    if (next.source_file) next.source_file = { ...next.source_file, edited: true }
    setUndo({ fields: previous, names: open.names, file: open.file, offer: open })
    setOffer(null)
    state.current.offer = null
    setDiffOpen(false)
    setStrip(null)
    writeOwn(next, open.names)
  }

  function keepCurrent() {
    const open = state.current.offer
    if (!open) return
    setOffer({ ...open, dismissed: true })
    setStrip(null)
  }

  function showOffer() {
    const open = state.current.offer
    if (!open) return
    setOffer({ ...open, dismissed: false, viaUndo: false })
    setStrip(null)
  }

  function dropOffer() {
    const open = state.current.offer
    setStrip(`Discarded the version from ${open?.file || 'the file'}.`)
    setOffer(null)
  }

  function undoTurn() {
    const back = state.current.undo
    if (!back) return
    const next: Draft = { ...latest.current.draft }
    for (const key of back.names) next[key] = back.fields[key] ?? ''
    if (back.names.includes('body')) next.drafted_from = null
    setUndo(null)
    if (back.offer) setOffer({ ...back.offer, dismissed: true, viaUndo: true })
    setStrip(back.offer ? null : `Put ${fieldWords(back.names)} back.`)
    writeOwn(next, back.names)
  }

  const own = useRef(false)
  const seen = useRef({ epoch: epoch.n, fields: fieldsOf(builder.draft) })
  useEffect(() => {
    const fields = fieldsOf(builder.draft)
    const before = seen.current
    seen.current = { epoch: epoch.n, fields }
    if (own.current || before.epoch !== epoch.n) {
      own.current = false
      return
    }
    const changed = PATCH_FIELDS.filter((key) => fields[key] !== before.fields[key])
    if (changed.length) withdraw(changed)
  }, [builder.draft, epoch.n])

  function onEpoch() {
    if (epoch.reason === 'boot' && epoch.n > 0) return
    setOffer(null)
    setUndo(null)
    setStrip(null)
    setError(null)
    setComposer('')
    setDiffOpen(false)
    const current = latest.current.type
    if (!current) return
    if (epoch.reason === 'another') {
      setFiles((now) => ({ ...now, [current]: null }))
      setRows((now) => ({ ...now, [current]: [] }))
      setTrimmed((now) => ({ ...now, [current]: false }))
      opened.current.delete(current)
    }
    if (epoch.reason === 'edit') setFiles((now) => ({ ...now, [current]: null }))
    const incoming = epoch.incoming
    if (epoch.reason !== 'edit' && incoming?.pending_file_name && !state.current.files[current]) {
      const name = incoming.pending_file_name
      setRows((now) => ({
        ...now,
        [current]: [
          ...now[current],
          {
            role: 'assistant',
            page: true,
            text: `Picking your draft back up — it is on the right. You had ${name} attached but never sent it, and a file cannot survive a reload; attach it again if you still want it read.`,
          },
        ],
      }))
      builder.storeDraft({ ...latest.current.draft, pending_file_name: null })
    }
  }
  const epochRef = useRef(onEpoch)
  epochRef.current = onEpoch
  useEffect(() => epochRef.current(), [epoch.n])

  useEffect(() => {
    const current = type
    if (!current || builder.editing || builder.boot.kind !== 'ready') return
    if (!builder.guardrailsLoaded || noModel) return
    if (opened.current.has(current) || state.current.rows[current].length) return
    if (!isBlank({ draft: latest.current.draft, bundle: latest.current.bundle })) return
    opened.current.add(current)
    void send('')
  })

  return {
    transcript,
    trimmed: type ? trimmed[type] : false,
    pending,
    busy,
    error,
    composer,
    setComposer,
    offer,
    undo,
    strip,
    diffOpen,
    toggleDiff: () => setDiffOpen((now) => !now),
    peekOpen,
    togglePeek: () => setPeekOpen((now) => !now),
    engine,
    noModel,
    startersApply: !authorSpoke && blank,
    send,
    stop,
    takeChatFile,
    removeFile,
    takeOffer,
    keepCurrent,
    showOffer,
    dropOffer,
    undoTurn,
  }
}

export type Conversation = ReturnType<typeof useConversation>
