// Shared parts of the settings archetypes (SettingsOverview, SettingsArea): the setting row and its
// controls, the review dialog, the restart banner, the areas sidebar and settings search.
// Not an archetype itself; routes compose SettingsOverview or SettingsArea.

import {
  Badge,
  Button,
  Checkbox,
  ChipEditor,
  FileUpload,
  PasswordInput,
  RadioGroup,
  SearchInput,
  Select,
  Switch,
  TextInput,
  Textarea,
  ToggleGroup,
} from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import {
  useEffect,
  useId,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from 'react'
import { ConfirmAction } from './ConfirmAction'
import { DialogShell } from './DialogShell'
import { SectionCard } from './SectionCard'
import {
  formatValue,
  fromDisplay,
  isEmptyValue,
  partialHits,
  scoreSetting,
  searchTerms,
  sameValue,
  secretEdited,
  toDisplay,
  WEAK,
  type DraftEntry,
  type SettingEffect,
  type SettingKind,
  type SettingSource,
  type SettingValue,
} from './settings'

export type {
  Draft,
  DraftEntry,
  SettingEffect,
  SettingKind,
  SettingSource,
  SettingValue,
} from './settings'

/** How an essential setting is presented; plain kinds fall back to a control by `kind`. */
export type SettingControl =
  | 'chips'
  | 'checks'
  | 'radio'
  | 'seg'
  | 'swatches'
  | 'money'
  | 'duration'
  | 'model'
  | 'upload'
  | 'secret'
  | 'toggle'
  | 'number'
  | 'text'

export interface SettingOption {
  value: string
  label: string
  description?: string
  /** A colour sample for `swatches`. */
  swatch?: string
}

/** One setting. Behaviour (effect, lock, confirmation) comes from the server. */
export interface SettingItem {
  key: string
  area: string
  group: string
  label: string
  help?: string
  tier: 'basic' | 'advanced'
  /** Position among the area's essentials; unset means it sits under Advanced settings. */
  essential?: number | null
  kind: SettingKind
  control?: SettingControl
  options?: SettingOption[]
  unit?: string | null
  displayScale?: number | null
  value: SettingValue
  defaultValue: SettingValue
  source: SettingSource
  /** Set when the value can't be changed here; says why and where it is changed instead. */
  lockedReason?: string | null
  effect: SettingEffect
  needsConfirmation?: boolean
  inactive?: boolean
  /** The server reads this only while another setting in the same area has one of these
      values; until then the page folds it away under a line that says `text`. */
  onlyWhen?: { key: string; values: SettingValue[]; text: string }
  secretSet?: boolean | null
  /** Extra line under the help, e.g. where a name appears. */
  note?: string
  /** Longer engineering detail, shown under Details. */
  technical?: string
  overridden?: boolean
  resetValue?: SettingValue
  resetFrom?: 'default' | 'config_file'
  /** Values a chip list accepts, e.g. domains. */
  accepts?: { test: (value: string) => boolean; example: string }
  /** What is actually in effect while the setting is empty, e.g. the sign-in methods the
      server has set up. Choice controls show it as selected. */
  implicitValue?: SettingValue
  /** What a typed value looks like, shown in an empty field, e.g. a JSON shape. */
  example?: string
  /** A plain warning about the value in force, e.g. "Anyone with a Google account can sign in." */
  warning?: string
}

export interface SettingsChange {
  item: SettingItem
  before: SettingValue
  after: SettingValue
  reset: boolean
}

/** Read values as they would be after saving the current draft. */
export type SettingsView = (key: string) => SettingValue

/** Thrown by `onSave` when the server needs one more explicit confirmation. */
export class SettingsConfirmationRequired extends Error {
  readonly confirmation: string
  readonly title: string
  readonly body: string
  constructor(confirmation: string, title: string, body: string) {
    super(body)
    this.confirmation = confirmation
    this.title = title
    this.body = body
  }
}

export const EFFECT_TAG: Record<SettingEffect, string> = {
  live: 'Applies right away',
  restart: 'Applies after a restart',
  deploy: 'Applies after a redeploy',
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

export function slug(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, '-')
}

export function settingAnchor(key: string): string {
  return `setting-${slug(key)}`
}

export function isEditable(item: SettingItem): boolean {
  return !item.lockedReason && !item.inactive && item.kind !== 'readonly'
}

export function Tag({
  tone,
  children,
}: {
  tone?: 'warn' | 'danger' | 'muted' | 'info' | 'ok'
  children: ReactNode
}) {
  return (
    <span className="settings__tag" data-tone={tone}>
      {children}
    </span>
  )
}

/** Values shown in review and history: plain words, never raw ids. */
export function shownValue(item: SettingItem, value: SettingValue, reset = false): string {
  if (item.kind === 'secret' || item.control === 'secret') {
    if (reset) return 'removed'
    return value ? 'new key' : item.secretSet ? 'stored' : 'not set'
  }
  if (item.control === 'duration' && !value) return 'forever'
  if (item.control === 'chips' && isEmptyValue(asList(value))) return 'any domain'
  if (item.control === 'checks' || item.control === 'chips') {
    return asList(value)
      .map((v) => item.options?.find((o) => o.value === v)?.label ?? v)
      .join(', ')
  }
  if (item.control === 'money' && typeof value === 'number') return `$${value}`
  if (item.control === 'upload') return value ? 'your file' : 'the built-in one'
  // A choice is said by its name, e.g. "Claude Haiku 4.5" rather than its id.
  const named = typeof value === 'string' ? item.options?.find((o) => o.value === value) : undefined
  if (named) return named.label
  return formatValue(item, value)
}

function asList(value: SettingValue): string[] {
  if (Array.isArray(value)) return value
  if (typeof value === 'string')
    return value
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
  return []
}

// ---- controls -----------------------------------------------------------------

interface ControlProps {
  item: SettingItem
  id: string
  value: SettingValue
  entry: DraftEntry | undefined
  disabled: boolean
  placeholder?: string
  onChange: (next: DraftEntry) => void
}

const DAY_PRESETS = [
  { days: 30, label: '30 days' },
  { days: 90, label: '90 days' },
  { days: 365, label: '1 year' },
]

function NumberControl({ item, id, value, disabled, placeholder, onChange }: ControlProps) {
  const shown = toDisplay(value, item.displayScale)
  const [text, setText] = useState(shown === null || shown === undefined ? '' : String(shown))
  const [focused, setFocused] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const wholeOnly = item.kind === 'integer' && !item.displayScale
  const forever = item.control === 'duration'
  const presets = forever && item.unit === 'days' ? DAY_PRESETS : []
  const [custom, setCustom] = useState(false)
  useEffect(() => {
    if (!focused)
      setText(shown === null || shown === undefined || (forever && !shown) ? '' : String(shown))
  }, [shown, focused, forever])
  const choice = custom
    ? 'custom'
    : !value
      ? '0'
      : presets.some((p) => p.days === value)
        ? String(value)
        : 'custom'
  const showInput = !forever || choice === 'custom'
  return (
    <div className="settings__control-stack settings__number">
      {forever && (
        <ToggleGroup
          type="single"
          size="small"
          aria-label={item.label}
          value={choice}
          disabled={disabled}
          onValueChange={(next: string) => {
            if (!next) return
            if (next === 'custom') return setCustom(true)
            setCustom(false)
            onChange({ value: Number(next) })
          }}
        >
          <ToggleGroup.Item value="0">Forever</ToggleGroup.Item>
          {presets.map((p) => (
            <ToggleGroup.Item key={p.days} value={String(p.days)}>
              {p.label}
            </ToggleGroup.Item>
          ))}
          <ToggleGroup.Item value="custom">
            {presets.length ? 'Other…' : 'Delete after…'}
          </ToggleGroup.Item>
        </ToggleGroup>
      )}
      {showInput && (
        <TextInput
          id={id}
          inputMode="decimal"
          value={text}
          disabled={disabled}
          placeholder={forever ? 'How many' : placeholder}
          autoFocus={forever && custom && !value}
          prefix={item.control === 'money' ? '$' : undefined}
          rightSuffix={item.unit ?? undefined}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onValueChange={(next: string) => {
            setText(next)
            setError(null)
            if (next.trim() === '') return forever ? undefined : onChange({ value: null })
            const n = Number(next)
            if (!Number.isFinite(n) || n < 0) {
              setError('Enter a number. Nothing is changed until you do.')
              return
            }
            if (wholeOnly && !Number.isInteger(n)) {
              setError('Whole numbers only. Nothing is changed until it is one.')
              return
            }
            onChange({ value: fromDisplay(n, item.displayScale) })
          }}
        />
      )}
      {!error && readable(Number(text), item.unit) && (
        <p className="settings__hint">= {readable(Number(text), item.unit)}</p>
      )}
      {error && (
        <p className="settings__error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}

const SPANS: [number, string][] = [
  [86400, 'day'],
  [3600, 'hour'],
  [60, 'minute'],
]

/** A long number said the way people read it: 86400 seconds is "24 hours", 2000000 is
    "2,000,000". Nothing when the number already reads fine. */
export function readable(n: number, unit?: string | null): string | null {
  if (!Number.isFinite(n) || n <= 0) return null
  const perUnit = unit === 'seconds' ? 1 : unit === 'minutes' ? 60 : unit === 'hours' ? 3600 : 0
  if (perUnit) {
    const total = n * perUnit
    for (const [size, name] of SPANS) {
      if (size <= perUnit || total < size * 2) continue
      const v = Math.round((total / size) * 10) / 10
      return `${v.toLocaleString('en-US')} ${name}${v === 1 ? '' : 's'}`
    }
    return null
  }
  return n >= 10000 ? n.toLocaleString('en-US') : null
}

function TextAreaControl({ item, id, value, disabled, onChange }: ControlProps) {
  const asText = (v: SettingValue): string =>
    item.kind === 'list'
      ? Array.isArray(v)
        ? v.join('\n')
        : String(v ?? '')
      : isEmptyValue(v)
        ? ''
        : JSON.stringify(v, null, 2)
  const [text, setText] = useState(asText(value))
  const [focused, setFocused] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const serialized = JSON.stringify(value)
  useEffect(() => {
    if (!focused) setText(asText(value))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serialized, focused])
  return (
    <>
      <Textarea
        id={id}
        value={text}
        disabled={disabled}
        className={item.kind === 'list' ? undefined : 'settings__code'}
        // Grows with what it holds, so nested JSON isn't read through a slot.
        minRows={Math.min(14, Math.max(item.kind === 'list' ? 2 : 3, text.split('\n').length))}
        placeholder={item.example ?? (item.kind === 'list' ? 'One item per line' : '{ }')}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        onValueChange={(next: string) => {
          setText(next)
          if (item.kind === 'list') {
            setError(null)
            return onChange({
              value: next
                .split('\n')
                .map((s) => s.trim())
                .filter(Boolean),
            })
          }
          if (!next.trim()) {
            setError(null)
            return onChange({ value: null })
          }
          try {
            const parsed = JSON.parse(next) as SettingValue
            if (
              item.kind === 'map' &&
              (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed))
            ) {
              setError('Needs a { "key": "value" } object. Nothing is changed until it is.')
              return
            }
            onChange({ value: parsed })
            setError(null)
          } catch {
            setError('Not valid JSON yet. Nothing is changed until it is.')
          }
        }}
      />
      {error && (
        <p className="settings__error" role="alert">
          {error}
        </p>
      )}
    </>
  )
}

function ChipsControl({ item, id, value, disabled, onChange }: ControlProps) {
  const list = asList(value)
  const [error, setError] = useState<string | null>(null)
  // Stored either as a list or as comma-separated text; write back in the same shape.
  const write = (next: string[]) =>
    onChange({ value: item.kind === 'list' ? next : next.join(', ') })
  return (
    <div className="settings__control-stack">
      <ChipEditor
        id={id}
        value={list}
        disabled={disabled}
        separator={/[,\s]+/}
        placeholder={
          list.length
            ? 'Add another'
            : item.accepts
              ? `e.g. ${item.accepts.example}`
              : 'Type, then Enter'
        }
        canAdd={(v: string) => {
          const ok = !item.accepts || item.accepts.test(v)
          setError(ok ? null : `That doesn't look right, e.g. ${item.accepts?.example}`)
          return ok
        }}
        removeLabel={(v: string) => `Remove ${v}`}
        onValueChange={(next: string[]) =>
          write(next.map((v) => v.replace(/^@/, '').toLowerCase()))
        }
      />
      {error && (
        <p className="settings__error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}

function SecretControl({ item, id, entry, disabled, onChange }: ControlProps) {
  const typed = entry && !entry.reset && typeof entry.value === 'string' ? entry.value : ''
  return (
    <div className="settings__control-stack">
      <div className="settings__secret-state">
        <Tag tone={entry?.reset ? 'warn' : item.secretSet ? 'ok' : 'danger'}>
          {entry?.reset ? 'Will be removed' : item.secretSet ? 'Stored' : 'Not set'}
        </Tag>
        {item.secretSet && !entry?.reset && (
          <span className="settings__hint">Never shown again</span>
        )}
      </div>
      <PasswordInput
        id={id}
        autoComplete="off"
        disabled={disabled}
        value={typed}
        placeholder={item.secretSet ? 'Paste a new key to replace it' : 'Paste the key'}
        onValueChange={(next: string) => onChange({ value: next })}
      />
    </div>
  )
}

function UploadControl({ item, id, value, disabled, onChange }: ControlProps) {
  const [files, setFiles] = useState<File[]>([])
  const preview =
    typeof value === 'string' && value.trim().startsWith('<svg')
      ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(value)}`
      : null
  return (
    <div className="settings__control-stack" id={id}>
      {preview && (
        <img className="settings__logo-preview" src={preview} alt={`${item.label} preview`} />
      )}
      <FileUpload
        maxFiles={1}
        disabled={disabled}
        onFilesChange={(picked: File[]) => {
          setFiles(picked)
          const file = picked[0]
          if (file) void file.text().then((text) => onChange({ value: text }))
        }}
      >
        <FileUpload.DropZone>
          <span className="settings__hint">
            {value
              ? 'Drop a new SVG file to replace it'
              : 'Drop an SVG file, or click to choose one'}
          </span>
        </FileUpload.DropZone>
        <FileUpload.FileList files={files} onRemove={() => setFiles([])} />
      </FileUpload>
    </div>
  )
}

function Control(props: ControlProps) {
  const { item, id, value, disabled, placeholder, onChange } = props
  const control = item.control
  if (control === 'chips') return <ChipsControl {...props} />
  if (control === 'secret' || item.kind === 'secret') return <SecretControl {...props} />
  if (control === 'upload') return <UploadControl {...props} />
  if (
    control === 'money' ||
    control === 'duration' ||
    control === 'number' ||
    item.kind === 'integer' ||
    item.kind === 'number'
  )
    return <NumberControl {...props} />
  if (control === 'checks') {
    const explicit = asList(value)
    const list = explicit.length ? explicit : asList(item.implicitValue ?? null)
    return (
      <div className="settings__checks" role="group" aria-label={item.label} id={id}>
        {(item.options ?? []).map((o) => {
          const on = list.includes(o.value)
          // Keep at least one way in: the last ticked box can't be unticked.
          const last = on && list.length === 1
          return (
            <Checkbox
              key={o.value}
              aria-label={o.label}
              checked={on}
              disabled={disabled || last}
              title={last ? 'Keep at least one way to sign in' : undefined}
              onCheckedChange={(next: boolean) =>
                onChange({
                  value: next ? [...list, o.value] : list.filter((v) => v !== o.value),
                })
              }
            >
              {o.label}
            </Checkbox>
          )
        })}
      </div>
    )
  }
  if (control === 'seg') {
    return (
      <ToggleGroup
        type="single"
        size="small"
        aria-label={item.label}
        value={value === null ? '' : String(value)}
        disabled={disabled}
        onValueChange={(next: string) => next && onChange({ value: next })}
      >
        {(item.options ?? []).map((o) => (
          <ToggleGroup.Item key={o.value} value={o.value}>
            {o.label}
          </ToggleGroup.Item>
        ))}
      </ToggleGroup>
    )
  }
  if (control === 'swatches') {
    return (
      <RadioGroup
        aria-label={item.label}
        variant="button"
        orientation="horizontal"
        value={value === null ? null : String(value)}
        disabled={disabled}
        onValueChange={(next: string) => onChange({ value: next })}
      >
        {(item.options ?? []).map((o) => (
          <RadioGroup.Item key={o.value} value={o.value}>
            {o.swatch && (
              <span
                className="settings__swatch"
                style={{ background: o.swatch }}
                aria-hidden="true"
              />
            )}
            {o.label}
          </RadioGroup.Item>
        ))}
      </RadioGroup>
    )
  }
  if (control === 'radio' || control === 'model') {
    const options = item.options ?? []
    const known = options.some((o) => o.value === String(value))
    return (
      <div className="settings__control-stack">
        <RadioGroup
          aria-label={item.label}
          variant="radio-block"
          orientation="vertical"
          value={value === null || value === undefined ? null : String(value)}
          disabled={disabled}
          onValueChange={(next: string) => onChange({ value: next })}
        >
          {options.map((o) => (
            <RadioGroup.Item key={o.value} value={o.value} description={o.description}>
              {o.label}
            </RadioGroup.Item>
          ))}
        </RadioGroup>
        {control === 'model' && (
          <TextInput
            aria-label={`Other ${item.label.toLowerCase()}`}
            value={known || value === null ? '' : String(value)}
            disabled={disabled}
            placeholder="Or type another model name"
            onValueChange={(next: string) => next.trim() && onChange({ value: next.trim() })}
          />
        )}
      </div>
    )
  }
  if (control === 'toggle' || item.kind === 'toggle')
    return (
      <Switch
        id={id}
        size="small"
        checked={value === true}
        disabled={disabled}
        aria-label={item.label}
        onCheckedChange={(on: boolean) => onChange({ value: on })}
      >
        {value === true ? 'On' : 'Off'}
      </Switch>
    )
  if (item.kind === 'select')
    return (
      <Select
        id={id}
        aria-label={item.label}
        disabled={disabled}
        items={(item.options ?? []).map((o) => ({ value: o.value, label: o.label }))}
        value={value === null || value === undefined ? undefined : String(value)}
        placeholder={placeholder}
        onValueChange={(next: string) => onChange({ value: next })}
      />
    )
  if (item.kind === 'list' || item.kind === 'map' || item.kind === 'json')
    return <TextAreaControl {...props} />
  if (item.kind === 'readonly')
    return <p className="settings__readonly">{formatValue(item, value)}</p>
  return (
    <TextInput
      id={id}
      value={value === null || value === undefined ? '' : String(value)}
      disabled={disabled}
      placeholder={placeholder}
      rightSuffix={item.unit ?? undefined}
      onValueChange={(next: string) => onChange({ value: next })}
    />
  )
}

// ---- row ----------------------------------------------------------------------

export interface RowProps {
  item: SettingItem
  entry: DraftEntry | undefined
  value: SettingValue
  inUse?: string
  pending?: boolean
  lastChange?: string
  compact?: boolean
  /** The lock reason is already said once for the group, so the row only carries the tag. */
  lockSaid?: boolean
  onEdit: (next: DraftEntry) => void
  onUndo: () => void
}

export function SettingRow({
  item,
  entry,
  value,
  inUse,
  pending,
  lastChange,
  compact,
  lockSaid,
  onEdit,
  onUndo,
}: RowProps) {
  const id = useId()
  const helpId = `${id}-help`
  const editable = isEditable(item)
  const unsaved =
    item.kind === 'secret' || item.control === 'secret' ? secretEdited(entry) : !!entry
  const overridden = item.overridden ?? item.source === 'changed'
  const resetTo = item.resetValue === undefined ? item.defaultValue : item.resetValue
  // Only offer it when it would change something.
  const canReset =
    editable &&
    item.kind !== 'secret' &&
    item.control !== 'secret' &&
    overridden &&
    !entry?.reset &&
    !sameValue(value, resetTo)
  const resetLabel =
    item.resetFrom === 'config_file'
      ? `Use the server's value (${shownValue(item, resetTo)})`
      : `Use the default (${shownValue(item, resetTo)})`
  const placeholder = inUse
    ? `In use: ${inUse}`
    : isEmptyValue(item.defaultValue)
      ? 'Not set'
      : `In use: ${shownValue(item, item.defaultValue)} (default)`
  // Shown as text, not a control: unused settings and locked switches or choices.
  const stated =
    !!item.inactive ||
    (!!item.lockedReason &&
      (item.kind === 'toggle' || item.control === 'toggle' || item.kind === 'select'))
  const showInUseLine =
    !!inUse && ['chips', 'checks', 'upload', 'radio', 'model'].includes(item.control ?? '')
  return (
    <div
      className="settings__row"
      id={settingAnchor(item.key)}
      data-unsaved={unsaved || undefined}
      data-compact={compact || undefined}
      data-inactive={item.inactive || undefined}
    >
      <div className="settings__row-head">
        {stated ? (
          <span className="settings__label" id={`${id}-label`} title={item.key}>
            {item.label}
          </span>
        ) : (
          <label className="settings__label" htmlFor={id} title={item.key}>
            {item.label}
          </label>
        )}
        {unsaved && <Tag tone="warn">Unsaved</Tag>}
        {pending && !unsaved && <Tag tone="warn">Saved · waiting for a restart</Tag>}
        {!pending && editable && item.effect !== 'live' && (
          <span title="Agnes keeps using the old value until it restarts.">
            <Tag tone="muted">
              {item.effect === 'deploy' ? 'Needs a redeploy' : 'Needs a restart'}
            </Tag>
          </span>
        )}
        {item.inactive && <Tag tone="muted">Not used</Tag>}
        {item.lockedReason && <Tag tone="muted">Set by the server</Tag>}
      </div>
      <div className="settings__row-control">
        {item.inactive ? (
          <p className="settings__readonly" aria-labelledby={`${id}-label`}>
            Kept for reference. Nothing uses it today.
          </p>
        ) : stated ? (
          // A greyed-out switch reads as broken; a locked choice is just stated.
          <p className="settings__readonly" aria-labelledby={`${id}-label`}>
            {item.kind === 'select'
              ? shownValue(item, value ?? item.defaultValue)
              : (value ?? item.defaultValue) === true
                ? 'On'
                : 'Off'}
          </p>
        ) : (
          <Control
            item={item}
            id={id}
            value={value}
            entry={entry}
            disabled={!editable}
            placeholder={placeholder}
            onChange={onEdit}
          />
        )}
        {item.warning && !unsaved && (
          <p className="settings__warning" role="note">
            {item.warning}
          </p>
        )}
        {showInUseLine && (
          <p className="settings__hint">
            In use now: <strong>{inUse}</strong>
          </p>
        )}
        {(unsaved ||
          canReset ||
          (editable &&
            item.secretSet &&
            overridden &&
            !entry?.reset &&
            (item.kind === 'secret' || item.control === 'secret'))) && (
          <div className="settings__row-actions">
            {unsaved && (
              <Button variant="inline" size="small" onClick={onUndo}>
                Undo change
              </Button>
            )}
            {canReset && (
              <Button
                variant="inline"
                size="small"
                onClick={() => onEdit({ value: resetTo, reset: true })}
              >
                {resetLabel}
              </Button>
            )}
            {editable &&
              item.secretSet &&
              overridden &&
              !entry?.reset &&
              (item.kind === 'secret' || item.control === 'secret') && (
                <Button
                  variant="inline"
                  size="small"
                  onClick={() => onEdit({ value: null, reset: true })}
                >
                  Remove key…
                </Button>
              )}
          </div>
        )}
      </div>
      <div className="settings__row-body" id={helpId}>
        {item.help && <p className="settings__help">{item.help}</p>}
        {item.lockedReason && !lockSaid && <p className="settings__hint">{item.lockedReason}</p>}
        {lastChange && <p className="settings__meta">{lastChange}</p>}
        {(item.note || item.technical) && (
          <details className="settings__details">
            <summary>More about this</summary>
            {item.note && <p>{item.note}</p>}
            {item.technical && <p>{item.technical}</p>}
          </details>
        )}
      </div>
    </div>
  )
}

// ---- review -------------------------------------------------------------------

interface ReviewProps {
  open: boolean
  changes: SettingsChange[]
  consequence?: (change: SettingsChange) => string | undefined
  emptyMeaning?: (change: SettingsChange, side: 'before' | 'after') => string | undefined
  saving: boolean
  error: string | null
  /** Whether this server can restart itself from the page. */
  canRestart?: boolean
  onCancel: () => void
  onSave: () => void
}

export function Review({
  open,
  changes,
  consequence,
  emptyMeaning,
  saving,
  error,
  canRestart,
  onCancel,
  onSave,
}: ReviewProps) {
  const [ack, setAck] = useState(false)
  useEffect(() => {
    if (open) setAck(false)
  }, [open])
  const risky = changes.filter((c) => c.item.needsConfirmation)
  const restart = changes.filter((c) => c.item.effect !== 'live')
  const describe = (c: SettingsChange, side: 'before' | 'after') => {
    const value = side === 'before' ? c.before : c.after
    if (c.item.kind !== 'secret' && c.item.control !== 'secret' && isEmptyValue(value)) {
      const meaning = emptyMeaning?.(c, side)
      if (meaning) return `empty, so ${meaning.charAt(0).toLowerCase()}${meaning.slice(1)}`
    }
    return shownValue(c.item, value, side === 'after' && c.reset)
  }
  return (
    <DialogShell
      open={open}
      title={`Review ${plural(changes.length, 'change')}`}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="outline" onClick={onCancel} disabled={saving}>
            Keep editing
          </Button>
          <Button onClick={onSave} disabled={saving || (risky.length > 0 && !ack)}>
            {saving ? 'Saving…' : `Save ${plural(changes.length, 'change')}`}
          </Button>
        </>
      }
    >
      <div className="settings__review">
        {changes.map((c) => {
          const what = consequence?.(c) ?? (c.item.needsConfirmation ? c.item.help : undefined)
          return (
            <div key={c.item.key} className="settings__change">
              <p className="settings__label">{c.item.label}</p>
              <p className="settings__diff">
                <del>{describe(c, 'before')}</del> → <ins>{describe(c, 'after')}</ins>
              </p>
              {c.item.effect !== 'live' && restart.length !== changes.length && (
                <p className="settings__hint">{EFFECT_TAG[c.item.effect]}</p>
              )}
              {what && (
                <p className="settings__consequence">
                  <strong>What happens:</strong> {what}
                </p>
              )}
            </div>
          )
        })}
        {restart.length > 0 && (
          <div className="settings__restart-note">
            <p>
              <strong>
                {restart.length === changes.length
                  ? changes.length === 1
                    ? 'This applies after Agnes restarts.'
                    : 'These apply after Agnes restarts.'
                  : `${plural(restart.length, 'change')} of these apply after Agnes restarts.`}
              </strong>{' '}
              Until then Agnes keeps using the old values. A restart pauses chat and the API for
              about a minute.
            </p>
            <p>
              {canRestart
                ? 'After saving you can restart from the banner at the top of the page.'
                : "This server can't restart itself. After saving you get a message to send to whoever runs it."}
            </p>
          </div>
        )}
        {risky.length > 0 && (
          <div className="settings__ack">
            <Checkbox
              id="settings-ack"
              checked={ack}
              onCheckedChange={(v: boolean) => setAck(v === true)}
            />
            <label htmlFor="settings-ack">I've read what happens.</label>
          </div>
        )}
        {error && (
          <p className="settings__error" role="alert">
            {error}
          </p>
        )}
      </div>
    </DialogShell>
  )
}

// ---- restart ------------------------------------------------------------------

export interface PendingChange {
  key: string
  label: string
  areaName: string
  savedAt?: string
  savedBy?: string
  href?: string
}

export interface RestartState {
  pending: PendingChange[]
  canRestart: boolean
  /** Why this instance can't restart itself, in plain words. */
  reason?: string | null
  onRestart?: () => Promise<string>
}

export function RestartBanner({ state }: { state: RestartState }) {
  const [showList, setShowList] = useState(false)
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const { pending } = state
  if (done)
    return (
      <div className="settings__banner" data-tone="info" role="status">
        <span>{done}</span>
      </div>
    )
  if (!pending.length) return null
  const names = pending.map((p) => p.label).join(', ')
  return (
    <>
      <div className="settings__banner" data-tone="warn" role="status">
        <span>
          <strong>
            {pending.length === 1
              ? "1 saved change isn't live yet."
              : `${pending.length} saved changes aren't live yet.`}
          </strong>{' '}
          {names} {pending.length === 1 ? 'applies' : 'apply'} after Agnes restarts.
        </span>
        <span className="settings__banner-actions">
          <Button variant="outline" size="small" onClick={() => setShowList(true)}>
            See changes
          </Button>
          {state.canRestart && state.onRestart ? (
            <Button size="small" onClick={() => setAsking(true)}>
              Restart now
            </Button>
          ) : (
            <Button variant="outline" size="small" onClick={() => setAsking(true)}>
              What to ask your operator
            </Button>
          )}
        </span>
      </div>
      <DialogShell
        open={showList}
        title="Waiting for a restart"
        onDismiss={() => setShowList(false)}
        actions={
          <Button variant="outline" onClick={() => setShowList(false)}>
            Close
          </Button>
        }
      >
        <ul className="settings__plain-list">
          {pending.map((p) => (
            <li key={p.key}>
              <strong>{p.label}</strong> · {p.areaName}
              {p.savedBy && ` · saved by ${p.savedBy}`}
              {p.savedAt && `, ${p.savedAt}`}
            </li>
          ))}
        </ul>
        <p className="settings__hint">
          These are saved, but Agnes keeps using the old values until it restarts.
        </p>
      </DialogShell>
      {state.canRestart && state.onRestart ? (
        <ConfirmAction
          open={asking}
          title="Restart Agnes?"
          body="Chat and the API pause for about a minute. People in the middle of a chat may need to send their last message again."
          confirmLabel="Restart now"
          busyLabel="Restarting…"
          busy={busy}
          tone="primary"
          onCancel={() => setAsking(false)}
          onConfirm={() => {
            setBusy(true)
            void state.onRestart?.().then(
              (message) => {
                setBusy(false)
                setAsking(false)
                setDone(message)
              },
              (err: unknown) => {
                setBusy(false)
                setAsking(false)
                setDone(err instanceof Error ? err.message : 'The restart could not be started.')
              },
            )
          }}
        />
      ) : (
        <DialogShell
          open={asking}
          title="Ask your server operator to restart Agnes"
          onDismiss={() => setAsking(false)}
          actions={
            <Button variant="outline" onClick={() => setAsking(false)}>
              Close
            </Button>
          }
        >
          <p>{state.reason ?? "This server can't restart itself from the admin page."}</p>
          <p>
            Send them this:{' '}
            <em>“Please restart Agnes so these saved settings take effect: {names}.”</em>
          </p>
        </DialogShell>
      )}
    </>
  )
}

// ---- links ------------------------------------------------------------------------

/** A plain link that moves inside the app (so unsaved-change guards still run) and
    falls back to a normal page load for new-tab clicks. */
export function AppLink({
  href,
  className,
  children,
  ...rest
}: {
  href: string
  className?: string
  children: ReactNode
  'aria-current'?: 'page' | undefined
  'aria-label'?: string
}) {
  const router = useRouter()
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)
      return
    e.preventDefault()
    router.history.push(href)
  }
  return (
    <a href={href} className={className} onClick={onClick} {...rest}>
      {children}
    </a>
  )
}

// ---- areas sidebar --------------------------------------------------------------

function IssueCount({ n }: { n: number }) {
  return (
    <Badge variant="pill" color="amber-inverse" title={`${plural(n, 'thing')} to look at`}>
      {n}
      <span className="tw:sr-only"> {n === 1 ? 'thing needs' : 'things need'} attention</span>
    </Badge>
  )
}

export interface AreaNavItem {
  id: string
  name: string
  href: string
  /** How many things in this area need attention; shown as a count, nothing when 0. */
  issues?: number
  operator?: boolean
}

export interface AreaNavProps {
  overviewHref: string
  historyHref?: string
  attentionCount?: number
  areas: AreaNavItem[]
  current: string // 'overview' | area id | 'history'
}

export function AreaNav({
  overviewHref,
  historyHref,
  attentionCount,
  areas,
  current,
}: AreaNavProps) {
  const link = (href: string, here: boolean, children: ReactNode) => (
    <AppLink className="settings__nav-item" href={href} aria-current={here ? 'page' : undefined}>
      {children}
    </AppLink>
  )
  const router = useRouter()
  const all = [
    { id: 'overview', name: 'Overview', href: overviewHref },
    ...areas,
    ...(historyHref ? [{ id: 'history', name: 'Change history', href: historyHref }] : []),
  ]
  return (
    <nav className="settings__nav" aria-label="Server config areas">
      {/* Phones get one dropdown instead of a long row of links. */}
      <div className="settings__nav-select">
        <Select
          aria-label="Go to a server config area"
          items={all.map((a) => ({
            value: a.id,
            label: 'issues' in a && a.issues ? `${a.name} (${a.issues} to look at)` : a.name,
          }))}
          value={current}
          onValueChange={(id: string) => {
            const target = all.find((a) => a.id === id)
            if (target) router.history.push(target.href)
          }}
        />
      </div>
      <p className="settings__eyebrow">Server config</p>
      {link(
        overviewHref,
        current === 'overview',
        <>
          <span>Overview</span>
          {!!attentionCount && <IssueCount n={attentionCount} />}
        </>,
      )}
      <hr className="settings__nav-sep" />
      {areas.map((a, i) => (
        <div key={a.id}>
          {a.operator && i > 0 && <hr className="settings__nav-sep" />}
          {link(
            a.href,
            current === a.id,
            <>
              <span>{a.name}</span>
              {!!a.issues && <IssueCount n={a.issues} />}
            </>,
          )}
        </div>
      ))}
      {historyHref && (
        <>
          <hr className="settings__nav-sep" />
          {link(historyHref, current === 'history', <span>Change history</span>)}
        </>
      )}
    </nav>
  )
}

// ---- search -------------------------------------------------------------------

export interface SearchEntry {
  id: string
  title: string
  /** Where it lives, e.g. "Sign-in & access". */
  where: string
  help?: string
  value?: string
  href: string
  kind: 'setting' | 'connection'
  essential?: boolean
}

export interface SettingsSearch<T> {
  index: (data: T) => SearchEntry[]
  synonyms?: Record<string, string[]>
  /** Entry ids that answer a question, e.g. "who can log in". */
  answers?: (query: string) => string[]
}

export function SearchBox({
  value,
  onChange,
  onSubmit,
}: {
  value: string
  onChange: (q: string) => void
  /** Enter: open the top result. */
  onSubmit?: () => void
}) {
  return (
    <SearchInput
      className="settings__search"
      aria-label="Search settings"
      placeholder="Search settings, e.g. who can sign in"
      value={value}
      disableDebounce
      allowClear
      onValueChange={onChange}
      onKeyDown={(e: KeyboardEvent<HTMLInputElement>) => {
        if (e.key === 'Enter' && onSubmit) {
          e.preventDefault()
          onSubmit()
        }
      }}
    />
  )
}

/** Opens the top search result, for Enter in the search box. */
export function useOpenTopResult<T>(data: T, query: string, search: SettingsSearch<T> | undefined) {
  const router = useRouter()
  return () => {
    if (!search || !query.trim()) return
    const { answers, strong } = rankSearch(data, query, search)
    const top = answers[0] ?? strong[0]
    if (top) router.history.push(top.href)
  }
}

/** Search results: question answers first, then matches ranked by how well they fit. */
export function rankSearch<T>(
  data: T,
  query: string,
  search: SettingsSearch<T>,
): { answers: SearchEntry[]; strong: SearchEntry[] } {
  const entries = search.index(data)
  const terms = searchTerms(query, search.synonyms)
  const answerIds = search.answers?.(query) ?? []
  const answers = answerIds
    .map((id) => entries.find((e) => e.id === id))
    .filter((e): e is SearchEntry => !!e)
  const scored = entries
    .filter((e) => !answerIds.includes(e.id))
    .map((e, index) => ({
      e,
      index,
      score: scoreSetting(
        {
          key: e.id,
          label: e.title,
          group: e.where,
          help: e.help,
          tier: e.essential ? 'basic' : 'advanced',
        },
        terms,
      ),
    }))
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score || a.index - b.index)
  let strong = scored.filter((x) => x.score > WEAK).map((x) => x.e)
  if (!strong.length && !answers.length && terms.length > 1) {
    strong = entries
      .map((e, index) => ({
        e,
        index,
        n: partialHits(
          { key: e.id, label: e.title, group: e.where, help: e.help, tier: 'basic' },
          terms,
        ),
      }))
      .filter((x) => x.n > 0)
      .sort((a, b) => b.n - a.n || a.index - b.index)
      .slice(0, 10)
      .map((x) => x.e)
  }
  return { answers, strong }
}

export function SearchResults<T>({
  data,
  query,
  search,
}: {
  data: T
  query: string
  search: SettingsSearch<T>
}) {
  const { answers, strong } = rankSearch(data, query, search)
  const block = (title: string, list: SearchEntry[]) =>
    list.length ? (
      <SectionCard id={`results-${slug(title)}`} title={title} meta={plural(list.length, 'result')}>
        <ul className="settings__results">
          {list.map((e) => (
            <li key={e.id}>
              <AppLink href={e.href}>
                <span>
                  <strong>{e.title}</strong>
                  <small>{e.where}</small>
                </span>
                {e.value && <span className="settings__result-value">{e.value}</span>}
              </AppLink>
            </li>
          ))}
        </ul>
      </SectionCard>
    ) : null
  return (
    <div className="settings__search-results" aria-live="polite">
      {block('Best answer', answers)}
      {block(answers.length ? 'Other matches' : 'Matches', strong)}
      {!answers.length && !strong.length && (
        <SectionCard id="results-none" title="Nothing found">
          <p className="settings__hint">Try other words, or browse the areas on the left.</p>
        </SectionCard>
      )}
    </div>
  )
}

// ---- history ------------------------------------------------------------------

export interface HistoryEntry {
  id: string
  /** Shown as is, e.g. "8 Oct, 11:24". */
  at: string
  /** The same moment as an ISO date, for filtering by period. */
  when?: string
  who: string
  areaName?: string
  /** Area ids the entry touched, for filtering by area. */
  areas?: string[]
  items: string[]
  /** The items with a link to the setting each one changed, when there is one. */
  lines?: { text: string; href?: string }[]
}

export function HistoryList({ entries }: { entries: HistoryEntry[] }) {
  if (!entries.length) return <p className="settings__hint">No changes recorded yet.</p>
  return (
    <ul className="settings__history">
      {entries.map((h) => (
        <li key={h.id}>
          <p className="settings__hint">
            {h.at} · {h.who}
            {h.areaName && ` · ${h.areaName}`}
          </p>
          <ul>
            {(h.lines ?? h.items.map((text) => ({ text, href: undefined }))).map((line, i) => (
              <li key={`${i}-${line.text}`}>
                {line.href ? <AppLink href={line.href}>{line.text}</AppLink> : line.text}
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ul>
  )
}

/** The page's two columns, kept while settings load or fail so nothing jumps when they arrive. */
export function SettingsFrame({ children }: { children: ReactNode }) {
  return (
    <div className="settings">
      <div className="settings__layout">
        <div className="settings__nav" aria-hidden="true" />
        <div className="settings__main">{children}</div>
      </div>
    </div>
  )
}
