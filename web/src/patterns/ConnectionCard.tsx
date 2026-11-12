import { Button, PasswordInput, Textarea, TextInput } from '@keboola/design'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ConfirmAction } from './ConfirmAction'
import { StatusMark } from './StatusMark'
import type { StatusTone } from './statusWords'
import './patterns.css'

export type ConnectionTone = 'ok' | 'warn' | 'bad' | 'off'

export const notAvailableText = 'Not available on this server'

export const openConnectionEvent = 'connection:open'

export interface ConnectionKey {
  label: string
  stored: boolean
  statusText?: string
  lockedReason?: string
  multiline?: boolean
  placeholder?: string
  hint?: string
  validate?: (value: string) => string | undefined
  onSave: (value: string) => Promise<string>
  onRemove?: () => Promise<string>
  removeNote?: string
}

export interface ConnectionField {
  label: string
  value: string
  placeholder?: string
  hint?: string
  allowEmpty?: boolean
  onSave: (value: string) => Promise<string>
}

export interface ConnectionTest {
  label?: string
  blockedReason?: string
  run: () => Promise<{ ok: boolean; text: string }>
}

export interface ConnectionCardProps {
  id: string
  title: string
  about: string
  status: { tone: ConnectionTone; text: string }
  statusNote?: string
  onTested?: (result: { ok: boolean; text: string }) => void
  outdated?: boolean
  facts?: { label: string; value: ReactNode }[]
  fields?: ConnectionField[]
  keyField?: ConnectionKey
  keyFields?: ConnectionKey[]
  test?: ConnectionTest
  note?: ReactNode
  actions?: ReactNode
  footer?: ReactNode
  unavailable?: string
  defaultOpen?: boolean
}

const TONE: Record<ConnectionTone, StatusTone> = {
  ok: 'ready',
  warn: 'needs-you',
  bad: 'failed',
  off: 'paused',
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
          variant="secondary"
          disabled={!changed || (!value.trim() && !field.allowEmpty) || disabled || busy}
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
  outdated,
  facts,
  fields,
  keyField,
  keyFields,
  test,
  note,
  actions,
  footer,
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

  const touched = useRef(false)
  const needsFixing = status.tone === 'warn' || status.tone === 'bad'
  useEffect(() => {
    if (needsFixing && !touched.current) setOpen(true)
  }, [needsFixing])

  useEffect(() => {
    if (outdated) setTested(null)
  }, [outdated])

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

  const needsSetup = keys.length > 0 || !!fields?.length
  const hasBody = needsSetup || !!test || !!facts?.length || !!note || !!footer

  const shown: { tone: ConnectionTone; text: string } = tested
    ? { tone: tested.ok ? 'ok' : 'bad', text: tested.ok ? 'Working' : 'Test failed' }
    : status

  if (unavailable !== undefined || status.text === notAvailableText)
    return (
      <div className="connection" id={id} ref={root} data-unavailable>
        <div className="connection__head">
          <div className="connection__title">
            <strong>{title}</strong>
            <StatusMark tone="unavailable" label={notAvailableText} />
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
          <StatusMark tone={TONE[shown.tone]} label={shown.text} />
          {tested ? (
            <span className="settings__hint">just now</span>
          ) : (
            statusNote && <span className="settings__hint">{statusNote}</span>
          )}
        </div>
        <div className="connection__actions">
          {actions}
          {hasBody && (
            <Button
              variant="secondary"
              size="small"
              aria-expanded={open}
              aria-controls={bodyId}
              onClick={() => {
                touched.current = true
                if (open) {
                  setValues({})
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
                      (fields ?? []).some((f) => f.value.trim()) ||
                      (!needsSetup && (!!actions || !!footer))
                    ? 'Manage'
                    : 'Set up'}
            </Button>
          )}
        </div>
      </div>
      <p className="connection__about">{about}</p>
      <div className="connection__body" id={bodyId} hidden={!open || !hasBody}>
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
                <StatusMark
                  tone={key.stored ? 'ready' : 'draft'}
                  label={key.statusText ?? (key.stored ? 'Saved' : 'Not set')}
                />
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
                      aria-label={keys.length > 1 ? `Remove ${key.label}…` : undefined}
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
              variant="secondary"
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
        {footer && <div className="connection__actions">{footer}</div>}
      </div>
      {keys.some((k) => k.onRemove) && (
        <ConfirmAction
          open={asking !== null}
          title={`Remove ${removing?.label ?? 'the key'}?`}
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
