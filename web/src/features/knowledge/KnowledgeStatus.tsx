import { StatusMark, type StatusTone } from '../../patterns'

export function knowledgeStatus(mark: { tone: StatusTone; label: string }) {
  return {
    tone: mark.tone === 'waiting' ? ('paused' as const) : mark.tone,
    label: mark.label,
    glyph: true,
  }
}

export function KnowledgeStatus({ tone, label }: { tone: StatusTone; label: string }) {
  return (
    <span className="tw:inline-flex tw:min-w-0 tw:max-w-full" title={label}>
      <StatusMark {...knowledgeStatus({ tone, label })} />
    </span>
  )
}
