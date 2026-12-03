import type { OverflowMenuItem } from '../../patterns'

export interface AgentRowMenuInput {
  topicsOn: boolean
  onNewTopic: () => void
  onCopyTranscript: (() => void) | undefined
  rowItems: OverflowMenuItem[]
  agentItems: OverflowMenuItem[]
}

export function agentRowMenu(input: AgentRowMenuInput): OverflowMenuItem[] {
  const head: OverflowMenuItem[] = [
    ...(input.topicsOn ? [{ label: 'New topic', onSelect: input.onNewTopic }] : []),
    ...(input.onCopyTranscript
      ? [{ label: 'Copy transcript', onSelect: input.onCopyTranscript }]
      : []),
  ]
  const tail = [...input.rowItems, ...input.agentItems]
  return [
    ...head,
    ...tail.map((item, i) => (i === 0 && head.length > 0 ? { ...item, separator: true } : item)),
  ]
}
