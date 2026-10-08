// A connection to another service inside a settings area: a status you can read, the address
// and key it needs (a key is never shown again once saved), and a Test button with a plain
// result. Compact once it works; open while it still needs something. Saving runs the test
// by itself when it can, so "saved" and "working" are never confused.

import { Button, PasswordInput, Textarea, TextInput } from '@keboola/design'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ConfirmAction } from './ConfirmAction'
import { Tag } from './settingsParts'
import './patterns.css'

export type ConnectionTone = 'ok' | 'warn' | 'bad' | 'off'

/** Dispatched on a card's element to open it, e.g. when a link lands on it. */
export const openConnectionEvent = 'connection:open'

export interface ConnectionKey {
  label: string
  stored: boolean
  /** Set when the key can't be changed here (e.g. it comes from the server's environment). */
  lockedReason?: string
  multiline?: boolean
  placeholder?: string
  /** Shown under the field, e.g. "Applies after Agnes restarts". */
  hint?: string
  /** A plain reason the pasted value can't be right, checked before saving. */
  validate?: (value: string) => string | undefined
  /** Saves the key; resolves with a plain confirmation. */
  onSave: (value: string) => Promise<string>
  onRemove?: () => Promise<string>
  /** What removing the key does, for the confirmation. */
  removeNote?: string
}

/** A plain setting the connection needs, like its address; saved on its own. */
export interface ConnectionField {
  label: string
  value: string
  placeholder?: string
  hint?: string
  onSave: (value: string) => Promise<string>
}

export interface ConnectionTest {
  label?: string
  /** Why the test can't run yet; the button is disabled and this is shown instead. */
  blockedReason?: string
  run: () => Promise<{ ok: boolean; text: string }>
}

export interface ConnectionCardProps {
  /** Anchor id, so links like "#card-chat-section" land here. */
  id: string
  title: string
  about: string
  status: { tone: ConnectionTone; text: string }
  facts?: { label: string; value: ReactNode }[]
  fields?: ConnectionField[]
  keyField?: ConnectionKey
  test?: ConnectionTest
  /** Extra guidance inside the open card. */
  note?: ReactNode
  /** Starts open; defaults to open unless the status is ok. */
  defaultOpen?: boolean
}

const TONE: Record<ConnectionTone, 'ok' | 'warn' | 'danger' | 'muted'> = {
  ok: 'ok',
  warn: 'warn',
  bad: 'danger',
  off: 'muted',
}

type Result = { ok: boolean; text: string }

function FieldRow({ field, disabled }: { field: ConnectionField; disabled: boolean }) {
  const id = useId()
  const [value, setValue] = useState(field.value)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  useEffect(() => setValue(field.value), [field.value])
  const changed = value.trim() !== field.value
  return (
    <div className="connection__key">
      <label className="settings__label" htmlFor={id}>
        {field.label}
      </label>
      <div className="connection__key-row">
        <TextInput
          id={id}
          value={value}
          disabled={disabled || busy}
          placeholder={field.placeholder}
          onValueChange={(next: string) => {
            setValue(next)
            setResult(null)
          }}
        />
        <Button
          size="small"
          variant="outline"
          disabled={!changed || !value.trim() || disabled || busy}
          onClick={() => {
            setBusy(true)
            field.onSave(value.trim()).then(
              (text) => {
                setResult({ ok: true, text })
                setBusy(false)
              },
              (err: unknown) => {
                setResult({ ok: false, text: err instanceof Error ? err.message : String(err) })
                setBusy(false)
              },
            )
          }}
        >
          {busy ? 'Saving…' : 'Save'}
        </Button>
      </div>
      {field.hint && <p className="settings__hint">{field.hint}</p>}
      <p
        className={result?.ok === false ? 'settings__error' : 'connection__result'}
        role="status"
      >
        {result?.text}
      </p>
    </div>
  )
}

export function ConnectionCard({
  id,
  title,
  about,
  status,
  facts,
  fields,
  keyField,
  test,
  note,
  defaultOpen,
}: ConnectionCardProps) {
  const bodyId = useId()
  const fieldId = useId()
  const root = useRef<HTMLDivElement | null>(null)
  const [open, setOpen] = useState(defaultOpen ?? status.tone !== 'ok')
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState<'save' | 'remove' | 'test' | null>(null)
  const [message, setMessage] = useState<Result | null>(null)
  const [tested, setTested] = useState<Result | null>(null)
  const [asking, setAsking] = useState(false)
  const [testAfterSave, setTestAfterSave] = useState(false)

  // Arriving through a link to this card (e.g. from "Needs attention") opens it.
  useEffect(() => {
    if (window.location.hash === `#${id}`) setOpen(true)
    const el = root.current
    const openUp = () => setOpen(true)
    el?.addEventListener(openConnectionEvent, openUp)
    return () => el?.removeEventListener(openConnectionEvent, openUp)
  }, [id])

  const runTest = () => {
    if (!test || test.blockedReason) return
    setBusy('test')
    setTested(null)
    test.run().then(
      (result) => {
        setTested(result)
        // The result replaces a "saved, testing…" note; a refusal from saving stays.
        setMessage((m) => (m?.ok ? null : m))
        setBusy(null)
      },
      (err: unknown) => {
        setTested({ ok: false, text: err instanceof Error ? err.message : String(err) })
        setBusy(null)
      },
    )
  }

  // After a save, test as soon as the card has what the test needs.
  useEffect(() => {
    if (!testAfterSave || busy !== null || !test || test.blockedReason) return
    setTestAfterSave(false)
    runTest()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [testAfterSave, busy, test?.blockedReason])

  const act = async (kind: 'save' | 'remove', action: () => Promise<string>) => {
    setBusy(kind)
    setMessage(null)
    setTested(null)
    try {
      setMessage({ ok: true, text: await action() })
      setValue('')
      if (kind === 'save') setTestAfterSave(true)
    } catch (err) {
      setMessage({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(null)
      setAsking(false)
    }
  }

  const save = () => {
    if (!keyField) return
    const problem = keyField.validate?.(value.trim())
    if (problem) return setMessage({ ok: false, text: problem })
    void act('save', () => keyField.onSave(value.trim()))
  }

  const shown: { tone: ConnectionTone; text: string } = tested
    ? { tone: tested.ok ? 'ok' : 'bad', text: tested.ok ? 'Working' : 'Test failed' }
    : status

  return (
    <div className="connection" id={id} ref={root} data-open={open || undefined}>
      <div className="connection__head">
        <div className="connection__title">
          <strong>{title}</strong>
          <Tag tone={TONE[shown.tone]}>{shown.text}</Tag>
        </div>
        <Button
          variant="outline"
          size="small"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => {
            // A pasted key doesn't linger once the card is put away.
            if (open) setValue('')
            setOpen((o) => !o)
          }}
        >
          {open ? 'Hide' : shown.tone === 'ok' ? 'Manage' : 'Set up'}
        </Button>
      </div>
      <p className="connection__about">{about}</p>
      <div className="connection__body" id={bodyId} hidden={!open}>
        {note && <div className="connection__note">{note}</div>}
        {facts && facts.length > 0 && (
          <dl className="connection__facts">
            {facts.map((f) => (
              <div key={f.label}>
                <dt>{f.label}</dt>
                <dd>{f.value}</dd>
              </div>
            ))}
          </dl>
        )}
        {fields?.map((f) => <FieldRow key={f.label} field={f} disabled={busy !== null} />)}
        {keyField && (
          <div className="connection__key">
            <div className="connection__title">
              <label className="settings__label" htmlFor={fieldId}>
                {keyField.label}
              </label>
              <Tag tone={keyField.stored ? 'ok' : 'muted'}>
                {keyField.stored ? 'Saved' : 'Not set'}
              </Tag>
            </div>
            {keyField.lockedReason ? (
              <p className="settings__hint">{keyField.lockedReason}</p>
            ) : (
              <>
                <div className="connection__key-row">
                  {keyField.multiline ? (
                    <Textarea
                      id={fieldId}
                      value={value}
                      minRows={3}
                      disabled={busy !== null}
                      placeholder={keyField.placeholder}
                      onValueChange={(next: string) => setValue(next)}
                    />
                  ) : (
                    <PasswordInput
                      id={fieldId}
                      autoComplete="off"
                      value={value}
                      disabled={busy !== null}
                      placeholder={
                        keyField.placeholder ??
                        (keyField.stored ? 'Paste a new key to replace it' : 'Paste the key')
                      }
                      onValueChange={(next: string) => setValue(next)}
                    />
                  )}
                  <Button size="small" disabled={!value.trim() || busy !== null} onClick={save}>
                    {busy === 'save' ? 'Saving…' : keyField.stored ? 'Replace key' : 'Save key'}
                  </Button>
                </div>
                <p className="settings__hint">
                  {keyField.stored
                    ? 'The saved key is never shown again.'
                    : 'Saved keys are never shown again.'}
                  {keyField.hint && ` ${keyField.hint}`}
                </p>
                {keyField.stored && keyField.onRemove && (
                  <Button variant="inline" size="small" onClick={() => setAsking(true)}>
                    Remove key…
                  </Button>
                )}
              </>
            )}
          </div>
        )}
        {/* Always mounted, so screen readers announce what changes in it. */}
        <p
          className={message?.ok === false ? 'settings__error' : 'connection__result'}
          role="status"
          aria-live="polite"
        >
          {message?.text}
        </p>
        {test && (
          <div className="connection__test">
            <Button
              variant="outline"
              size="small"
              disabled={!!test.blockedReason || busy !== null}
              onClick={runTest}
            >
              {busy === 'test' ? 'Testing…' : (test.label ?? 'Test connection')}
            </Button>
            {test.blockedReason && <span className="settings__hint">{test.blockedReason}</span>}
            <span
              className="connection__result"
              data-ok={tested?.ok || undefined}
              role="status"
              aria-live="polite"
            >
              {tested && `${tested.ok ? '✓' : '✗'} ${tested.text}`}
            </span>
          </div>
        )}
      </div>
      {keyField?.onRemove && (
        <ConfirmAction
          open={asking}
          title={`Remove the ${keyField.label.toLowerCase()}?`}
          body={keyField.removeNote ?? `${title} stops working until a new key is added.`}
          confirmLabel="Remove key"
          busyLabel="Removing…"
          busy={busy === 'remove'}
          onCancel={() => setAsking(false)}
          onConfirm={() => {
            const remove = keyField.onRemove
            if (remove) void act('remove', remove)
          }}
        />
      )}
    </div>
  )
}
