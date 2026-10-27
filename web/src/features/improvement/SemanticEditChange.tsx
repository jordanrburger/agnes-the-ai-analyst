import { FactList } from '../../patterns'
import { wordDiff, type DiffLine } from '../../patterns/lineDiff'
import { semanticOpText, semanticProbeText } from './semantic-title'
import type { Proposal } from './types'

type SemanticEdit = NonNullable<Proposal['semantic']>

const ADDED_STYLE = {
  background: 'var(--ds-accent-success-bg)',
  color: 'var(--ds-accent-success-ink)',
  textDecoration: 'none',
}

const REMOVED_STYLE = {
  background: 'var(--ds-accent-danger-bg)',
  color: 'var(--ds-accent-danger-ink)',
}

export const textAfterApproval = (edit: SemanticEdit): string => {
  if (edit.op !== 'append_caveat') return edit.new_text
  const current = edit.current_text.trimEnd()
  return current ? `${current}\n${edit.new_text}` : edit.new_text
}

const Marked = ({ parts, side }: { parts: DiffLine[]; side: 'added' | 'removed' }) => (
  <span className="tw:whitespace-pre-wrap">
    {parts.map((part, n) => {
      if (part.kind === 'same') return part.text
      if (part.kind !== side) return null
      return side === 'added' ? (
        <ins key={n} style={ADDED_STYLE}>
          {part.text}
        </ins>
      ) : (
        <del key={n} style={REMOVED_STYLE}>
          {part.text}
        </del>
      )
    })}
  </span>
)

const plain = (text: string) => <span className="tw:whitespace-pre-wrap">{text || '–'}</span>

export const SemanticEditChange = ({ edit }: { edit: SemanticEdit }) => {
  const after = textAfterApproval(edit)
  const parts = edit.current_text ? wordDiff(edit.current_text, after) : null
  const probe = semanticProbeText(edit.probe_verdict, edit.probe_reason)
  return (
    <FactList
      facts={[
        { label: 'Change', value: semanticOpText(edit.op) },
        {
          label: 'Now',
          value: parts ? <Marked parts={parts} side="removed" /> : plain(edit.current_text),
        },
        {
          label: 'After approval',
          value: parts ? <Marked parts={parts} side="added" /> : plain(after),
        },
        ...(edit.base_text && edit.base_text !== edit.current_text
          ? [{ label: 'Source text', value: plain(edit.base_text) }]
          : []),
        ...(probe ? [{ label: 'Data check', value: probe }] : []),
        { label: 'Address', value: edit.address },
      ]}
    />
  )
}
