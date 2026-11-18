import type { ToolPart } from './model'
import { REFUSED_STEP, STEP_APPROVAL } from './approvalView'
import { stepLabels } from './stepLabels'
import { pluralize } from '../../patterns/pluralize'

export const SLOW_MS = 2000

export const WAITING_FOR_OK = 'Waiting for your OK'

export const hasFailedStep = (parts: readonly ToolPart[]) => failedCount(parts) > 0

export const seconds = (ms: number) => `${Math.max(1, Math.round(ms / 1000))}s`

export type StepVariant = 'processing' | 'success' | 'error' | 'dismissed'

export const refusedLine = (part: ToolPart): string | undefined =>
  part.approval && part.state === 'output-error' ? REFUSED_STEP[part.approval] : undefined

export const stepVariant = (part: ToolPart, live: boolean): StepVariant => {
  if (part.stopped || refusedLine(part)) return 'dismissed'
  if (part.state === 'output-error') return 'error'
  if (part.state === 'output-available') return 'success'
  return live ? 'processing' : 'dismissed'
}

const elapsedOf = (part: ToolPart, now: number) =>
  part.startedAt ? (part.endedAt ?? now) - part.startedAt : 0

export const stepMeta = (part: ToolPart, live: boolean, now: number): string => {
  const elapsed = elapsedOf(part, now)
  return [
    elapsed >= SLOW_MS ? seconds(elapsed) : '',
    part.stopped
      ? 'Stopped'
      : stepVariant(part, live) === 'dismissed' && !refusedLine(part)
        ? 'did not finish'
        : '',
  ]
    .filter(Boolean)
    .join(' · ')
}

const retriedCount = (parts: readonly ToolPart[]) => {
  const open: ToolPart[] = []
  let retried = 0
  for (const part of parts) {
    if (part.state === 'output-error' && !part.stopped && !refusedLine(part)) open.push(part)
    if (part.state !== 'output-available') continue
    const index = open.map((failed) => failed.tool).lastIndexOf(part.tool)
    if (index === -1) continue
    open.splice(index, 1)
    retried += 1
  }
  return retried
}

export const failedCount = (parts: readonly ToolPart[]) =>
  parts.filter((p) => p.state === 'output-error' && !p.stopped && !refusedLine(p)).length

export const runLabel = (
  parts: readonly ToolPart[],
  live: boolean,
  now: number,
  recovered: boolean,
): string => {
  const active = live ? parts.filter((p) => p.state === 'input-available').at(-1) : undefined
  if (active) {
    const since = elapsedOf(active, now)
    const present = stepLabels(active.tool, active.args).present
    if (active.approval === 'waiting') return WAITING_FOR_OK
    const timed = since >= SLOW_MS ? `${present} · ${seconds(since)}` : present
    return parts.length > 1 ? `${timed} · ${parts.length} steps so far` : timed
  }
  const last = live && parts.length > 1 ? parts.at(-1) : undefined
  if (last) return `${stepLabels(last.tool, last.args).past} · ${parts.length} steps so far`
  const only = parts.length === 1 ? parts[0] : undefined
  if (only) {
    const past = stepLabels(only.tool, only.args).past
    if (only.stopped) return `${past} · Stopped`
    const refused = refusedLine(only)
    if (refused) return refused
    return only.approval ? `${past} · ${STEP_APPROVAL[only.approval]}` : past
  }
  return [`${parts.length} steps`, ...runOutcome(parts, live, recovered)].join(' · ')
}

const runOutcome = (parts: readonly ToolPart[], live: boolean, recovered: boolean): string[] => {
  const failed = failedCount(parts)
  const retried = retriedCount(parts)
  const stopped = parts.filter(
    (p) => stepVariant(p, live) === 'dismissed' && !refusedLine(p),
  ).length
  const refused = parts.filter((p) => refusedLine(p)).length
  const outcome =
    failed > 0 && !recovered
      ? [`${failed} didn't work`]
      : [
          retried > 0 ? `${retried} retried` : '',
          failed - retried > 0 ? `${failed - retried} didn't work` : '',
        ]
  return [
    ...outcome,
    stopped > 0 ? `${stopped} stopped` : '',
    refused > 0 ? `${refused} not done` : '',
  ].filter(Boolean)
}

export const runVariant = (
  parts: readonly ToolPart[],
  live: boolean,
  recovered: boolean,
): StepVariant => {
  const variants = parts.map((p) => stepVariant(p, live))
  if (variants.includes('processing')) return 'processing'
  if (variants.includes('error') && !recovered) return 'error'
  if (variants.includes('dismissed')) return 'dismissed'
  return 'success'
}

export const runFooter = (parts: readonly ToolPart[], live: boolean, recovered: boolean) => {
  const failed = failedCount(parts)
  if (live || recovered || failed === 0) return null
  return failed === parts.length
    ? "These steps didn't work. If the answer is missing something, ask again."
    : "Some of these steps didn't work. If the answer is missing something, ask again."
}

const GENERIC_STEP = 'Ran a command'
const SUMMARY_GROUPS = 2

const isGenericStep = (part: ToolPart) => stepLabels(part.tool, part.args).past === GENERIC_STEP

const countedLabel = (label: string, count: number) =>
  count > 1 ? `${label} ${count} times` : label

const moreSteps = (count: number) => pluralize(count, 'more step', 'more steps')

export const stepsSummary = (parts: readonly ToolPart[], recovered: boolean): string => {
  const refused = parts.length === 1 && parts[0] ? refusedLine(parts[0]) : undefined
  if (refused) return refused
  const named = parts.filter((part) => part.state === 'output-available' && !isGenericStep(part))
  const groups = new Map<string, number>()
  for (const part of named) {
    const past = stepLabels(part.tool, part.args).past
    groups.set(past, (groups.get(past) ?? 0) + 1)
  }
  const shown = [...groups].slice(0, SUMMARY_GROUPS)
  const shownCount = shown.reduce((sum, [, count]) => sum + count, 0)
  const rest = parts.length - shownCount
  const head =
    shown.length === 0
      ? `Worked through ${pluralize(parts.length, 'step')}`
      : [
          shown.map(([label, count]) => countedLabel(label, count)).join(', '),
          rest > 0 ? moreSteps(rest) : '',
        ]
          .filter(Boolean)
          .join(' · ')
  return [head, ...runOutcome(parts, false, recovered)].join(' · ')
}

export const progressLine = (
  parts: readonly ToolPart[],
  live: boolean,
  now: number,
  recovered: boolean,
): string => {
  const active = live ? parts.filter((p) => p.state === 'input-available').at(-1) : undefined
  if (!active) return stepsSummary(parts, recovered)
  if (active.approval === 'waiting') {
    return `${stepLabels(active.tool, active.args).present} · ${STEP_APPROVAL.waiting}`
  }
  const present = isGenericStep(active) ? 'Working' : stepLabels(active.tool, active.args).present
  const since = elapsedOf(active, now)
  return since >= SLOW_MS ? `${present}… · ${seconds(since)}` : `${present}…`
}
