import { Button, ButtonInline } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  diffLines,
  diffShape,
  FIELD_LABEL,
  fieldWords,
  lineDiff,
  shortValue,
  type CardAct,
  type OfferRecord,
  type PatchFields,
  type PatchKey,
  type TurnCard as TurnCardState,
  type UndoRecord,
} from './conversation'

export const OFFER_PEEK_LINES = 8

export interface TurnCardProps {
  card: TurnCardState
  current: PatchFields
  nameOf: (key: PatchKey, id: string) => string
  onAct: (act: CardAct) => void
}

const DIFF_TONE = {
  same: '',
  gap: 'tw:text-muted-foreground',
  add: 'tw:text-success',
  del: 'tw:text-destructive',
} as const

function Row({ mark, children }: { mark: string; children: ReactNode }) {
  return (
    <div className="tw:flex tw:gap-2">
      <span aria-hidden style={{ width: 16 }} className="tw:shrink-0 tw:text-muted-foreground">
        {mark}
      </span>
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-1">{children}</div>
    </div>
  )
}

const Source = ({ children }: { children: ReactNode }) => (
  <span className="tw:font-medium">{children}</span>
)

function UndoRow({
  undo,
  current,
  diffOpen,
  onAct,
}: {
  undo: UndoRecord
  current: PatchFields
  diffOpen: boolean
  onAct: TurnCardProps['onAct']
}) {
  const before = undo.fields.instructions
  const diff =
    undo.names.includes('instructions') && typeof before === 'string'
      ? lineDiff(before, current.instructions)
      : null
  const bare = diffShape(diff)
  const shape = bare && undo.names.length > 1 ? `instructions ${bare}` : bare
  return (
    <Row mark="✓">
      <p className="tw:m-0 tw:text-sm">
        Wrote {fieldWords(undo.names)}
        {undo.file && (
          <>
            {' '}
            from <Source>{undo.file}</Source>
          </>
        )}
        .{shape && <span className="tw:text-muted-foreground"> {shape}</span>}
      </p>
      <div className="tw:flex tw:gap-3">
        {shape && (
          <ButtonInline aria-expanded={diffOpen} onClick={() => onAct('diff')}>
            {diffOpen ? 'Hide the changes' : 'Show what changed'}
          </ButtonInline>
        )}
        <ButtonInline onClick={() => onAct('undo')}>Undo</ButtonInline>
      </div>
      {diffOpen && diff && (
        <pre
          tabIndex={0}
          role="region"
          aria-label="What changed"
          className="tw:m-0 tw:max-h-64 tw:overflow-auto tw:rounded-md tw:bg-muted tw:p-2 tw:font-mono tw:text-xs"
        >
          {diffLines(diff).map((line, index) => (
            <span key={index} className={`tw:block ${DIFF_TONE[line.kind]}`}>
              {line.text}
            </span>
          ))}
        </pre>
      )}
    </Row>
  )
}

function OfferRow({
  offer,
  peekOpen,
  nameOf,
  onAct,
}: {
  offer: OfferRecord
  peekOpen: boolean
  nameOf: TurnCardProps['nameOf']
  onAct: TurnCardProps['onAct']
}) {
  const what = fieldWords(offer.names)
  const proposed = offer.fields.instructions
  const text = typeof proposed === 'string' ? proposed : ''
  const lines = text ? text.split('\n') : []
  const long = lines.length > OFFER_PEEK_LINES
  const changes = offer.names.filter((key) => key !== 'instructions')
  return (
    <Row mark="?">
      <p className="tw:m-0 tw:text-sm">
        <Source>{offer.file || 'That file'}</Source> would rewrite {what}.
        {lines.length > 1 && (
          <span className="tw:text-muted-foreground"> {lines.length} lines</span>
        )}
      </p>
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        What’s there now stays until you choose.
      </p>
      {changes.length > 0 && (
        <ul className="tw:m-0 tw:pl-4 tw:text-xs tw:text-muted-foreground">
          {changes.map((key) => (
            <li key={key}>
              <Source>{FIELD_LABEL[key] ?? key}</Source>: {shortValue(offer.base[key], key, nameOf)}{' '}
              → {shortValue(offer.fields[key], key, nameOf)}
            </li>
          ))}
        </ul>
      )}
      {text && (!long || peekOpen) && (
        <pre
          tabIndex={0}
          role="region"
          aria-label="The proposed text"
          className="tw:m-0 tw:max-h-64 tw:overflow-auto tw:whitespace-pre-wrap tw:rounded-md tw:bg-muted tw:p-2 tw:text-xs"
        >
          {text}
        </pre>
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Button size="small" variant="primary" onClick={() => onAct('take')}>
          {offer.names.length > 1 ? 'Replace all' : `Replace ${what}`}
        </Button>
        <Button size="small" variant="secondary" onClick={() => onAct('keep')}>
          Keep current
        </Button>
        {long && (
          <ButtonInline aria-expanded={peekOpen} onClick={() => onAct('peek')}>
            {peekOpen ? 'Hide the text' : 'Show the text'}
          </ButtonInline>
        )}
      </div>
    </Row>
  )
}

function ShutRow({ offer, onAct }: { offer: OfferRecord; onAct: TurnCardProps['onAct'] }) {
  return (
    <Row mark="—">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {offer.viaUndo ? `Put ${fieldWords(offer.names)} back. ` : 'Kept what was there. '}
        {offer.file ? (
          <>
            The version from <Source>{offer.file}</Source>
          </>
        ) : (
          'That version'
        )}{' '}
        is still here.
      </p>
      <div className="tw:flex tw:gap-3">
        <ButtonInline onClick={() => onAct('show')}>Show it again</ButtonInline>
        <ButtonInline onClick={() => onAct('drop')}>Discard it</ButtonInline>
      </div>
    </Row>
  )
}

export function TurnCard({ card, current, nameOf, onAct }: TurnCardProps) {
  const { undo, offer } = card
  const open = offer && !offer.dismissed ? offer : null
  const shut = offer && offer.dismissed ? offer : null
  if (!undo && !offer) return null
  return (
    <div
      role="group"
      aria-label="What this turn did"
      className="tw:flex tw:flex-col tw:gap-3 tw:rounded-lg tw:bg-muted tw:p-3"
    >
      {undo && <UndoRow undo={undo} current={current} diffOpen={card.diffOpen} onAct={onAct} />}
      {open && <OfferRow offer={open} peekOpen={card.peekOpen} nameOf={nameOf} onAct={onAct} />}
      {shut && <ShutRow offer={shut} onAct={onAct} />}
      {open && (
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Changes the configuration on the right. Nothing is saved until you press Save.
        </p>
      )}
    </div>
  )
}
