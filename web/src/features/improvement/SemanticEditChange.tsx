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

const RETIRED_TEXT =
  'This edit is removed. Readers see the source text, or the other edits on it, again.'

const exactFacts = (edit: SemanticEdit) => {
  const after = textAfterApproval(edit)
  const parts = edit.current_text ? wordDiff(edit.current_text, after) : null
  return [
    { label: 'Change', value: semanticOpText(edit.op) },
    {
      label: 'Now',
      value: parts ? <Marked parts={parts} side="removed" /> : plain(edit.current_text),
    },
    {
      label: 'After approval',
      value: parts ? <Marked parts={parts} side="added" /> : plain(after),
    },
  ]
}

const changeFacts = (action: string, edit: SemanticEdit) => {
  if (action === 'retire')
    return [
      { label: 'Change', value: 'Remove this edit' },
      { label: 'Now', value: plain(edit.current_text) },
      { label: 'After approval', value: RETIRED_TEXT },
    ]
  if (edit.op === 'append_caveat' && action !== 'create')
    return [
      { label: 'Change', value: 'Replace a caveat' },
      { label: 'Now', value: plain(edit.current_text) },
      {
        label: 'New caveat',
        value: (
          <ins style={ADDED_STYLE} className="tw:whitespace-pre-wrap">
            {edit.new_text}
          </ins>
        ),
      },
    ]
  return exactFacts(edit)
}

export const SemanticEditChange = ({ action, edit }: { action: string; edit: SemanticEdit }) => {
  const probe = semanticProbeText(edit.probe_verdict, edit.probe_reason)
  return (
    <FactList
      facts={[
        ...changeFacts(action, edit),
        ...(edit.base_text && edit.base_text !== edit.current_text
          ? [{ label: 'Source text', value: plain(edit.base_text) }]
          : []),
        ...(probe ? [{ label: 'Data check', value: probe }] : []),
        { label: 'Address', value: edit.address },
      ]}
    />
  )
}
