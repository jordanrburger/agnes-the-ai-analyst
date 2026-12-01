import { builderRetired } from './model'
import { matchesAllTerms } from '../../patterns/quickFilter'
import {
  SHARING_DECLINED,
  SHARING_LABEL,
  SHARING_PENDING,
  sharingLabel,
} from '../../patterns/sharing'
import type { ShareMarker } from './model'
export type TemplateAccess = 'private' | 'groups' | 'everyone' | 'in_review' | 'builtin'
export type TemplateSectionKey = 'team' | 'mine' | 'builtin'

export interface AgentTemplateItem {
  id: string
  name: string
  description: string | null
  owner_name: string | null
  access: TemplateAccess
  used_count: number
  category?: string | null
  schedule_text?: string | null
  shared_with?: string[]
  waiting_for?: string[]
  declined_for?: string[]
  source_agent_id?: string | null
  source_agent_name?: string | null
  pending_review?: boolean
  review_blocked?: boolean
  avatar?: { colour: string; accessory: string; shape?: string } | null
}

export interface AgentTemplateSection {
  key: TemplateSectionKey
  templates: AgentTemplateItem[]
}

export interface TemplateCatalog {
  sections: AgentTemplateSection[]
  categories: string[]
  approvalRequired: boolean
}

export interface SuggestedSchedule {
  cadence: string
  text: string
  prompt: string
}

export interface AgentTemplateDetail extends AgentTemplateItem {
  section: TemplateSectionKey
  instructions: string
  role?: string | null
  tone?: string | null
  greeting?: string | null
  suggested_schedule?: SuggestedSchedule | null
  suggested_data?: { name: string; package_id: string }[]
  suggested_data_names?: string[]
  source_agent_state?: 'linked' | 'never_linked' | 'gone' | null
}

export interface TemplateDraft {
  name: string
  description: string
  instructions: string
  greeting: string
  tone: string
  category: string
  suggested_schedule: string
  suggested_schedule_prompt: string
  suggested_data: string
}

export function sectionTitle(key: TemplateSectionKey, brand: string): string {
  if (key === 'team') return 'From your team'
  if (key === 'mine') return 'Yours'
  return `From ${brand}`
}

export function sharingWords(t: AgentTemplateItem): string {
  if (t.access === 'builtin' || t.access === 'everyone') return SHARING_LABEL.everyone
  if (t.access === 'groups') return sharingLabel('groups', { names: t.shared_with ?? [] })
  if (t.access === 'in_review' || (t.waiting_for ?? []).length > 0) return SHARING_PENDING
  return SHARING_LABEL.private
}

export function templateShareMarker(t: AgentTemplateItem): ShareMarker | null {
  const declined = (t.declined_for ?? []).filter(Boolean)
  if (declined.length)
    return { tone: 'declined', label: `${SHARING_DECLINED}: ${declined.join(', ')}` }
  const waiting = (t.waiting_for ?? []).filter(Boolean)
  if (waiting.length) return { tone: 'waiting', label: `${SHARING_PENDING}: ${waiting.join(', ')}` }
  return null
}

export const TEMPLATES_VIEW_HREF = '/agents?view=templates'

export const templatePageHref = (id: string) =>
  `/agents?${new URLSearchParams({ view: 'templates', tpl: id }).toString()}`

export const templateHref = (template: Pick<AgentTemplateItem, 'id'>) =>
  builderRetired()
    ? templatePageHref(template.id)
    : `/agents/build?template=${encodeURIComponent(template.id)}`

export const allTemplates = (sections: AgentTemplateSection[]) =>
  sections.flatMap((s) => s.templates)

export function matchesTemplate(t: AgentTemplateItem, term: string): boolean {
  return matchesAllTerms([t.name, t.description ?? '', t.owner_name ?? '', t.category ?? ''], term)
}

export const usedByText = (t: Pick<AgentTemplateItem, 'used_count'>) =>
  t.used_count > 0 ? `Used by ${t.used_count}` : null

export function templateRowMeta(t: AgentTemplateItem, section: TemplateSectionKey): string | null {
  const used = usedByText(t)
  if (used) return used
  if (section === 'mine') return 'You'
  if (section === 'team') return t.owner_name ?? null
  return null
}

export function templateByline(t: AgentTemplateItem, section: TemplateSectionKey, brand: string) {
  const from =
    section === 'mine'
      ? 'Made by you'
      : section === 'builtin'
        ? `From ${brand}`
        : t.owner_name
          ? `Made by ${t.owner_name}`
          : null
  return [from, usedByText(t)].filter(Boolean).join(' · ')
}

export function categoriesIn(sections: AgentTemplateSection[], order: readonly string[]) {
  const present = new Set(
    allTemplates(sections)
      .map((t) => t.category)
      .filter((c): c is string => Boolean(c)),
  )
  const known = order.filter((c) => present.has(c))
  const extra = [...present].filter((c) => !order.includes(c)).sort()
  return [...known, ...extra]
}

export function filterSections(
  sections: AgentTemplateSection[],
  term: string,
  category: string | null,
): AgentTemplateSection[] {
  return sections
    .map((s) => ({
      ...s,
      templates: s.templates.filter(
        (t) => matchesTemplate(t, term) && (!category || t.category === category),
      ),
    }))
    .filter((s) => s.templates.length > 0)
}

export const VIEW_SECTION_ORDER: readonly TemplateSectionKey[] = ['mine', 'team', 'builtin']

export function inViewOrder(sections: AgentTemplateSection[]): AgentTemplateSection[] {
  return VIEW_SECTION_ORDER.map((key) => sections.find((s) => s.key === key)).filter(
    (s): s is AgentTemplateSection => Boolean(s),
  )
}

export const SUGGESTED_TEMPLATES = 6
const SUGGESTED_OWN = 4

export function suggestedSections(
  sections: AgentTemplateSection[],
  limit: number = SUGGESTED_TEMPLATES,
): AgentTemplateSection[] {
  const ordered = inViewOrder(sections)
  const count = (keys: TemplateSectionKey[]) =>
    ordered.filter((s) => keys.includes(s.key)).reduce((n, s) => n + s.templates.length, 0)
  const builtins = count(['builtin'])
  let own = Math.min(count(['mine', 'team']), Math.max(SUGGESTED_OWN, limit - builtins))
  let rest = Math.min(builtins, limit - own)
  return ordered
    .map((s) => {
      const take = s.key === 'builtin' ? rest : Math.min(own, s.templates.length)
      if (s.key === 'builtin') rest -= take
      else own -= take
      return { ...s, templates: s.templates.slice(0, take) }
    })
    .filter((s) => s.templates.length > 0)
}

export function sectionOf(
  sections: AgentTemplateSection[],
  id: string,
): TemplateSectionKey | undefined {
  return sections.find((s) => s.templates.some((t) => t.id === id))?.key
}

export function readableInstructions(text: string, name?: string): string {
  const lines = text
    .trim()
    .split('\n')
    .map((line) => line.replace(/^#{1,6}\s+/, '').replace(/\*\*(.+?)\*\*/g, '$1'))
  if (name && lines[0]?.trim().toLowerCase() === name.trim().toLowerCase()) lines.shift()
  return lines.join('\n').trim()
}

export function instructionsPreview(text: string, lines = 4): { head: string; more: boolean } {
  const all = text.trim().split('\n')
  return { head: all.slice(0, lines).join('\n').trim(), more: all.length > lines }
}

export function updateFromAgentReason(t: AgentTemplateDetail): string | null {
  if (t.source_agent_state === 'never_linked')
    return 'Saved before templates remembered their agent'
  if (t.source_agent_state === 'gone') return 'The agent it came from was deleted'
  return null
}

export function draftOf(t: AgentTemplateDetail): TemplateDraft {
  return {
    name: t.name,
    description: t.description ?? '',
    instructions: t.instructions,
    greeting: t.greeting ?? '',
    tone: t.tone ?? '',
    category: t.category ?? '',
    suggested_schedule: t.suggested_schedule?.cadence ?? '',
    suggested_schedule_prompt: t.suggested_schedule?.prompt ?? '',
    suggested_data: (t.suggested_data_names ?? []).join(', '),
  }
}

export function dataNames(text: string): string[] {
  return text
    .split(',')
    .map((n) => n.trim())
    .filter(Boolean)
}

export function changedFields(before: TemplateDraft, after: TemplateDraft): Partial<TemplateDraft> {
  const out: Partial<TemplateDraft> = {}
  for (const key of Object.keys(after) as (keyof TemplateDraft)[]) {
    if (after[key].trim() !== before[key].trim()) out[key] = after[key].trim()
  }
  return out
}
