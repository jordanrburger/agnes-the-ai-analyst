import { ButtonInline } from '@keboola/design'
import { EditorContent, useEditor } from '@tiptap/react'
import { useState } from 'react'
import { Segmented } from '../../patterns'
import type { BlockRow, ChangeSegment, CodeHunk } from './compare'
import { editorExtensions } from './extensions'
import { pluralWord } from '../../patterns/pluralize'

const COLLAPSE_AFTER = 5
const KEEP_AT_EDGES = 2

const TINT = {
  mine: {
    label: 'Only in your copy',
    background: 'var(--ds-accent-danger-bg)',
    line: 'var(--ds-accent-danger-line)',
    ink: 'var(--ds-accent-danger-ink)',
  },
  theirs: {
    label: 'Only in the newest version',
    background: 'var(--ds-accent-success-bg)',
    line: 'var(--ds-accent-success-line)',
    ink: 'var(--ds-accent-success-ink)',
  },
} as const

function Blocks({ blocks }: { blocks: string[] }) {
  return <ReadOnly markdown={blocks.join('\n\n')} />
}

function ReadOnly({ markdown }: { markdown: string }) {
  const editor = useEditor(
    {
      extensions: editorExtensions(),
      content: markdown,
      contentType: 'markdown',
      editable: false,
      editorProps: { attributes: { role: 'document', 'aria-label': 'Rendered text' } },
    },
    [markdown],
  )
  return <EditorContent editor={editor} />
}

function Tinted({ side, blocks }: { side: 'mine' | 'theirs'; blocks: string[] }) {
  const tint = TINT[side]
  return (
    <div
      style={{
        margin: '0 0 12px',
        padding: '8px 12px',
        borderLeft: `4px solid ${tint.line}`,
        borderRadius: 'var(--ds-radius-sm)',
        background: tint.background,
      }}
    >
      <div
        style={{
          margin: '0 0 6px',
          fontSize: 12,
          fontWeight: 600,
          letterSpacing: '.04em',
          textTransform: 'uppercase',
          color: tint.ink,
        }}
      >
        {tint.label}
      </div>
      <Blocks blocks={blocks} />
    </div>
  )
}

function Unchanged({ blocks }: { blocks: string[] }) {
  const [open, setOpen] = useState(false)
  if (open || blocks.length <= COLLAPSE_AFTER) return <Blocks blocks={blocks} />
  const hidden = blocks.length - KEEP_AT_EDGES * 2
  return (
    <>
      <Blocks blocks={blocks.slice(0, KEEP_AT_EDGES)} />
      <div style={{ margin: '0 0 12px' }}>
        <ButtonInline color="muted" onClick={() => setOpen(true)}>
          Show {hidden} unchanged {pluralWord(hidden, 'block')}
        </ButtonInline>
      </div>
      <Blocks blocks={blocks.slice(-KEEP_AT_EDGES)} />
    </>
  )
}

export function VisualDiff({ rows }: { rows: BlockRow[] }) {
  return (
    <div style={{ color: 'var(--ds-text-primary)' }}>
      {rows.map((row, index) =>
        row.kind === 'same' ? (
          <Unchanged key={index} blocks={row.blocks} />
        ) : (
          <Tinted key={index} side={row.kind} blocks={row.blocks} />
        ),
      )}
    </div>
  )
}

const LINE_STYLE = {
  mine: {
    background: 'var(--ds-accent-danger-bg)',
    color: 'var(--ds-accent-danger-ink)',
    mark: '- ',
  },
  theirs: {
    background: 'var(--ds-accent-success-bg)',
    color: 'var(--ds-accent-success-ink)',
    mark: '+ ',
  },
} as const

export function CodeDiff({ hunks }: { hunks: CodeHunk[] }) {
  return (
    <pre
      role="region"
      aria-label="Markdown differences"
      tabIndex={0}
      style={{
        margin: 0,
        padding: 12,
        overflowX: 'auto',
        fontFamily: 'var(--ds-font-mono, monospace)',
        fontSize: 13,
        lineHeight: 1.5,
        background: 'var(--ds-surface-sunken)',
        borderRadius: 'var(--ds-radius-md)',
      }}
    >
      {hunks.map((hunk, index) => (
        <div key={index} style={{ margin: '0 0 12px' }}>
          <div style={{ color: 'var(--ds-text-muted)' }}>{hunk.header}</div>
          {hunk.lines.map((line, at) => {
            const style =
              line.kind === 'removed'
                ? LINE_STYLE.mine
                : line.kind === 'added'
                  ? LINE_STYLE.theirs
                  : null
            return (
              <div
                key={at}
                style={style ? { background: style.background, color: style.color } : undefined}
              >
                {style ? style.mark : '  '}
                {line.text}
                {line.kind === 'added' && (
                  <span className="tw:sr-only"> (only in the newest version)</span>
                )}
                {line.kind === 'removed' && (
                  <span className="tw:sr-only"> (only in your copy)</span>
                )}
              </div>
            )
          })}
        </div>
      ))}
    </pre>
  )
}

export function PartsPicker({
  changes,
  taken,
  onToggle,
  onAll,
}: {
  changes: ChangeSegment[]
  taken: ReadonlySet<number>
  onToggle: (id: number, takeNew: boolean) => void
  onAll: (takeNew: boolean) => void
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
        <span style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>
          {taken.size} of {changes.length} taken from the newest version
        </span>
        <ButtonInline onClick={() => onAll(true)}>Take all</ButtonInline>
        <ButtonInline color="muted" onClick={() => onAll(false)}>
          Keep all mine
        </ButtonInline>
      </div>
      {changes.map((change, index) => {
        const takeNew = taken.has(change.id)
        return (
          <section
            key={change.id}
            aria-label={`Change ${index + 1} of ${changes.length}`}
            style={{
              border: '1px solid var(--ds-border)',
              borderRadius: 'var(--ds-radius-card)',
              padding: 12,
              display: 'flex',
              flexDirection: 'column',
              gap: 10,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <strong style={{ fontSize: 14 }}>
                Change {index + 1} of {changes.length}
              </strong>
              <Segmented
                type="single"
                size="small"
                aria-label={`Change ${index + 1}: which text to use`}
                value={takeNew ? 'theirs' : 'mine'}
                onValueChange={(next) => {
                  if (next === 'mine' || next === 'theirs') onToggle(change.id, next === 'theirs')
                }}
              >
                <Segmented.Item value="mine">Keep mine</Segmented.Item>
                <Segmented.Item value="theirs">Take the newest</Segmented.Item>
              </Segmented>
            </div>
            <PartsSide
              side="mine"
              chosen={!takeNew}
              markdown={change.mine}
              empty="Nothing here. Keeping this leaves the text out."
            />
            <PartsSide
              side="theirs"
              chosen={takeNew}
              markdown={change.theirs}
              empty="Nothing here. Taking this removes your text."
            />
          </section>
        )
      })}
    </div>
  )
}

function PartsSide({
  side,
  chosen,
  markdown,
  empty,
}: {
  side: 'mine' | 'theirs'
  chosen: boolean
  markdown: string
  empty: string
}) {
  const tint = TINT[side]
  return (
    <div
      style={{
        padding: '8px 12px',
        borderLeft: `4px solid ${chosen ? tint.line : 'var(--ds-border)'}`,
        borderRadius: 'var(--ds-radius-sm)',
        background: chosen ? tint.background : 'transparent',
        opacity: chosen ? 1 : 0.65,
      }}
    >
      <div
        style={{
          margin: '0 0 6px',
          fontSize: 12,
          fontWeight: 600,
          letterSpacing: '.04em',
          textTransform: 'uppercase',
          color: chosen ? tint.ink : 'var(--ds-text-muted)',
        }}
      >
        {side === 'mine' ? 'Your copy' : 'Newest version'}
        {chosen ? ' (used)' : ''}
      </div>
      {markdown.trim() === '' ? (
        <p style={{ margin: 0, fontSize: 13, color: 'var(--ds-text-muted)' }}>{empty}</p>
      ) : (
        <ReadOnly markdown={markdown} />
      )}
    </div>
  )
}
