import { z } from 'zod'
import { makeDraft, type Draft } from './model'
import { TYPE_ORDER, type BuilderType } from './types'

const text = z
  .string()
  .nullish()
  .transform((value) => value ?? '')

const storedDraftSchema = z.looseObject({
  name: text,
  description: text,
  what_it_does: text,
  try_asking: text,
  category: text,
  body: text,
  skill_md: z.string().nullish(),
  access: z.enum(['private', 'everyone']).catch('private'),
  share_groups: z.array(z.object({ id: z.string(), name: z.string() })).catch([]),
  source_mode: z.enum(['write', 'upload']).catch('write'),
  source_file: z
    .object({ name: z.string(), size: z.number(), edited: z.boolean().optional() })
    .nullish()
    .catch(null),
  pending_file_name: z.string().nullish().catch(null),
  drafted_from: z.string().nullish().catch(null),
  plugin_source: z.enum(['library', 'upload']).catch('library'),
  components: z
    .array(
      z.object({
        id: z.string(),
        type: text,
        name: text,
        title: text,
        description: text,
      }),
    )
    .catch([]),
  saved_at: z.string().optional().catch(undefined),
})

export function parseDraft(raw: unknown): Draft | null {
  const parsed = storedDraftSchema.safeParse(raw)
  if (!parsed.success) return null
  const { skill_md, source_file, pending_file_name, drafted_from, ...rest } = parsed.data
  return {
    ...makeDraft(),
    ...rest,
    body: rest.body || skill_md || '',
    source_file: source_file ?? null,
    pending_file_name: pending_file_name ?? null,
    drafted_from: drafted_from ?? null,
  }
}

export type DraftSlots = Partial<Record<BuilderType, Draft>>

export const draftKey = (userId: string) => `agnes_builder_draft_v1_${userId}`
const legacyKey = (userId: string) => `agnes_skill_draft_v1_${userId}`

function readJson(key: string): unknown {
  try {
    const raw = localStorage.getItem(key)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

export function loadDrafts(userId: string): DraftSlots {
  const stored = readJson(draftKey(userId))
  if (stored && typeof stored === 'object' && !Array.isArray(stored)) {
    const slots: DraftSlots = {}
    for (const type of TYPE_ORDER) {
      const draft = parseDraft(Reflect.get(stored, type))
      if (draft) slots[type] = draft
    }
    return slots
  }
  const legacy = parseDraft(readJson(legacyKey(userId)))
  return legacy ? { skill: legacy } : {}
}

export type PersistOutcome = 'saved' | 'cleared' | 'failed' | 'skipped'

export function writeDrafts(userId: string, slots: DraftSlots): boolean {
  try {
    localStorage.setItem(draftKey(userId), JSON.stringify(slots))
    return true
  } catch {
    return false
  }
}

export function dropDraft(userId: string, slots: DraftSlots, type: BuilderType): DraftSlots {
  const next = { ...slots }
  delete next[type]
  writeDrafts(userId, next)
  if (type === 'skill') {
    try {
      localStorage.removeItem(legacyKey(userId))
    } catch {
      return next
    }
  }
  return next
}

const noReviewKey = (userId: string) => `agnes_sk_no_review_seen_v1_${userId}`

export function noReviewSeen(userId: string): boolean {
  try {
    return localStorage.getItem(noReviewKey(userId)) === '1'
  } catch {
    return false
  }
}

export function markNoReviewSeen(userId: string): void {
  try {
    localStorage.setItem(noReviewKey(userId), '1')
  } catch {
    return
  }
}
