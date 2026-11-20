import type { FlowProblem } from '../../../patterns/flowLayout'
import { pluralize } from '../../../patterns/pluralize'
import { plainMessage } from '../definitionCheck'
import { nodeForIssue, type DiagramModel } from '../diagram'
import { stepKind, type Obj } from '../present'
import type { EditorCatalogue, EditIssue } from '../types'
import { catalogueKind, fieldKeys } from './fields'

export interface PlacedIssue {
  id: string
  text: string
  node: string | null
  step: string | null
  key: string
  atField: boolean
}

const NONE: readonly string[] = []

export function sentence(text: string): string {
  const trimmed = text.trim()
  if (trimmed === '') return trimmed
  const head = trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
  return /[.!?]$/.test(head) ? head : `${head}.`
}

function dotted(path: string): string {
  return path.replace(/\[(\d+)\]/g, '.$1').replace(/^\./, '')
}

export function placeIssues(
  model: DiagramModel,
  issues: readonly EditIssue[],
  steps: ReadonlyMap<string, Obj>,
  catalogue: EditorCatalogue | undefined,
): PlacedIssue[] {
  return issues.map((issue, index) => {
    const node = nodeForIssue(model, issue.path)
    const meta = node ? model.info.get(node) : undefined
    const step = meta?.stepKey ?? null
    const at = meta?.validatorPath
    const key =
      at !== undefined
        ? dotted(issue.path.slice(at.length))
        : issue.path === '(root)'
          ? ''
          : dotted(issue.path)
    const body = step ? steps.get(step) : undefined
    const kind = step === null ? null : body ? catalogueKind(stepKind(body)) : undefined
    const keys = catalogue && kind !== undefined ? fieldKeys(catalogue, kind) : []
    return {
      id: `${index}:${issue.code}:${issue.path}`,
      text: sentence(plainMessage(issue)),
      node: step === null ? null : node,
      step,
      key,
      atField: key !== '' && keys.some((pattern) => pattern.test(key)),
    }
  })
}

export function problemsAt(
  placed: readonly PlacedIssue[],
  step: string | null,
  key: string,
): readonly string[] {
  const found = placed
    .filter(
      (entry) =>
        entry.step === step &&
        entry.atField &&
        (entry.key === key || entry.key.startsWith(`${key}.`)),
    )
    .map((entry) => entry.text)
  return found.length > 0 ? found : NONE
}

export function problemMarks(
  model: DiagramModel,
  placed: readonly PlacedIssue[],
): Record<string, FlowProblem> {
  const counts = new Map<string, number>()
  const start = model.nodes[0]?.id
  for (const entry of placed) {
    const node = entry.node ?? (entry.atField && start ? start : null)
    if (node) counts.set(node, (counts.get(node) ?? 0) + 1)
  }
  return Object.fromEntries(
    [...counts].map(([node, count]) => [node, { count, label: pluralize(count, 'problem') }]),
  )
}
