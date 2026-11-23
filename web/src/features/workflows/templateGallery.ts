import { pluralize, type Fact } from '../../patterns'
import { countSteps, summarizeSteps, triggerText } from './present'
import type { WorkflowTemplate, WorkflowTemplateDetail } from './types'

export function startMessage(template: WorkflowTemplate | null, notes: string): string | null {
  const extra = notes.trim()
  if (!template) return extra ? `Make this a workflow: ${extra}` : null
  const ask = `Make me a workflow from the "${template.title}" template (workflow template ${template.id}) and adapt it to my case.`
  return extra ? `${ask}\n\n${extra}` : ask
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
