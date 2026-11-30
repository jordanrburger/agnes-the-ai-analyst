import { Note, pluralize, Timestamp } from '../../patterns'
import { lastDayText } from '../artifact-detail/accessEnds'
import {
  APPROVAL_STEP,
  blockersText,
  NOT_SAVEABLE,
  type LeftOut,
  type OutcomeLine,
} from './outcome'
import type { ShareCheck } from './useShareCheck'

export function LeftOutNote({
  people,
  onDismiss,
}: {
  people: readonly LeftOut[]
  onDismiss: (key: string) => void
}) {
  if (people.length === 0) return null
  return (
    <Note
      role="status"
      heading={
        people.some((p) => p.role)
          ? "Some people's access was not changed"
          : 'Some people were not added'
      }
      items={people.map((p) => ({
        id: p.key,
        tone: 'warn',
        title: p.role
          ? `${p.name} stays ${p.role}, needs data approval`
          : `${p.name} was not added, needs data approval`,
        detail: APPROVAL_STEP,
        onDismiss: () => onDismiss(p.key),
        dismissLabel: `Dismiss the note about ${p.name}`,
      }))}
    />
  )
}

export function AllowDataNote({
  count,
  onAllow,
  saveFirst = false,
}: {
  count: number
  onAllow: () => void
  saveFirst?: boolean
}) {
  if (count === 0) return null
  return (
    <Note
      tone="neutral"
      role="status"
      actions={saveFirst ? [] : [{ label: 'Allow data…', onClick: onAllow }]}
    >
      {pluralize(count, 'person needs', 'people need')} data approval.{' '}
      {saveFirst
        ? 'As an admin you can allow it after you save or undo your link changes.'
        : 'As an admin you can allow it.'}
    </Note>
  )
}

export function BlockedNote({
  check,
  linkPending,
  linkFirst = false,
}: {
  check: ShareCheck
  linkPending: boolean
  linkFirst?: boolean
}) {
  const text = check.data
    ? blockersText(
        check.data.blockers ?? [],
        check.data.refused === 'audience_exceeded' && !(linkFirst && linkPending),
      )
    : null
  if (!text) return null
  return (
    <Note tone="warn" role="status">
      {text}
      {linkPending && ' Link changes you have not saved yet are not part of this check.'}
    </Note>
  )
}

export function CheckFailedNote({ check }: { check: ShareCheck }) {
  if (!check.failed) return null
  return (
    <Note
      tone="neutral"
      icon="warn"
      role="status"
      actions={[{ label: 'Try again', onClick: check.retry }]}
    >
      We couldn't check who will see the live data. You can still save: saving checks it and tells
      you who was left out.
    </Note>
  )
}

export function AfterSaving({ text }: { text: string }) {
  return (
    <p role="status" className="tw:m-0">
      {text !== NOT_SAVEABLE && <strong>After saving: </strong>}
      {text}
    </p>
  )
}

export function OutcomeText({ line }: { line: OutcomeLine }) {
  return (
    <span
      className={`tw:block tw:text-xs tw:wrap-anywhere tw:whitespace-normal ${line.attention ? 'tw:font-semibold' : 'tw:text-muted-foreground'}`}
      style={line.attention ? { color: 'var(--ds-status-warn-ink)' } : undefined}
    >
      {line.text}
      {line.until && (
        <>
          {' '}
          <Timestamp value={line.until} label={`until ${lastDayText(line.until)}`} />
        </>
      )}
    </span>
  )
}
