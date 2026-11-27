import { pluralize, type Fact } from '../../patterns'
import { emptyDraft } from './definitionCheck'
import { countSteps, summarizeSteps, triggerText } from './present'
import type { WorkflowTemplate, WorkflowTemplateDetail } from './types'

const TITLE_MAX = 60
const NAME_MAX = 63
const GIVEN_NAME =
  /\b(?:name[d]?(?:\s+(?:it|the\s+workflow|this\s+workflow))?|call(?:ed)?(?:\s+it)?|title[d]?)\s*[:=]?\s*(?:["“'`]([^"”'`\n]{1,63})["”'`]|([a-z0-9]+(?:[-_][a-z0-9]+)+))/i

export interface NewDraft {
  title: string
  yaml: string
  ask: string
}

function shortened(text: string): string {
  const letters = Array.from(text)
  if (letters.length <= TITLE_MAX) return text
  const cut = letters.slice(0, TITLE_MAX).join('')
  const space = cut.lastIndexOf(' ')
  return `${(space > TITLE_MAX / 2 ? cut.slice(0, space) : cut).trimEnd()}…`
}

export function titleFrom(text: string): string {
  const given = GIVEN_NAME.exec(text)
  const name = (given?.[1] ?? given?.[2] ?? '').trim()
  if (name !== '') return name
  const first = text.trim().split('\n', 1)[0]!.trim()
  const summary = first.split(/(?<=[.!?])\s|[:;—]\s/, 1)[0]!.replace(/[.:;,\s]+$/, '')
  return shortened(summary === '' ? first : summary)
}

export function workflowName(title: string): string {
  const slug = title
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+/, '')
    .slice(0, NAME_MAX)
    .replace(/-+$/, '')
  return slug || 'new-workflow'
}

export function newDraft(template: WorkflowTemplate | null, notes: string): NewDraft | null {
  const extra = notes.trim()
  if (!template && !extra) return null
  const title = template ? template.title : titleFrom(extra)
  const yaml = emptyDraft(template ? template.summary : extra, workflowName(title))
  if (!template) return { title, yaml, ask: extra }
  const ask = `Start from the "${template.title}" template (workflow template ${template.id}) and adapt it to my case.`
  return { title, yaml, ask: extra ? `${ask}\n\n${extra}` : ask }
}

export function templateFacts(detail: WorkflowTemplateDetail): Fact[] {
  const counts = countSteps(summarizeSteps(detail.definition))
  const kinds: [number, string][] = [
    [counts.agents, 'agent step'],
    [counts.actions, 'action'],
    [counts.people, 'person step'],
  ]
  const madeOf = [
    pluralize(counts.steps, 'step'),
    ...kinds.filter(([n]) => n > 0).map(([n, noun]) => pluralize(n, noun)),
  ]
  return [
    { label: 'Starts', value: triggerText(detail.definition) },
    { label: 'Made of', value: madeOf.join(', ') },
    {
      label: 'Uses',
      value: detail.actions.length > 0 ? detail.actions.join(', ') : 'Agents and people only',
    },
  ]
}

export function missingText(template: WorkflowTemplate): string | null {
  if (template.available) return null
  return `Not turned on here: ${template.missing.join(', ')}. The designer builds the closest workflow it can, or an admin turns it on.`
}
