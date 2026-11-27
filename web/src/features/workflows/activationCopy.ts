import { humanize, isObj, scheduleText } from './present'
import type { Definition } from './types'

const STEP_VERBS: Record<string, string> = {
  added: 'New step',
  removed: 'Removed step',
  changed: 'Changed step',
}

const SETTING_NAMES: Record<string, string> = {
  goal: 'Goal',
  trigger: 'Start',
  budget: 'Budget',
  do: 'Steps',
}

export function stepChangeText(item: { name: string; change: string }): string {
  const verb = STEP_VERBS[item.change]
  return verb ? `${verb}: ${humanize(item.name)}` : `${humanize(item.name)}: ${item.change}`
}

export function otherChangesText(other: string[]): string {
  return `Other settings changed: ${other.map((name) => SETTING_NAMES[name] ?? humanize(name)).join(', ')}`
}

function triggerOf(definition: Definition | null | undefined): Record<string, unknown> {
  const trigger = definition?.trigger
  return isObj(trigger) ? trigger : {}
}

export function activationConsequences(
  activeVersion: number | null | undefined,
  target: Definition | null | undefined,
  active: Definition | null | undefined,
): string[] {
  const lines: string[] = []
  if (activeVersion != null) {
    lines.push(
      `Runs of version ${activeVersion} that are still going stop at their next step and are marked Failed (the activation was replaced); what they already did stays.`,
    )
    const was = triggerOf(active)
    const will = triggerOf(target)
    if (typeof was.schedule === 'string' && typeof will.schedule !== 'string')
      lines.push(`The schedule of version ${activeVersion} will no longer start runs.`)
    if (was.webhook === true && will.webhook !== true)
      lines.push('The webhook will no longer start runs.')
  }
  const trigger = triggerOf(target)
  if (trigger.webhook === true)
    lines.push(
      "If the workflow's webhook is turned on in Settings, anything that calls it will start this version.",
    )
  if (typeof trigger.schedule === 'string') {
    const zone = typeof trigger.timezone === 'string' ? trigger.timezone : ''
    const when = scheduleText(trigger.schedule, zone).replace(
      / \((counted from activation)\)$/,
      ', $1',
    )
    lines.push(`Scheduled runs (${when}) will use this version.`)
  }
  return lines
}
