import { z } from 'zod'
import type { components } from '../../api/schema'

export type StudioDomainDetail = components['schemas']['StudioDomainDetail']
export type StudioFieldSpec = components['schemas']['StudioFieldSpec']
export type DraftValues = Record<string, string>

export type StudioMode = 'publish' | 'create' | 'suggest'

export const studioMode = (domain: StudioDomainDetail, isAdmin: boolean): StudioMode =>
  domain.submit_directly ? 'publish' : isAdmin ? 'create' : 'suggest'

export const STEP_LABELS: Record<StudioMode, [string, string]> = {
  publish: ['Review', 'Publish'],
  create: ['Review', 'Publish'],
  suggest: ['Submit', 'Approval'],
}

export const isLintable = (domain: StudioDomainDetail) => domain.slug === 'skill'

export const field = (values: DraftValues, key: string): string => (values[key] ?? '').trim()

export const optional = (values: DraftValues, key: string): string | undefined =>
  field(values, key) || undefined

export const filledPayload = (domain: StudioDomainDetail, values: DraftValues): DraftValues =>
  Object.fromEntries(
    domain.fields.map((spec) => [spec.key, field(values, spec.key)]).filter(([, value]) => value),
  )

export const missingRequired = (domain: StudioDomainDetail, values: DraftValues): string[] =>
  domain.fields
    .filter((spec) => spec.required && !field(values, spec.key))
    .map((spec) => spec.label)

const CreatedSchema = z.object({
  id: z.string().optional(),
  slug: z.string().optional(),
  model: z.object({ id: z.string().optional(), slug: z.string().optional() }).optional(),
})

export const createdName = (raw: unknown, values: DraftValues): string => {
  const parsed = CreatedSchema.safeParse(raw)
  const created = parsed.success ? parsed.data : {}
  return (
    created.id ||
    created.slug ||
    created.model?.slug ||
    created.model?.id ||
    field(values, 'slug') ||
    field(values, 'name')
  )
}

const SubmittedSchema = z.object({ id: z.string() })

export const submittedId = (raw: unknown): string => {
  const parsed = SubmittedSchema.safeParse(raw)
  return parsed.success ? parsed.data.id : ''
}

const LintFindingSchema = z.object({
  severity: z.string(),
  message: z.string(),
  doc_url: z.string().nullish(),
})

const LintResponseSchema = z.object({
  lint: z.object({ findings: z.array(LintFindingSchema).default([]) }).nullish(),
})

export type LintFinding = z.infer<typeof LintFindingSchema>

export const lintFindings = (raw: unknown): LintFinding[] => {
  const parsed = LintResponseSchema.safeParse(raw)
  return parsed.success ? (parsed.data.lint?.findings ?? []) : []
}
