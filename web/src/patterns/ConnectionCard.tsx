// A connection to another service inside a settings area: a status you can read, the address
// and key it needs (a key is never shown again once saved), and a Test button with a plain
// result. Compact unless something needs fixing. Saving runs the test
// by itself when it can, so "saved" and "working" are never confused.

import { Button, PasswordInput, Textarea, TextInput } from '@keboola/design'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ConfirmAction } from './ConfirmAction'
import { Tag } from './settingsParts'
import './patterns.css'

export type ConnectionTone = 'ok' | 'warn' | 'bad' | 'off'

/** The status text a connection uses when this server can't offer it at all. */
export const notAvailableText = 'Not available on this server'

/** Dispatched on a card's element to open it, e.g. when a link lands on it. */
export const openConnectionEvent = 'connection:open'

export interface ConnectionKey {
  label: string
  stored: boolean
  /** Replaces the row's "Saved" / "Not set" tag, e.g. "Waiting for the other key". */
  statusText?: string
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
  /** A short line next to the status, e.g. "checked 2 days ago by Dana". */
  statusNote?: string
  /** Told about every finished test, e.g. so it can be recorded. */
  onTested?: (result: { ok: boolean; text: string }) => void
  facts?: { label: string; value: ReactNode }[]
  fields?: ConnectionField[]
  keyField?: ConnectionKey
  /** Several keys under one status, e.g. a bot token and a signing secret. */
  keyFields?: ConnectionKey[]
  test?: ConnectionTest
  /** Extra guidance inside the open card. */
  note?: ReactNode
  /** Set when this server can't offer the connection at all: the card shows only why, quietly,
      with nothing to open or set up. */
  unavailable?: string
  /** Starts open; defaults to open only when something needs fixing (warn or bad). A connection
      that simply isn't set up stays compact with a "Set up" button. */
  defaultOpen?: boolean
}

const TONE: Record<ConnectionTone, 'ok' | 'warn' | 'danger' | 'muted'> = {
  ok: 'ok',
  warn: 'warn',
  bad: 'danger',
  off: 'muted',
}

type Result = { ok: boolean; text: string }

function FieldRow({
  field,
  disabled,
  onSaved,
}: {
  field: ConnectionField
  disabled: boolean
  onSaved: () => void
}) {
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
                onSaved()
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
      <p className="settings__hint">Saves right away.{field.hint && ` ${field.hint}`}</p>
      <p className={result?.ok === false ? 'settings__error' : 'connection__result'} role="status">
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
  statusNote,
  onTested,
  facts,
  fields,
  keyField,
  keyFields,
  test,
  note,
  unavailable,
  defaultOpen,
}: ConnectionCardProps) {
  const keys = keyFields ?? (keyField ? [keyField] : [])
  const bodyId = useId()
  const fieldId = useId()
  const root = useRef<HTMLDivElement | null>(null)
  const [open, setOpen] = useState(defaultOpen ?? (status.tone === 'warn' || status.tone === 'bad'))
  const [values, setValues] = useState<Record<number, string>>({})
  const [busy, setBusy] = useState<'save' | 'remove' | 'test' | null>(null)
  const [message, setMessage] = useState<Result | null>(null)
  const [tested, setTested] = useState<Result | null>(null)
  const [asking, setAsking] = useState<number | null>(null)
  const [testAfterSave, setTestAfterSave] = useState(false)

  // A problem that shows up after the card appeared (e.g. once its status loads) opens it,
  // unless the admin has already opened or closed it themselves.
  const touched = useRef(false)
  const needsFixing = status.tone === 'warn' || status.tone === 'bad'
  useEffect(() => {
    if (needsFixing && !touched.current) setOpen(true)
  }, [needsFixing])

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
        onTested?.(result)
        // The result replaces a "saved, testing…" note; a refusal from saving stays.
        setMessage((m) => (m?.ok ? null : m))
        setBusy(null)
      },
      (err: unknown) => {
        const failed = { ok: false, text: err instanceof Error ? err.message : String(err) }
        setTested(failed)
        onTested?.(failed)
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
      setValues({})
      if (kind === 'save') setTestAfterSave(true)
    } catch (err) {
      setMessage({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(null)
      setAsking(null)
    }
  }

  const save = (index: number) => {
    const key = keys[index]
    const value = (values[index] ?? '').trim()
    if (!key) return
    const problem = key.validate?.(value)
    if (problem) return setMessage({ ok: false, text: problem })
    void act('save', () => key.onSave(value))
  }
  const removing = asking === null ? undefined : keys[asking]

  const shown: { tone: ConnectionTone; text: string } = tested
    ? { tone: tested.ok ? 'ok' : 'bad', text: tested.ok ? 'Working' : 'Test failed' }
    : status

  if (unavailable !== undefined || status.text === notAvailableText)
    return (
      <div className="connection" id={id} ref={root} data-unavailable>
        <div className="connection__head">
          <div className="connection__title">
            <strong>{title}</strong>
            <Tag tone="muted">{notAvailableText}</Tag>
          </div>
        </div>
        <p className="connection__about">{about}</p>
        {unavailable ? (
          <p className="settings__hint">{unavailable}</p>
        ) : (
          note && <div className="connection__note">{note}</div>
        )}
      </div>
    )

  return (
    <div className="connection" id={id} ref={root} data-open={open || undefined}>
      <div className="connection__head">
        <div className="connection__title">
          <strong>{title}</strong>
          <Tag tone={TONE[shown.tone]}>{shown.text}</Tag>
          {tested ? (
            <span className="settings__hint">just now</span>
          ) : (
            statusNote && <span className="settings__hint">{statusNote}</span>
          )}
        </div>
        <Button
          variant="outline"
          size="small"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => {
            // A pasted key doesn't linger once the card is put away.
            touched.current = true
            if (open) {
              setValues({})
              // Putting the card away cancels a test still waiting to run.
              setTestAfterSave(false)
            }
            setOpen((o) => !o)
          }}
        >
          {open
            ? 'Hide'
            : shown.tone === 'warn' || shown.tone === 'bad'
              ? 'Fix'
              : shown.tone === 'ok' ||
                  keys.some((k) => k.stored) ||
                  (fields ?? []).some((f) => f.value.trim())
                ? 'Manage'
                : 'Set up'}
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
        {fields?.map((f) => (
          <FieldRow
            key={f.label}
            field={f}
            disabled={busy !== null}
            onSaved={() => {
              // A changed address or ID is a new connection: test it as soon as it can be.
              setTested(null)
              setTestAfterSave(true)
            }}
          />
        ))}
        {keys.map((key, index) => {
          const value = values[index] ?? ''
          const inputId = `${fieldId}-${index}`
          const setValue = (next: string) => setValues((v) => ({ ...v, [index]: next }))
          return (
            <div className="connection__key" key={key.label}>
              <div className="connection__title">
                <label className="settings__label" htmlFor={inputId}>
                  {key.label}
                </label>
                <Tag tone={key.stored ? 'ok' : 'muted'}>
                  {key.statusText ?? (key.stored ? 'Saved' : 'Not set')}
                </Tag>
              </div>
              {key.lockedReason ? (
                <p className="settings__hint">{key.lockedReason}</p>
              ) : (
                <>
                  <div className="connection__key-row">
                    {key.multiline ? (
                      <Textarea
                        id={inputId}
                        value={value}
                        minRows={3}
                        disabled={busy !== null}
                        placeholder={key.placeholder}
                        onValueChange={setValue}
                      />
                    ) : (
                      <PasswordInput
                        id={inputId}
                        autoComplete="off"
                        value={value}
                        disabled={busy !== null}
                        placeholder={
                          key.placeholder ??
                          (key.stored ? 'Paste a new key to replace it' : 'Paste the key')
                        }
                        onValueChange={setValue}
                      />
                    )}
                    <Button
                      size="small"
                      disabled={!value.trim() || busy !== null}
                      onClick={() => save(index)}
                    >
                      {busy === 'save' ? 'Saving…' : key.stored ? 'Replace key' : 'Save key'}
                    </Button>
                  </div>
                  <p className="settings__hint">
                    {key.stored
                      ? 'The saved key is never shown again.'
                      : 'Saved keys are never shown again.'}
                    {key.hint && ` ${key.hint}`}
                  </p>
                  {key.stored && key.onRemove && (
                    <Button
                      variant="inline"
                      size="small"
                      aria-label={
                        keys.length > 1 ? `Remove the ${key.label.toLowerCase()}…` : undefined
                      }
                      onClick={() => setAsking(index)}
                    >
                      Remove key…
                    </Button>
                  )}
                </>
              )}
            </div>
          )
        })}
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
      {keys.some((k) => k.onRemove) && (
        <ConfirmAction
          open={asking !== null}
          title={`Remove the ${removing?.label.toLowerCase() ?? 'key'}?`}
          body={removing?.removeNote ?? `${title} stops working until a new key is added.`}
          confirmLabel="Remove key"
          busyLabel="Removing…"
          busy={busy === 'remove'}
          onCancel={() => setAsking(null)}
          onConfirm={() => {
            const remove = removing?.onRemove
            if (remove) void act('remove', remove)
          }}
        />
      )}
    </div>
  )
}
