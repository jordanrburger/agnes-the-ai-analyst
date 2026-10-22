import type { ToolPart } from './model'
import { stepLabels } from './stepLabels'

export const SLOW_MS = 2000

export const seconds = (ms: number) => `${Math.max(1, Math.round(ms / 1000))}s`

export type StepVariant = 'processing' | 'success' | 'error' | 'dismissed'

export const stepVariant = (part: ToolPart, live: boolean): StepVariant => {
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
    stepVariant(part, live) === 'dismissed' ? 'did not finish' : '',
  ]
    .filter(Boolean)
    .join(' · ')
}

const retriedCount = (parts: readonly ToolPart[]) =>
  parts.filter(
    (p, i) =>
      p.state === 'output-error' &&
      parts
        .slice(i + 1)
        .some((later) => later.tool === p.tool && later.state === 'output-available'),
  ).length

export const failedCount = (parts: readonly ToolPart[]) =>
  parts.filter((p) => p.state === 'output-error').length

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
    return since >= SLOW_MS ? `${present} · ${seconds(since)}` : present
  }
  const only = parts.length === 1 ? parts[0] : undefined
  if (only) return stepLabels(only.tool, only.args).past
  const failed = failedCount(parts)
  const retried = retriedCount(parts)
  const stopped = parts.filter((p) => stepVariant(p, live) === 'dismissed').length
  const outcome =
    failed > 0 && !recovered
      ? [`${failed} failed`]
      : [
          retried > 0 ? `${retried} retried` : '',
          failed - retried > 0 ? `${failed - retried} failed` : '',
        ]
  return [`${parts.length} steps`, ...outcome, stopped > 0 ? `${stopped} stopped` : '']
    .filter(Boolean)
    .join(' · ')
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
