import type { ToolPart } from './model'
import { REFUSED_STEP, STEP_APPROVAL } from './approvalView'
import { stepLabels, type StepLabels } from './stepLabels'
import { errorLine, notConnectedTarget, sentToCard } from './toolText'
import { pluralize } from '../../patterns/pluralize'

export const SLOW_MS = 2000

export const WAITING_FOR_OK = 'Waiting for your OK below'

export const MISSING_TABLE_STEP = "Looked for a table that isn't here"

const MISSING_TABLE =
  /\b(table|view)\b[^\n]*\b(does not exist|doesn't exist|not found)\b|\bno such table\b|\bunknown table\b/i

export const CARD_STEP = 'Asked for your OK'

export const partLabels = (part: ToolPart): StepLabels => {
  const labels = stepLabels(part.tool, part.args)
  if (part.state === 'output-available' && sentToCard(part.result))
    return { present: labels.present, past: CARD_STEP }
  if (part.state !== 'output-error' || !MISSING_TABLE.test(errorLine(part.result, false)))
    return labels
  return { present: labels.present, past: MISSING_TABLE_STEP }
}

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

const runDuration = (parts: readonly ToolPart[]): string => {
  const starts = parts.flatMap((part) => (part.startedAt ? [part.startedAt] : []))
  const ends = parts.flatMap((part) => (part.endedAt ? [part.endedAt] : []))
  if (starts.length === 0 || ends.length !== parts.length) return ''
  const took = Math.max(...ends) - Math.min(...starts)
  return took >= 1000 ? seconds(took) : ''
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

export interface RunHeader {
  label: string
  problem: string
}

const failedProblem = (failed: number, counted: boolean) =>
  failed === 0 ? '' : counted ? `${failed} didn't work` : "didn't work"

export const runHeader = (
  parts: readonly ToolPart[],
  live: boolean,
  now: number,
  recovered: boolean,
): RunHeader => {
  const active = live ? parts.filter((p) => p.state === 'input-available').at(-1) : undefined
  if (active) {
    if (active.approval === 'waiting') return { label: WAITING_FOR_OK, problem: '' }
    const since = elapsedOf(active, now)
    const present = partLabels(active).present
    const timed = since >= SLOW_MS ? `${present} · ${seconds(since)}` : present
    return {
      label: parts.length > 1 ? `${timed} · ${parts.length} steps so far` : timed,
      problem: '',
    }
  }
  const last = live && parts.length > 1 ? parts.at(-1) : undefined
  if (last)
    return { label: `${partLabels(last).present} · ${parts.length} steps so far`, problem: '' }
  const only = parts.length === 1 ? parts[0] : undefined
  if (only) {
    const past = partLabels(only).past
    if (only.stopped) return { label: `${past} · Stopped`, problem: '' }
    const refused = refusedLine(only)
    if (refused) return { label: refused, problem: '' }
    return {
      label: only.approval ? `${past} · ${STEP_APPROVAL[only.approval]}` : past,
      problem: failedProblem(failedCount(parts), false),
    }
  }
  const outcome = runOutcome(parts, live, recovered)
  const took = runDuration(parts)
  return {
    label: [`${parts.length} steps`, ...outcome.rest, ...(took ? [took] : [])].join(' · '),
    problem: outcome.problem,
  }
}

export const runLabel = (
  parts: readonly ToolPart[],
  live: boolean,
  now: number,
  recovered: boolean,
): string => {
  const { label, problem } = runHeader(parts, live, now, recovered)
  return [label, problem].filter(Boolean).join(' · ')
}

const runOutcome = (
  parts: readonly ToolPart[],
  live: boolean,
  recovered: boolean,
): { rest: string[]; problem: string } => {
  const failed = failedCount(parts)
  const retried = failed > 0 && !recovered ? 0 : retriedCount(parts)
  const stopped = parts.filter(
    (p) => stepVariant(p, live) === 'dismissed' && !refusedLine(p),
  ).length
  const refused = parts.filter((p) => refusedLine(p)).length
  return {
    rest: [
      retried > 0 ? `${retried} retried` : '',
      stopped > 0 ? `${stopped} stopped` : '',
      refused > 0 ? `${refused} not done` : '',
    ].filter(Boolean),
    problem: failedProblem(failed - retried, true),
  }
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

const footerLine = (parts: readonly ToolPart[], failed: number) =>
  failed === parts.length
    ? "These steps didn't work. If the answer is missing something, ask again."
    : "Some of these steps didn't work. If the answer is missing something, ask again."

export const groupFooter = (
  all: readonly ToolPart[],
  live: boolean,
  recovered = false,
): string | null => {
  const parts = all.filter((part) => notConnectedTarget(part.result) === null)
  const failed = failedCount(parts)
  if (live || recovered || failed === 0) return null
  return footerLine(parts, failed)
}

export interface StepRowGroup {
  key: string
  parts: readonly ToolPart[]
}

const rowKey = (part: ToolPart, live: boolean) => {
  const variant = stepVariant(part, live)
  if (variant === 'processing' || part.stopped) return null
  return [
    variant,
    refusedLine(part) ?? partLabels(part).past,
    part.approval ?? '',
    variant === 'error' ? errorLine(part.result) : '',
  ].join('|')
}

export const stepRowGroups = (parts: readonly ToolPart[], live: boolean): StepRowGroup[] =>
  parts
    .reduce<{ key: string | null; group: StepRowGroup }[]>((out, part) => {
      const key = rowKey(part, live)
      const last = out.at(-1)
      if (key !== null && last?.key === key) {
        return [
          ...out.slice(0, -1),
          { key, group: { ...last.group, parts: [...last.group.parts, part] } },
        ]
      }
      return [...out, { key, group: { key: part.tool_use_id, parts: [part] } }]
    }, [])
    .map((entry) => entry.group)

export const repeatMeta = (count: number) => (count > 1 ? pluralize(count, 'time') : '')

const GENERIC_STEP = 'Ran a command'
const GENERIC_RUNNING = 'Running a command'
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
    const past = partLabels(part).past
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
  const outcome = runOutcome(parts, false, recovered)
  return [head, ...outcome.rest, outcome.problem].filter(Boolean).join(' · ')
}

export const progressLine = (
  parts: readonly ToolPart[],
  live: boolean,
  now: number,
  recovered: boolean,
): string => {
  const active = live ? parts.filter((p) => p.state === 'input-available').at(-1) : undefined
  if (!active) return stepsSummary(parts, recovered)
  if (active.approval === 'waiting') return WAITING_FOR_OK
  const running = partLabels(active).present
  const present = running === GENERIC_RUNNING ? 'Working' : running
  const since = elapsedOf(active, now)
  return since >= SLOW_MS ? `${present}… · ${seconds(since)}` : `${present}…`
}
