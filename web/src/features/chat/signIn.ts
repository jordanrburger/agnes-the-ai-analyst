import { z } from 'zod'
import type { StagedArtifact } from './artifactPick'
import type { StashedUpload } from './attachments'

const REDIRECT_DELAY_MS = 1200

const UploadSchema = z.object({
  uploadName: z.string(),
  path: z.string(),
  kind: z.enum(['data', 'image', 'document']).catch('document'),
  uploadId: z
    .string()
    .nullish()
    .transform((v) => v ?? null),
  uploadChatId: z
    .string()
    .nullish()
    .transform((v) => v ?? null),
})

const ArtifactSchema = z.object({
  ref: z.string(),
  id: z
    .string()
    .nullish()
    .transform((v) => v ?? null),
  title: z
    .string()
    .nullish()
    .transform((v) => v ?? ''),
  version: z
    .number()
    .nullish()
    .transform((v) => v ?? null),
  url: z.string().optional(),
})

const StashSchema = z.union([
  z.string(),
  z.object({
    text: z.string().optional(),
    attachments: z.array(UploadSchema).optional(),
    artifacts: z.array(ArtifactSchema).optional(),
  }),
])

export interface SignInDraft {
  text: string
  attachments: StashedUpload[]
  artifacts: StagedArtifact[]
}

export interface SignInExtras {
  attachments: readonly StashedUpload[]
  artifacts: readonly StagedArtifact[]
}

export const NO_EXTRAS: SignInExtras = { attachments: [], artifacts: [] }

const EMPTY_DRAFT: SignInDraft = { text: '', attachments: [], artifacts: [] }

const stashKey = (chatId: string) => `agnes-chat-draft:${chatId}`

export const stashDraftForSignIn = (
  chatId: string | null,
  texts: readonly string[],
  extras: SignInExtras = NO_EXTRAS,
) => {
  if (!chatId) return
  const prior = takeSignInDraft(chatId)
  const text = [prior.text, ...texts].filter(Boolean).join('\n\n')
  const attachments = [...prior.attachments, ...extras.attachments]
  const artifacts = [...prior.artifacts, ...extras.artifacts]
  try {
    if (text || attachments.length > 0 || artifacts.length > 0)
      sessionStorage.setItem(
        stashKey(chatId),
        JSON.stringify({ text, attachments, ...(artifacts.length > 0 ? { artifacts } : {}) }),
      )
  } catch {
    return
  }
}

export const takeSignInDraft = (chatId: string | null): SignInDraft => {
  if (!chatId) return EMPTY_DRAFT
  try {
    const raw = sessionStorage.getItem(stashKey(chatId))
    if (raw === null) return EMPTY_DRAFT
    sessionStorage.removeItem(stashKey(chatId))
    const parsed = StashSchema.safeParse(JSON.parse(raw))
    if (!parsed.success) return { ...EMPTY_DRAFT, text: raw }
    if (typeof parsed.data === 'string') return { ...EMPTY_DRAFT, text: parsed.data }
    return {
      text: parsed.data.text ?? '',
      attachments: parsed.data.attachments ?? [],
      artifacts: parsed.data.artifacts ?? [],
    }
  } catch {
    return EMPTY_DRAFT
  }
}

export const redirectToSignIn = () => {
  const { pathname, search, hash } = window.location
  const next = encodeURIComponent(`${pathname}${search}${hash}`)
  setTimeout(() => window.location.assign(`/login?next=${next}`), REDIRECT_DELAY_MS)
}
