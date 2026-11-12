import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { skillBuilderApi, type StoreEntitySummary } from './api'
import type { CheckResult } from './check'
import {
  dropDraft,
  loadDrafts,
  markNoReviewSeen,
  noReviewSeen,
  writeDrafts,
  type DraftSlots,
  type PersistOutcome,
} from './drafts'
import {
  DEFAULT_FLOORS,
  MAX_BUNDLE_BYTES,
  MAX_COMPONENTS,
  MAX_MD_BYTES,
  MD_EXT_RE,
  accessTier,
  canPublish,
  fillFromFrontmatter,
  isBlank,
  listWords,
  makeDraft,
  slugFromFilename,
  type AccessTier,
  type BodyMode,
  type ComponentRef,
  type Draft,
  type Floors,
  type PluginSource,
  type ShareGroup,
  type Subject,
} from './model'
import {
  SKILL_ZIP_HINT,
  failureText,
  isProblemField,
  type ProblemField,
  type Problems,
} from './problems'
import { PATCH_FIELDS, type PatchField } from './conversation'
import { TYPES, TYPE_ORDER, type BuilderType, type Home } from './types'
import { useSaveFlow } from './useSaveFlow'
import { formatBytes } from '../../patterns/numberFormat'

export interface Editing {
  id: string
  type: BuilderType
  name: string
  blockedReason: string
}

export interface Saved {
  id: string
  label: string
}

export type Boot = { kind: 'ready' } | { kind: 'opening' } | { kind: 'failed' }

export type SectionKey = 'identity' | 'content' | 'access'

export type TextField = 'name' | 'description' | 'what_it_does' | 'try_asking' | 'body'

export type ResetReason = 'boot' | 'switch' | 'another' | 'edit'

export interface Epoch {
  n: number
  reason: ResetReason
  incoming: Draft | null
}

const FIELD_SECTION: Record<ProblemField, SectionKey> = {
  name: 'identity',
  description: 'identity',
  category: 'identity',
  body: 'content',
  bundle: 'content',
}

export const fieldId = (field: string) => `skb-field-${field}`

export interface SkillBuilderOptions {
  api: ApiClient
  userId: string
  isAdmin: boolean
  home: Home
  pluginsNext: boolean
  initialType?: BuilderType
  editId?: string
}

export function initialTypeFor(slots: DraftSlots, initialType?: BuilderType): BuilderType | null {
  if (initialType) return initialType
  const resumable = TYPE_ORDER.filter((type) => slots[type])
  return resumable.length === 1 ? (resumable[0] ?? null) : null
}

export function useSkillBuilder(options: SkillBuilderOptions) {
  const { api, userId, home, editId, initialType } = options
  const client = useMemo(() => skillBuilderApi(api), [api])
  const guardrails = useQuery({ queryKey: ['store-guardrails'], queryFn: client.guardrails })
  const categories = useQuery({ queryKey: ['store-categories'], queryFn: client.categories })

  const [slots, setSlots] = useState<DraftSlots>(() => loadDrafts(userId))
  const [type, setType] = useState<BuilderType | null>(() =>
    editId ? null : initialTypeFor(slots, initialType),
  )
  const [draft, setDraft] = useState<Draft>(() => {
    const start = type ? slots[type] : undefined
    return start ? structuredClone(start) : makeDraft()
  })
  const [boot, setBoot] = useState<Boot>(editId ? { kind: 'opening' } : { kind: 'ready' })
  const [epoch, setEpoch] = useState<Epoch>(() => ({
    n: 0,
    reason: 'boot',
    incoming: type ? (slots[type] ?? null) : null,
  }))
  const [editing, setEditing] = useState<Editing | null>(null)
  const [bundle, setBundle] = useState<File | null>(null)
  const [check, setCheck] = useState<CheckResult | null>(null)
  const [problems, setProblems] = useState<Problems | null>(null)
  const [justSaved, setJustSaved] = useState<Saved | null>(null)
  const [reviewing, setReviewing] = useState(false)
  const [open, setOpen] = useState<Record<SectionKey, boolean>>({
    identity: true,
    content: true,
    access: false,
  })
  const [noReviewDismissed, setNoReviewDismissed] = useState(() => noReviewSeen(userId))
  const [pendingReplace, setPendingReplace] = useState<File | null>(null)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [pickerOpen, setPickerOpen] = useState<'components' | 'groups' | null>(null)
  const latest = useRef({ type, draft, slots, editing, justSaved, reviewing, bundle })
  latest.current = { type, draft, slots, editing, justSaved, reviewing, bundle }
  const jumpTarget = useRef<ProblemField | null>(null)

  const floors: Floors = guardrails.data
    ? {
        minDescription: guardrails.data.min_description_chars,
        minBody: guardrails.data.min_body_chars,
      }
    : DEFAULT_FLOORS
  const owner = guardrails.data?.owner_username ?? ''
  const noReview =
    guardrails.data !== undefined &&
    guardrails.data.guardrails_enabled &&
    !guardrails.data.llm_review_ready
  const llmReviewReady = guardrails.data?.llm_review_ready ?? false
  const guardrailsEnabled = guardrails.data?.guardrails_enabled ?? false
  const builderLlmReady = guardrails.data?.builder_llm_ready ?? false

  function persist(next: Draft, forType: BuilderType | null = latest.current.type): PersistOutcome {
    const now = latest.current
    if (!forType || now.reviewing || now.justSaved || now.editing) return 'skipped'
    if (isBlank({ draft: next, bundle: now.bundle })) {
      if (now.slots[forType]) {
        const cleared = dropDraft(userId, now.slots, forType)
        latest.current.slots = cleared
        setSlots(cleared)
      }
      return 'cleared'
    }
    const stored: DraftSlots = {
      ...now.slots,
      [forType]: { ...structuredClone(next), saved_at: new Date().toISOString() },
    }
    latest.current.slots = stored
    setSlots(stored)
    return writeDrafts(userId, stored) ? 'saved' : 'failed'
  }

  function touchSaved() {
    const { justSaved: saved, type: current, draft: now, reviewing: underReview } = latest.current
    if (!saved || !current || TYPES[current].source === 'bundle') return
    const heldBack = underReview
      ? 'This item is with the reviewer — your edit is kept here until the verdict lands.'
      : noReview
        ? 'This instance has no automated review, so what you just saved is queued for an administrator. Your edit is kept here, and saves once they clear it.'
        : ''
    const next = { id: saved.id, type: current, name: now.name.trim(), blockedReason: heldBack }
    latest.current.editing = next
    latest.current.justSaved = null
    setEditing(next)
    setJustSaved(null)
    flow.clearBanner()
    toast.info(
      `Now editing ${now.name.trim() || `the ${saved.label}`} — Save changes to update what you published.`,
      { timeout: 8000 },
    )
  }

  function dropProblems(fields: readonly ProblemField[]) {
    setProblems((now) => {
      if (!now) return now
      const list = now.list.filter((problem) => !problem.field || !fields.includes(problem.field))
      if (list.length === now.list.length) return now
      return list.length ? { ...now, list } : null
    })
    setCheck((now) =>
      now && now.fields.some((issue) => fields.some((field) => field === issue.field))
        ? { ...now, fields: now.fields.filter((issue) => !fields.some((f) => f === issue.field)) }
        : now,
    )
  }

  function commit(next: Draft, touched: readonly ProblemField[] = [], staleCheck = false) {
    latest.current.draft = next
    setDraft(next)
    touchSaved()
    if (touched.length) dropProblems(touched)
    if (staleCheck) setCheck(null)
    persist(next)
  }

  function edit(field: TextField, value: string) {
    const now = latest.current.draft
    const next: Draft = { ...now, [field]: value }
    if (field === 'body') {
      next.drafted_from = null
      if (next.source_file) next.source_file = { ...next.source_file, edited: true }
    }
    const touched: ProblemField[] =
      field === 'name' || field === 'description' || field === 'body' ? [field] : []
    commit(next, touched, field === 'body' || field === 'name')
  }

  function setCategory(category: string) {
    commit({ ...latest.current.draft, category }, ['category'])
  }

  function setBodyMode(mode: BodyMode) {
    const now = latest.current.draft
    if (now.source_mode === mode) return
    commit({ ...now, source_mode: mode })
  }

  function setPluginSource(source: PluginSource) {
    const now = latest.current.draft
    if (now.plugin_source === source) return
    commit({ ...now, plugin_source: source }, ['bundle'], true)
  }

  async function takeMarkdownFile(file: File, confirmed = false) {
    const current = latest.current.type
    if (!current) return
    if (current === 'skill' && /\.zip$/i.test(file.name)) {
      toast.error(SKILL_ZIP_HINT, { timeout: 12000 })
      return
    }
    if (!MD_EXT_RE.test(file.name) && !file.type.startsWith('text/')) {
      toast.error('That is not a Markdown file — choose a .md, .markdown or .txt file.', {
        timeout: 7000,
      })
      return
    }
    if (file.size > MAX_MD_BYTES) {
      toast.error(
        `That file is ${formatBytes(file.size)} — the limit is ${formatBytes(MAX_MD_BYTES)}.`,
        {
          timeout: 7000,
        },
      )
      return
    }
    if (!confirmed && latest.current.draft.body.trim()) {
      setPendingReplace(file)
      return
    }
    let text: string
    try {
      text = await file.text()
    } catch {
      toast.error('Could not read that file.')
      return
    }
    if (latest.current.type !== current) {
      toast.info(
        `Did not load ${file.name} — you switched to ${TYPES[latest.current.type ?? current].label.toLowerCase()} while it was being read. Choose it again if you want it here.`,
        { timeout: 9000 },
      )
      return
    }
    const { draft: filledDraft, filled } = fillFromFrontmatter(
      {
        ...latest.current.draft,
        body: text,
        source_mode: 'upload',
        source_file: { name: file.name, size: file.size },
      },
      text,
      categories.data ?? [],
    )
    const words: string[] = [...filled]
    if (!filledDraft.name.trim()) {
      const slug = slugFromFilename(file.name)
      if (slug) {
        filledDraft.name = slug
        words.push('name')
      }
    }
    commit(
      filledDraft,
      ['body', ...filled, ...(words.includes('name') ? ['name' as const] : [])],
      true,
    )
    toast.success(
      `Loaded ${file.name}${words.length ? ` — filled in ${listWords(words)} from the file.` : '.'}`,
      { timeout: 6000 },
    )
  }

  function takeBundle(file: File): boolean {
    if (!/\.zip$/i.test(file.name)) {
      toast.error('That is not a .zip archive.')
      return false
    }
    if (file.size > MAX_BUNDLE_BYTES) {
      toast.error(
        `That bundle is ${formatBytes(file.size)} — the limit is ${formatBytes(MAX_BUNDLE_BYTES)}.`,
        { timeout: 7000 },
      )
      return false
    }
    latest.current.bundle = file
    setBundle(file)
    const now = latest.current.draft
    const slug = now.name.trim() ? '' : slugFromFilename(file.name)
    commit(slug ? { ...now, name: slug } : now, ['bundle'], true)
    toast.success(`Attached ${file.name} — run Check bundle before saving.`, { timeout: 6000 })
    return true
  }

  function takeFile(file: File) {
    const current = latest.current.type
    if (!current) return
    if (TYPES[current].source === 'bundle') void takeBundle(file)
    else void takeMarkdownFile(file)
  }

  function confirmReplaceFile() {
    const file = pendingReplace
    setPendingReplace(null)
    if (file) void takeMarkdownFile(file, true)
  }

  function removeFile() {
    setConfirmRemove(false)
    const current = latest.current.type
    if (!current) return
    const isBundle = TYPES[current].source === 'bundle'
    const label = isBundle ? latest.current.bundle?.name : latest.current.draft.source_file?.name
    if (isBundle) {
      latest.current.bundle = null
      setBundle(null)
      commit(latest.current.draft, [], true)
    } else {
      commit({ ...latest.current.draft, body: '', source_file: null }, [], true)
    }
    toast(`Removed ${label || 'the file'}.`)
  }

  function addComponents(items: readonly StoreEntitySummary[]) {
    const now = latest.current.draft
    const known = new Set(now.components.map((component) => component.id))
    const fresh: ComponentRef[] = items
      .filter((item) => !known.has(item.id))
      .map((item) => ({
        id: item.id,
        type: item.type,
        name: item.name,
        title: item.title ?? item.name,
        description: item.description ?? '',
      }))
    const room = MAX_COMPONENTS - now.components.length
    if (fresh.length > room) toast.warning(`A plugin can hold at most ${MAX_COMPONENTS} items.`)
    if (room <= 0) return
    commit({ ...now, components: [...now.components, ...fresh.slice(0, room)] }, ['bundle'], true)
  }

  function removeComponent(id: string) {
    const now = latest.current.draft
    const gone = now.components.find((component) => component.id === id)
    if (!gone) return
    commit(
      { ...now, components: now.components.filter((component) => component.id !== id) },
      ['bundle'],
      true,
    )
    toast(`Removed ${gone.title || gone.name} from this plugin.`)
  }

  function setAccess(tier: AccessTier) {
    const now = latest.current.draft
    const next: Draft = {
      ...now,
      access: tier === 'everyone' ? 'everyone' : 'private',
      share_groups: tier === 'groups' ? now.share_groups : [],
    }
    commit(next)
    if (tier === 'groups' && next.share_groups.length === 0) setPickerOpen('groups')
  }

  function addGroups(groups: readonly ShareGroup[]) {
    const now = latest.current.draft
    const known = new Set(now.share_groups.map((group) => group.id))
    commit({
      ...now,
      share_groups: [...now.share_groups, ...groups.filter((group) => !known.has(group.id))],
    })
  }

  function removeGroup(id: string) {
    const now = latest.current.draft
    commit({ ...now, share_groups: now.share_groups.filter((group) => group.id !== id) })
  }

  function resetFor(next: BuilderType, incoming: Draft | null, reason: ResetReason = 'switch') {
    setEpoch((now) => ({ n: now.n + 1, reason, incoming }))
    flow.stopPolling()
    flow.clearBanner()
    latest.current.type = next
    latest.current.bundle = null
    latest.current.reviewing = false
    latest.current.justSaved = null
    setType(next)
    setBundle(null)
    setCheck(null)
    setProblems(null)
    setReviewing(false)
    setJustSaved(null)
    const fresh = incoming ? structuredClone(incoming) : makeDraft()
    latest.current.draft = fresh
    setDraft(fresh)
    return fresh
  }

  function chooseType(next: BuilderType) {
    const { type: previous, draft: outgoing } = latest.current
    if (previous) persist(outgoing, previous)
    latest.current.justSaved = null
    setJustSaved(null)
    const incoming = latest.current.slots[next] ?? null
    resetFor(next, incoming)
    if (incoming && TYPES[next].source === 'bundle' && incoming.plugin_source === 'upload')
      toast.info('Draft restored — re-attach the .zip to save it.', { timeout: 7000 })
    else if (incoming) toast(`Restored your saved ${TYPES[next].label.toLowerCase()} draft.`)
    else if (previous)
      toast(`Your ${TYPES[previous].label.toLowerCase()} draft is saved — switch back any time.`)
  }

  function saveDraft() {
    const outcome = persist(latest.current.draft)
    if (outcome === 'saved') toast.success('Draft saved in this browser.')
    else if (outcome === 'cleared') toast.info('Nothing to save — the empty draft was cleared.')
    else if (outcome === 'failed')
      toast.error('This browser refused to store the draft. Copy your work somewhere safe.', {
        timeout: 8000,
      })
    else toast.info('Not saved — this item is with the reviewer.')
  }

  function discardDraft() {
    setConfirmDiscard(false)
    const current = latest.current.type
    if (!current) return
    const cleared = dropDraft(userId, latest.current.slots, current)
    latest.current.slots = cleared
    setSlots(cleared)
    flow.stopPolling()
    toast('Draft discarded.')
    window.location.replace(home.href)
  }

  function buildAnother() {
    const current = latest.current.type
    if (!current) return
    const cleared = dropDraft(userId, latest.current.slots, current)
    latest.current.slots = cleared
    setSlots(cleared)
    resetFor(current, null, 'another')
  }

  function writeFields(next: Draft, fields: readonly PatchField[]) {
    commit(next, fields.filter(isProblemField), true)
    window.requestAnimationFrame(() => {
      const first = fields
        .map((field) => document.getElementById(fieldId(field)))
        .find((element) => element !== null)
      if (!first) return
      const box = first.getBoundingClientRect()
      if (box.bottom < 0 || box.top > window.innerHeight) first.scrollIntoView({ block: 'center' })
    })
  }

  function focusedField(): PatchField | null {
    const id = document.activeElement?.id ?? ''
    return PATCH_FIELDS.find((field) => id === fieldId(field)) ?? null
  }

  function storeDraft(next: Draft) {
    latest.current.draft = next
    setDraft(next)
    persist(next)
  }

  function jumpTo(field: ProblemField) {
    const section = FIELD_SECTION[field]
    jumpTarget.current = field
    setOpen((now) => (now[section] ? now : { ...now, [section]: true }))
  }

  useEffect(() => {
    const field = jumpTarget.current
    if (!field) return
    jumpTarget.current = null
    const target =
      document.getElementById(fieldId(field)) ??
      (field === 'body' || field === 'bundle' ? document.getElementById(fieldId('content')) : null)
    target?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    target?.focus({ preventScroll: true })
  })

  useEffect(() => {
    const guard = (event: DragEvent) => {
      const target = event.target
      if (!(target instanceof Element && target.closest('[data-skb-drop]'))) event.preventDefault()
    }
    window.addEventListener('dragover', guard)
    window.addEventListener('drop', guard)
    return () => {
      window.removeEventListener('dragover', guard)
      window.removeEventListener('drop', guard)
    }
  }, [])

  function dismissNoReview() {
    markNoReviewSeen(userId)
    setNoReviewDismissed(true)
  }

  const subject: Subject | null = type ? { type, draft, floors, bundle } : null

  const flow = useSaveFlow({
    client,
    isAdmin: options.isAdmin,
    home,
    pluginsNext: options.pluginsNext,
    guardrailsEnabled,
    llmReviewReady,
    latest,
    subject,
    editing,
    setProblems,
    setCheck,
    setReviewing: (value: boolean) => {
      latest.current.reviewing = value
      setReviewing(value)
    },
    setJustSaved: (value: Saved | null) => {
      latest.current.justSaved = value
      setJustSaved(value)
    },
    applyDraft: (next: Draft) => {
      latest.current.draft = next
      setDraft(next)
      persist(next)
    },
    discardStored: (forType: BuilderType) => {
      const cleared = dropDraft(userId, latest.current.slots, forType)
      latest.current.slots = cleared
      setSlots(cleared)
    },
  })

  const reset = useRef(resetFor)
  reset.current = resetFor

  useEffect(() => {
    if (!editId) return
    let live = true
    client
      .markdown(editId)
      .then((body) => {
        if (!live) return
        const loaded: BuilderType = body.type === 'agent' ? 'agent' : 'skill'
        const next: Editing = {
          id: body.id,
          type: loaded,
          name: body.name,
          blockedReason:
            body.editable === false ? body.blocked_reason || 'This item is with the reviewer.' : '',
        }
        latest.current.editing = next
        setEditing(next)
        reset.current(
          loaded,
          {
            ...makeDraft(),
            name: body.name,
            description: body.description,
            category: body.category,
            body: body.skill_md,
            what_it_does: body.what_it_does,
            try_asking: body.try_asking,
          },
          'edit',
        )
        if (next.blockedReason)
          setProblems({
            lead: 'Saving is closed for now',
            list: [{ field: null, text: next.blockedReason, detail: next.blockedReason }],
            advisory: true,
          })
        setBoot({ kind: 'ready' })
      })
      .catch((error: unknown) => {
        if (!live) return
        const message = failureText(error) || 'That item could not be opened here.'
        setProblems({
          lead: 'Could not open it for editing',
          list: [
            { field: null, text: message, detail: message },
            {
              field: null,
              text: 'Open it from the Library to see what can be changed there.',
              detail: '',
            },
          ],
          advisory: true,
        })
        setBoot({ kind: 'failed' })
      })
    return () => {
      live = false
    }
  }, [client, editId])

  const blank = subject ? isBlank(subject) : true

  return {
    client,
    epoch,
    latest,
    writeFields,
    focusedField,
    storeDraft,
    takeBundle,
    guardrailsLoaded: guardrails.data !== undefined,
    type,
    draft,
    floors,
    owner,
    categories: categories.data ?? [],
    boot,
    editing,
    bundle,
    check,
    problems,
    justSaved,
    reviewing,
    open,
    setOpen,
    slots,
    noReview,
    noReviewDismissed,
    builderLlmReady,
    pendingReplace,
    confirmRemove,
    confirmDiscard,
    pickerOpen,
    blank,
    ready: subject ? canPublish(subject) : false,
    subject,
    flow,
    edit,
    setCategory,
    setBodyMode,
    setPluginSource,
    takeFile,
    confirmReplaceFile,
    cancelReplaceFile: () => setPendingReplace(null),
    askRemoveFile: () => setConfirmRemove(true),
    cancelRemoveFile: () => setConfirmRemove(false),
    removeFile,
    addComponents,
    removeComponent,
    setAccess,
    accessTier: accessTier(draft),
    addGroups,
    removeGroup,
    setPickerOpen,
    chooseType,
    saveDraft,
    askDiscard: () => setConfirmDiscard(true),
    cancelDiscard: () => setConfirmDiscard(false),
    discardDraft,
    buildAnother,
    jumpTo,
    dismissProblems: () => setProblems(null),
    dismissNoReview,
  }
}

export type SkillBuilder = ReturnType<typeof useSkillBuilder>
