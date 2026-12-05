import { allStepNames, humanize, isObj, scheduleText, type StepTitles } from './present'
import { pluralize } from '../../patterns/pluralize'
import type { Definition } from './types'
import { currentBrand } from '../../brand'
import { dateTime } from '../../patterns/moment'
import { runMark, startedBy } from './runs'
import type { WorkflowRun } from './types'

const PERSON_WAIT_MINUTES = 15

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

export function stepChangeText(
  item: { name: string; change: string },
  titles?: StepTitles,
): string {
  const name = titles?.get(item.name) ?? humanize(item.name)
  const verb = STEP_VERBS[item.change]
  return verb ? `${verb}: ${name}` : `${name}: ${item.change}`
}

export function otherChangesText(other: string[]): string {
  return `Other settings changed: ${other.map((name) => SETTING_NAMES[name] ?? humanize(name)).join(', ')}`
}

function triggerOf(definition: Definition | null | undefined): Record<string, unknown> {
  const trigger = definition?.trigger
  return isObj(trigger) ? trigger : {}
}

function listed(items: readonly string[]): string {
  if (items.length < 2) return items[0] ?? ''
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
}

function scheduleWhen(trigger: Record<string, unknown>): string {
  const zone = typeof trigger.timezone === 'string' ? trigger.timezone : ''
  return scheduleText(String(trigger.schedule), zone).replace(/, ([^,]+ time|UTC)$/, ' ($1)')
}

function startPhrases(definition: Definition, instance: boolean): string[] {
  const trigger = triggerOf(definition)
  const out: string[] = []
  if (typeof trigger.schedule === 'string') out.push(scheduleWhen(trigger))
  if (isObj(trigger.form)) return [...out, 'when someone fills in its form']
  if (isObj(trigger.event) && typeof trigger.event.project === 'string')
    out.push(
      `when a Jira issue is created in ${trigger.event.project} (once its trigger is turned on)`,
    )
  out.push(instance ? 'when an admin presses Run now' : 'when you press Run now')
  return out
}

export function activationHeadline({
  returning,
  instance,
  target,
}: {
  returning: boolean
  instance: boolean
  target: Definition | null | undefined
}): string {
  const subject = returning ? 'Newer versions stay saved. This earlier version' : 'This version'
  const who = instance ? `as ${currentBrand().full}` : 'with your rights'
  const what = target
    ? `: ${pluralize(allStepNames(target).length, 'step')}, ${listed(startPhrases(target, instance))}`
    : ''
  const limit = instance ? ' It may only start its granted job.' : ''
  const later = returning ? '' : ' A later version has to be activated again.'
  return `${subject} will run ${who}${what}.${limit}${later}`
}

export function activationConsequences(
  activeVersion: number | null | undefined,
  target: Definition | null | undefined,
  active: Definition | null | undefined,
): string[] {
  const lines: string[] = []
  if (activeVersion != null) {
    const was = triggerOf(active)
    const will = triggerOf(target)
    if (typeof was.schedule === 'string' && typeof will.schedule !== 'string')
      lines.push(`The schedule of version ${activeVersion} will no longer start runs.`)
    if (was.webhook === true && will.webhook !== true)
      lines.push('The webhook will no longer start runs.')
  }
  if (triggerOf(target).webhook === true)
    lines.push(
      "If the workflow's webhook is turned on in Settings, anything that calls it will start this version.",
    )
  return lines
}

const OPEN_RUNS_SHOWN = 3

function waitText(run: WorkflowRun): string {
  const status = runMark(run).label
  const wait = run.waits_for?.[0]
  if (!wait) return status
  if (wait.who === 'agent') return `${status}, waiting for an agent's approval`
  const noun = wait.kind === 'question' ? 'answer' : 'approval'
  if (wait.you) return `${status}, waiting for your ${noun}`
  if (wait.name) return `${status}, waiting for ${wait.name}'s ${noun}`
  return wait.who === 'owner'
    ? `${status}, waiting for the ${noun} of the workflow owner`
    : `${status}, waiting for the ${noun} of a person`
}

export interface OpenRunsWarning {
  heading: string
  items: { id: string; title: string; detail?: string; label: string }[]
  footer: string
}

export function openRunsWarning(
  activeVersion: number | null | undefined,
  runs: readonly WorkflowRun[],
  pageSize: number,
): OpenRunsWarning | null {
  if (activeVersion == null || runs.length === 0) return null
  const capped = runs.length >= pageSize
  const shown = runs.slice(0, OPEN_RUNS_SHOWN).map((run, index) => {
    const more = (run.waits_for?.length ?? 0) > 1 ? ' and more' : ''
    return {
      id: run.id,
      title: `Run ${index + 1}: ${startedBy(run)}, ${dateTime(run.created_at)}`,
      detail: `${waitText(run)}${more}`,
      label: `Open run ${index + 1}`,
    }
  })
  const rest = runs.length - shown.length
  return {
    heading: `Open runs of version ${activeVersion} will end: ${capped ? 'at least ' : ''}${pluralize(runs.length, 'run')}`,
    items:
      rest > 0
        ? [
            ...shown,
            { id: 'rest', title: `and ${rest}${capped ? '+' : ''} more`, label: 'Show open runs' },
          ]
        : shown,
    footer: `Activating marks every open run Failed (another version was activated). That does not pause the workflow, and what a run already did stays. A run that waits ends at its next check (every ${PERSON_WAIT_MINUTES} minutes by default, at most every hour) or when someone answers; that answer is not used. Test runs are not affected.`,
  }
}
