import type { Fact } from '../../patterns'
import { summarizeSteps, triggerText } from './present'
import type { WorkflowTemplate, WorkflowTemplateDetail } from './types'

export const DESCRIBE = 'describe'
export const WRITE = 'write'

export function startMessage(template: WorkflowTemplate | null, notes: string): string | null {
  const extra = notes.trim()
  if (!template) return extra ? `Make this a workflow: ${extra}` : null
  const ask = `Make me a workflow from the "${template.title}" template (workflow template ${template.id}) and adapt it to my case.`
  return extra ? `${ask}\n\n${extra}` : ask
}

export function templateFacts(detail: WorkflowTemplateDetail): Fact[] {
  const paths = summarizeSteps(detail.definition).map((step) => step.path)
  const steps = paths.filter((path) => !paths.some((other) => other.startsWith(`${path} › `)))
  return [
    { label: 'Starts', value: triggerText(detail.definition) },
    { label: 'Steps', value: steps.join(' · ') },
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
