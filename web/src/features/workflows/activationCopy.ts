import { humanize, isObj } from './present'
import type { Definition } from './types'

const STEP_VERBS: Record<string, string> = {
  added: 'New step',
  removed: 'Removed step',
  changed: 'Changed step',
}

export function stepChangeText(item: { name: string; change: string }): string {
  const verb = STEP_VERBS[item.change]
  return verb ? `${verb}: ${humanize(item.name)}` : `${humanize(item.name)}: ${item.change}`
}

export function otherChangesText(other: string[]): string {
  return `Other settings changed: ${other.map((name) => humanize(name).toLowerCase()).join(', ')}`
}

export function activationConsequences(
  activeVersion: number | null | undefined,
  definition: Definition | null | undefined,
): string[] {
  const lines: string[] = []
  if (activeVersion != null)
    lines.push(`Runs still going on version ${activeVersion} stop; what they already did stays.`)
  const trigger = definition?.trigger
  if (isObj(trigger)) {
    if (trigger.webhook === true)
      lines.push('If its webhook is enabled, calls to it will start this version.')
    if (typeof trigger.schedule === 'string')
      lines.push('Future scheduled runs will use this version.')
  }
  return lines
}
