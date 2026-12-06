import { allStepNames, humanize, isObj, scheduleText, type StepTitles } from './present'
import { pluralize } from '../../patterns/pluralize'
import type { Definition } from './types'
import { currentBrand } from '../../brand'
import { dateTime } from '../../patterns/moment'
import { workflowPage, workflowRunHref } from './paths'
import { runMark, startedBy } from './runs'
import type { ActivationImpact } from './types'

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

type ImpactRun = ActivationImpact['runs'][number]

function waitText(run: ImpactRun): string {
  const status = runMark({ state: run.state, cancel_requested_at: null }).label
  const wait = run.waits_for[0]
  if (!wait) return status
  if (wait.who === 'agent') return `${status}, waiting for an agent's approval`
  const noun = wait.kind === 'question' ? 'answer' : 'approval'
  if (wait.you) return `${status}, waiting for your ${noun}`
  if (wait.name) return `${status}, waiting for ${wait.name}'s ${noun}`
  return wait.who === 'owner'
    ? `${status}, waiting for the ${noun} of the workflow owner`
    : `${status}, waiting for the ${noun} of a person`
}

function runTitle(run: ImpactRun): string {
  const when = dateTime(run.created_at)
  if (run.nested) return `Run of ${run.calling_workflow?.title ?? 'another workflow'}, ${when}`
  const kind = run.mode === 'test' ? 'Test run' : 'Live run'
  return `${kind}: ${startedBy({ ...run, started_from: null })}, ${when}`
}

export interface OpenRunItem {
  id: string
  title: string
  detail?: string
  label: string
  tone: 'warn' | 'neutral'
  href: string | null
}

export interface OpenRunsBlock {
  heading: string
  items: OpenRunItem[]
  footer: string
}

export interface OpenRunsWarning {
  willEnd: OpenRunsBlock | null
  staysOpen: OpenRunsBlock | null
}

export function openRunsWarning(
  impact: ActivationImpact | null | undefined,
  workflowId: string,
  instance?: boolean | null,
): OpenRunsWarning | null {
  if (!impact || impact.runs.length === 0) return null
  const ending = impact.runs.filter((run) => !run.unsettled)
  const unsettled = impact.runs.filter((run) => run.unsettled)
  const item = (run: ImpactRun, position: number, tone: 'warn' | 'neutral'): OpenRunItem => {
    const more = run.waits_for.length > 1 ? ' and more' : ''
    const inside = run.nested ? ', inside this workflow' : ''
    return {
      id: run.id,
      title: runTitle(run),
      detail: run.unsettled
        ? 'Not sure the last action was sent. It stays open until someone settles it.'
        : `${waitText(run)}${inside}${more}`,
      label: `Open run ${position}`,
      tone,
      href: run.nested
        ? run.calling_workflow
          ? workflowRunHref(run.calling_workflow.id, run.id)
          : null
        : workflowRunHref(workflowId, run.id, instance),
    }
  }
  const listed = (
    runs: ImpactRun[],
    first: number,
    tone: 'warn' | 'neutral',
    restId: string,
    restStatus: string,
  ): OpenRunItem[] => {
    const calling = runs.filter((run) => run.nested)
    const own = runs.filter((run) => !run.nested)
    const shownOwn = own.slice(0, OPEN_RUNS_SHOWN)
    const items = [...calling, ...shownOwn].map((run, index) => item(run, first + index, tone))
    const rest = own.length - shownOwn.length
    if (rest > 0)
      items.push({
        id: restId,
        title: `and ${rest}${impact.capped ? '+' : ''} more of this workflow's runs`,
        label: 'Show open runs',
        tone: 'neutral',
        href: `${workflowPage(workflowId, instance)}?tab=runs&status=${restStatus}`,
      })
    return items
  }
  const endItems = listed(ending, 1, 'warn', 'rest', 'running,needs_you')
  const version = impact.version_number
  const endNotes: string[] = []
  if (ending.some((run) => !run.nested))
    endNotes.push(
      `A run of this workflow is marked Failed because another version was activated. That does not pause the workflow, and what it already did stays. A run that waits ends at its next check (every ${PERSON_WAIT_MINUTES} minutes by default, at most every hour) or when someone answers; that answer is not used.`,
    )
  if (ending.some((run) => run.mode === 'test'))
    endNotes.push(`A test run of version ${version} ends too.`)
  if (ending.some((run) => run.nested))
    endNotes.push(
      'A run of another workflow that waits inside this one fails at its next check, because this workflow is no longer active at the version that workflow was activated with.',
    )
  if (ending.some((run) => run.nested && run.mode === 'live'))
    endNotes.push('That failure of a live run counts toward pausing that other workflow.')
  endNotes.push('Tests of other saved versions are not affected.')
  const atLeast = impact.capped ? 'at least ' : ''
  return {
    willEnd:
      ending.length > 0
        ? {
            heading: `Open runs of version ${version} will end: ${atLeast}${pluralize(ending.length, 'run')}`,
            items: endItems,
            footer: endNotes.join(' '),
          }
        : null,
    staysOpen:
      unsettled.length > 0
        ? {
            heading: `Stays open until settled: ${pluralize(unsettled.length, 'run')}`,
            items: listed(unsettled, ending.length + 1, 'neutral', 'rest-unsettled', 'needs_you'),
            footer: 'Activating does not end a run while an action of it has an unknown outcome.',
          }
        : null,
  }
}
