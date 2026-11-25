import { pluralize, type Fact } from '../../patterns'
import { emptyDraft } from './definitionCheck'
import { countSteps, summarizeSteps, triggerText } from './present'
import type { WorkflowTemplate, WorkflowTemplateDetail } from './types'

const TITLE_MAX = 80
const NAME_MAX = 63

export interface NewDraft {
  title: string
  yaml: string
  ask: string
}

function titleFrom(text: string): string {
  const line = text.split('\n', 1)[0]!.trim()
  if (Array.from(line).length <= TITLE_MAX) return line
  const cut = Array.from(line).slice(0, TITLE_MAX).join('')
  const space = cut.lastIndexOf(' ')
  return `${(space > TITLE_MAX / 2 ? cut.slice(0, space) : cut).trimEnd()}…`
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
