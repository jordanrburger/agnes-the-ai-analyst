import {
  Badge,
  Button,
  Checkbox,
  ChipEditor,
  Combobox,
  FileUpload,
  MultiCombobox,
  PasswordInput,
  RadioGroup,
  SearchInput,
  Select,
  Switch,
  TextInput,
  Textarea,
  type FileUploadRejection,
} from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import {
  Fragment,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { useBrand } from '../brand'
import { ConfirmAction } from './ConfirmAction'
import { multiPicker, type PickerGroup } from './EditableRows'
import { StateView } from './StateView'
import { DialogShell } from './DialogShell'
import { StatusMark } from './StatusMark'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from './quickFilter'
import { SectionCard } from './SectionCard'
import {
  fileLabel,
  formatValue,
  fromDisplay,
  imageSource,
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
  group?: string
  groupIcon?: ReactNode
  swatch?: string
  unavailable?: string
}

export interface UploadRule {
  accept: Record<string, string[]>
  types: string
  maxBytes: number
  store: 'href' | 'markup'
  link?: boolean
}

export interface SettingItem {
  key: string
  area: string
  group: string
  label: string
  help?: string
  tier: 'basic' | 'advanced'
  essential?: number | null
  kind: SettingKind
  control?: SettingControl
  options?: SettingOption[]
  pickOnly?: boolean
  allowNone?: boolean
  unit?: string | null
  displayScale?: number | null
  value: SettingValue
  defaultValue: SettingValue
  source: SettingSource
  lockedReason?: string | null
  effect: SettingEffect
  needsConfirmation?: boolean
  onlyWhen?: { key: string; values: SettingValue[]; text: string; current?: SettingValue }
  secretSet?: boolean | null
  note?: string
  technical?: string
  overridden?: boolean
  resetValue?: SettingValue
  resetFrom?: 'default' | 'config_file'
  accepts?: { test: (value: string) => boolean; example: string }
  upload?: UploadRule
  implicitValue?: SettingValue
  example?: string
  warning?: string
  emptyLabel?: string
  removeOnly?: boolean
  repairLabel?: string
}

export interface SettingsChange {
  item: SettingItem
  before: SettingValue
  after: SettingValue
  reset: boolean
}

export type SettingsView = (key: string) => SettingValue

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

export function slug(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, '-')
}

export function settingAnchor(key: string): string {
  return `setting-${slug(key)}`
}

export function isEditable(item: SettingItem): boolean {
  return !item.lockedReason && item.kind !== 'readonly'
}

export function shownValue(item: SettingItem, value: SettingValue, reset = false): string {
  if (item.kind === 'secret' || item.control === 'secret') {
    if (reset) return 'removed'
    return value ? 'new key' : item.secretSet ? 'stored' : 'not set'
  }
  if (item.control === 'duration' && !value) return 'forever'
  if (item.control === 'chips' && isEmptyValue(asList(value))) return item.emptyLabel ?? 'none'
  if (item.control === 'checks' || item.control === 'chips') {
    return asList(value)
      .map((v) => item.options?.find((o) => o.value === v)?.label ?? v)
      .join(', ')
  }
  if (item.control === 'money' && typeof value === 'number') return `$${value}`
  if (item.control === 'upload') {
    if (isEmptyValue(value)) return 'the built-in one'
    return (typeof value === 'string' && fileLabel(value)) || formatValue(item, value)
  }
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
        <Segmented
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
          <Segmented.Item value="0">Forever</Segmented.Item>
          {presets.map((p) => (
            <Segmented.Item key={p.days} value={String(p.days)}>
              {p.label}
            </Segmented.Item>
          ))}
          <Segmented.Item value="custom">
            {presets.length ? 'Other…' : 'Delete after…'}
          </Segmented.Item>
        </Segmented>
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

export function readable(n: number, unit?: string | null): string | null {
  if (!Number.isFinite(n) || n <= 0) return null
  const perUnit = unit === 'seconds' ? 1 : unit === 'minutes' ? 60 : unit === 'hours' ? 3600 : 0
  if (perUnit) {
    const total = n * perUnit
    for (const [size, name] of SPANS) {
      if (size <= perUnit || total < size * 2) continue
      const v = Math.round((total / size) * 10) / 10
      return pluralize(v, name)
    }
    return null
  }
  return n >= 10000 ? formatNumber(n) : null
}

function TextAreaControl({ item, id, value, entry, disabled, onChange }: ControlProps) {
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
  const invalid = entry?.invalid
  const hasError = !!invalid
  const displayed = invalid?.text ?? text
  const serialized = JSON.stringify(value)
  useEffect(() => {
    if (!focused || hasError) setText(asText(value))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serialized, focused, hasError])
  return (
    <>
      <Textarea
        id={id}
        value={displayed}
        disabled={disabled}
        aria-invalid={hasError || undefined}
        aria-describedby={invalid ? `${id}-error` : undefined}
        className={item.kind === 'list' ? undefined : 'settings__code'}
        minRows={Math.min(14, Math.max(item.kind === 'list' ? 2 : 3, displayed.split('\n').length))}
        placeholder={item.example ?? (item.kind === 'list' ? 'One item per line' : '{ }')}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        onValueChange={(next: string) => {
          if (item.kind === 'list') {
            setText(next)
            return onChange({
              value: next
                .split('\n')
                .map((s) => s.trim())
                .filter(Boolean),
            })
          }
          if (!next.trim()) {
            setText(next)
            return onChange({ value: null })
          }
          let parsed: SettingValue
          try {
            parsed = JSON.parse(next) as SettingValue
          } catch {
            return onChange({ invalid: { text: next, message: 'Enter valid JSON.' } })
          }
          if (
            item.kind === 'map' &&
            (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed))
          )
            return onChange({
              invalid: { text: next, message: 'Enter a JSON object, such as { "key": "value" }.' },
            })
          setText(next)
          onChange({ value: parsed })
        }}
      />
      {invalid && (
        <p id={`${id}-error`} className="settings__error" role="alert">
          {invalid.message}
        </p>
      )}
    </>
  )
}

function ChecksControl({ item, id, value, disabled, onChange }: ControlProps) {
  const [query, setQuery] = useState('')
  const explicit = asList(value)
  const list = explicit.length ? explicit : asList(item.implicitValue ?? null)
  const options = item.options ?? []
  const filtering = options.length > QUICK_FILTER_THRESHOLD
  const shown = filtering
    ? options.filter((o) => matchesAllTerms([o.label, o.description ?? '', o.value], query))
    : options
  return (
    <div className="settings__control-stack">
      {filtering && (
        <SearchInput
          aria-label={`Filter ${item.label.toLowerCase()}`}
          placeholder="Filter"
          value={query}
          disableDebounce
          allowClear
          onValueChange={setQuery}
        />
      )}
      <div className="settings__checks" role="group" aria-label={item.label} id={id}>
        {shown.map((o) => {
          const on = list.includes(o.value)
          const last = !item.allowNone && on && list.length === 1
          return (
            <Checkbox
              key={o.value}
              aria-label={o.label}
              checked={on}
              disabled={disabled || last || (!!o.unavailable && !on)}
              description={o.unavailable ?? o.description}
              title={
                last
                  ? item.key === 'auth.providers'
                    ? 'Keep at least one way to sign in'
                    : 'Keep at least one ticked'
                  : undefined
              }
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
        {filtering && shown.length === 0 && (
          <p className="settings__hint">Nothing matches “{query}”.</p>
        )}
      </div>
    </div>
  )
}

function OptionChipsControl({ item, id, value, disabled, onChange }: ControlProps) {
  const { options, accepts } = item
  const picker = useMemo(
    () =>
      multiPicker(
        (options ?? []).map((o) => ({
          value: o.value,
          label: o.label,
          detail: o.description,
          group: o.group,
          groupIcon: o.groupIcon,
        })),
        { accepts: accepts && ((v: string) => accepts.test(v)) },
      ),
    [options, accepts],
  )
  const list = asList(value)
  return (
    <MultiCombobox<string, PickerGroup>
      {...picker}
      id={id}
      aria-label={item.label}
      value={list}
      disabled={disabled}
      placeholder={list.length ? 'Add another' : 'Search, then pick'}
      allowClear
      allowCreate
      selectableGroups
      collapsibleGroups
      createSeparator=","
      onValueChange={(next: string[]) =>
        onChange({ value: item.kind === 'list' ? next : next.join(', ') })
      }
    />
  )
}

function ChipsControl(props: ControlProps) {
  if (props.item.options?.length) return <OptionChipsControl {...props} />
  return <FreeChipsControl {...props} />
}

function FreeChipsControl({ item, id, value, disabled, onChange }: ControlProps) {
  const list = asList(value)
  const [error, setError] = useState<string | null>(null)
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
        {entry?.reset ? (
          <StatusMark tone="needs-you" label="Will be removed" />
        ) : item.secretSet ? (
          <StatusMark tone="ready" label="Stored" />
        ) : (
          <StatusMark tone="draft" label="Not set" />
        )}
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

const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]
const ICO_SIGNATURE = [0x00, 0x00, 0x01, 0x00]

function startsWithBytes(bytes: Uint8Array, signature: number[]): boolean {
  return signature.every((b, i) => bytes[i] === b)
}

function sniffImage(bytes: Uint8Array): string | null {
  if (startsWithBytes(bytes, PNG_SIGNATURE)) return 'image/png'
  if (startsWithBytes(bytes, ICO_SIGNATURE)) return 'image/x-icon'
  const head = new TextDecoder().decode(bytes)
  return imageSource(head.startsWith('\ufeff') ? head.slice(1) : head)?.startsWith(
    'data:image/svg+xml',
  )
    ? 'image/svg+xml'
    : null
}

function base64Of(bytes: Uint8Array): string {
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  }
  return btoa(binary)
}

async function uploadedValue(file: File, rule: UploadRule): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer())
  if (bytes.length > rule.maxBytes) {
    throw new Error(
      `This file is ${formatBytes(bytes.length)}. Choose one up to ${formatBytes(rule.maxBytes, { down: true })}.`,
    )
  }
  const type = sniffImage(bytes)
  if (!type || !(type in rule.accept)) {
    throw new Error(`This file isn't a ${rule.types} image. Choose one of those.`)
  }
  const uri = `data:${type};base64,${base64Of(bytes)}`
  return rule.store === 'markup' ? `<img src="${uri}" alt="">` : uri
}

function rejectionText(rejection: FileUploadRejection, rule: UploadRule): string {
  if (rejection.errors.some((e) => e.code === 'too-many-files')) return 'Choose one file.'
  if (rejection.errors.some((e) => e.code === 'file-too-large')) {
    return `This file is ${formatBytes(rejection.file.size)}. Choose one up to ${formatBytes(rule.maxBytes, { down: true })}.`
  }
  return `This file isn't a ${rule.types} image. Choose one of those.`
}

function UploadControl({ item, id, value, disabled, onChange }: ControlProps) {
  const [files, setFiles] = useState<File[]>([])
  const [error, setError] = useState<string | null>(null)
  const rule = item.upload
  const preview = imageSource(value)
  const typed =
    typeof value === 'string' && !value.trim().toLowerCase().startsWith('data:') ? value : ''
  const latest = useRef(value)
  latest.current = value
  const pick = useRef<{ generation: number; before: SettingValue; produced?: string }>({
    generation: 0,
    before: value,
  })
  useEffect(
    () => () => {
      pick.current = { generation: pick.current.generation + 1, before: latest.current }
    },
    [],
  )
  useEffect(() => {
    const { before, produced } = pick.current
    if (sameValue(value, produced ?? before)) return
    pick.current = { generation: pick.current.generation + 1, before: value }
    setFiles([])
  }, [value])
  const restart = (before: SettingValue) => {
    pick.current = { generation: pick.current.generation + 1, before }
    return pick.current.generation
  }
  const settle = (generation: number, next: string) => {
    const current = pick.current
    if (current.generation !== generation || !sameValue(latest.current, current.before)) return
    current.produced = next
    onChange({ value: next })
  }
  const choose = (picked: File[]) => {
    setFiles(picked)
    setError(null)
    const file = picked[0]
    if (!file) return
    const generation = restart(latest.current)
    if (!rule) {
      void file.text().then((text) => settle(generation, text))
      return
    }
    uploadedValue(file, rule).then(
      (next) => settle(generation, next),
      (failure: Error) => {
        if (pick.current.generation !== generation) return
        setFiles([])
        setError(failure.message)
      },
    )
  }
  const remove = () => {
    const { before, produced } = pick.current
    restart(before)
    setFiles([])
    if (produced !== undefined && sameValue(latest.current, produced)) onChange({ value: before })
  }
  return (
    <div className="settings__control-stack" id={id}>
      {preview && (
        <img className="settings__logo-preview" src={preview} alt={`${item.label} preview`} />
      )}
      <FileUpload
        maxFiles={1}
        disabled={disabled}
        forcedState={error ? 'error' : undefined}
        accept={rule?.accept}
        maxSize={rule?.maxBytes}
        onFilesChange={choose}
        onFilesRejected={(rejections: FileUploadRejection[]) => {
          const first = rejections[0]
          setFiles([])
          if (first && rule) setError(rejectionText(first, rule))
        }}
      >
        <FileUpload.DropZone>
          <span className="settings__hint">
            {rule
              ? preview
                ? 'Drop a new file to replace it'
                : `Drop a ${rule.types} file, or click to choose one`
              : value
                ? 'Drop a new SVG file to replace it'
                : 'Drop an SVG file, or click to choose one'}
          </span>
        </FileUpload.DropZone>
        <FileUpload.FileList files={files} onRemove={remove} />
      </FileUpload>
      {error && (
        <p className="settings__error" role="alert">
          {error}
        </p>
      )}
      {rule?.link && (
        <TextInput
          aria-label={`${item.label}: web address or path`}
          value={typed}
          disabled={disabled}
          placeholder="Or a web address"
          onValueChange={(next: string) => {
            setError(null)
            setFiles([])
            restart(next)
            onChange({ value: next })
          }}
        />
      )}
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
  if (control === 'checks') return <ChecksControl {...props} />
  if (control === 'seg') {
    return (
      <Segmented
        type="single"
        size="small"
        aria-label={item.label}
        value={value === null ? '' : String(value)}
        disabled={disabled}
        onValueChange={(next: string) => next && onChange({ value: next })}
      >
        {(item.options ?? []).map((o) => (
          <Segmented.Item key={o.value} value={o.value}>
            {o.label}
          </Segmented.Item>
        ))}
      </Segmented>
    )
  }
  if (control === 'swatches') {
    return (
      <RadioGroup
        aria-label={item.label}
        variant="button"
        orientation="horizontal"
        value={value === null ? '' : String(value)}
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
        {control === 'model' && options.length > QUICK_FILTER_THRESHOLD ? (
          <Combobox<SettingOption>
            aria-label={item.label}
            items={options}
            value={options.find((o) => o.value === String(value)) ?? null}
            allowClear={false}
            disabled={disabled}
            filter={(option, query) => matchesAllTerms(option.label, query)}
            itemToStringLabel={(option) => option.label}
            itemToDisabled={(option) => !!option.unavailable}
            itemToLabel={(option) =>
              option.unavailable ? `${option.label} · ${option.unavailable}` : option.label
            }
            isItemEqualToValue={(a, b) => a.value === b.value}
            onValueChange={(next) => {
              if (next) onChange({ value: next.value })
            }}
          />
        ) : (
          <RadioGroup
            aria-label={item.label}
            variant="radio-block"
            orientation="vertical"
            value={value === null || value === undefined ? '' : String(value)}
            disabled={disabled}
            onValueChange={(next: string) => onChange({ value: next })}
          >
            {options.map((o) => (
              <RadioGroup.Item
                key={o.value}
                value={o.value}
                disabled={!!o.unavailable}
                description={o.unavailable ?? o.description}
              >
                {o.label}
              </RadioGroup.Item>
            ))}
          </RadioGroup>
        )}
        {control === 'model' && !item.pickOnly && (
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
        items={(item.options ?? []).map((o) => ({
          value: o.value,
          label: o.label,
          hint: o.unavailable,
          disabled: !!o.unavailable,
        }))}
        value={value === null || value === undefined ? undefined : String(value)}
        placeholder={placeholder}
        onValueChange={(next: string) => onChange({ value: next })}
      />
    )
  if (item.kind === 'list' || item.kind === 'map' || item.kind === 'json')
    return <TextAreaControl {...props} />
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

function pathLabel(label: string): ReactNode {
  return label.split(/(?<=[._])/).map((part, i) => (
    <Fragment key={i}>
      {i > 0 && <wbr />}
      {part}
    </Fragment>
  ))
}

export interface RowProps {
  item: SettingItem
  entry: DraftEntry | undefined
  value: SettingValue
  inUse?: string
  pending?: boolean
  lastChange?: string
  compact?: boolean
  lockSaid?: boolean
  readOnly?: boolean
  onEdit: (next: DraftEntry) => void
  onUndo: () => void
}

export function ConfigRow({
  item,
  entry,
  value,
  inUse,
  pending,
  lastChange,
  compact,
  lockSaid,
  readOnly,
  onEdit,
  onUndo,
}: RowProps) {
  const brand = useBrand()
  const id = useId()
  const helpId = `${id}-help`
  const editable = isEditable(item) && !readOnly
  const removeOnly = item.kind === 'readonly' && item.removeOnly
  const unsaved =
    item.kind === 'secret' || item.control === 'secret' ? secretEdited(entry) : !!entry
  const repairLabel = editable && !unsaved ? item.repairLabel : undefined
  const overridden = item.overridden ?? item.source === 'changed'
  const resetTo = item.resetValue === undefined ? item.defaultValue : item.resetValue
  const canReset =
    !entry?.reset &&
    (removeOnly
      ? !readOnly && !item.lockedReason
      : editable &&
        item.kind !== 'secret' &&
        item.control !== 'secret' &&
        overridden &&
        !sameValue(value, resetTo) &&
        !item.options?.find((o) => sameValue(o.value, resetTo))?.unavailable)
  const resetLabel = removeOnly
    ? 'Remove'
    : item.resetFrom === 'config_file'
      ? `Use the server's value (${shownValue(item, resetTo)})`
      : `Use the default (${shownValue(item, resetTo) || 'none'})`
  const placeholder = inUse
    ? `In use: ${inUse}`
    : isEmptyValue(item.defaultValue)
      ? 'Not set'
      : `In use: ${shownValue(item, item.defaultValue)} (default)`
  const stated =
    item.kind === 'readonly' ||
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
    >
      <div className="settings__row-head">
        {stated ? (
          <span
            className="settings__label"
            id={`${id}-label`}
            title={removeOnly ? item.label : item.key}
          >
            {removeOnly ? pathLabel(item.label) : item.label}
          </span>
        ) : (
          <label className="settings__label" htmlFor={id} title={item.key}>
            {item.label}
          </label>
        )}
        {unsaved && <StatusMark tone="needs-you" label="Unsaved" />}
        {pending && !unsaved && (
          <StatusMark tone="needs-you" label="Saved · waiting for a restart" />
        )}
        {!pending && editable && item.effect !== 'live' && (
          <span title={`${brand.full} keeps using the old value until it restarts.`}>
            <Badge variant="pill" color="gray-inverse">
              {item.effect === 'deploy' ? 'Needs a redeploy' : 'Needs a restart'}
            </Badge>
          </span>
        )}
        {item.lockedReason && (
          <Badge variant="pill" color="gray-inverse">
            Set by the server
          </Badge>
        )}
      </div>
      <div className="settings__row-control">
        {stated ? (
          <p className="settings__readonly" aria-labelledby={`${id}-label`}>
            {item.kind === 'readonly'
              ? removeOnly && entry?.reset
                ? 'Removed on save'
                : formatValue(item, value)
              : item.kind === 'select'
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
          repairLabel ||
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
            {repairLabel && (
              <Button variant="inline" size="small" onClick={() => onEdit({ value, repair: true })}>
                {repairLabel}
              </Button>
            )}
            {canReset && (
              <Button
                variant="inline"
                size="small"
                aria-label={removeOnly ? `Remove ${item.label}` : undefined}
                onClick={() => onEdit({ value: removeOnly ? null : resetTo, reset: true })}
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

const FIXED_OPENING = /^(The (default|analysis|product|built-in|first)\b|Any domain|Nothing\.)/

interface ReviewProps {
  open: boolean
  changes: SettingsChange[]
  consequence?: (change: SettingsChange) => string | undefined
  emptyMeaning?: (change: SettingsChange, side: 'before' | 'after') => string | undefined
  saving: boolean
  error: string | null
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
  const brand = useBrand()
  const [ack, setAck] = useState(false)
  useEffect(() => {
    if (open) setAck(false)
  }, [open])
  const risky = changes.filter((c) => c.item.needsConfirmation)
  const restart = changes.filter((c) => c.item.effect !== 'live')
  const describe = (c: SettingsChange, side: 'before' | 'after') => {
    if (side === 'before' && c.item.repairLabel) return 'Invalid saved value'
    if (c.item.removeOnly && side === 'after' && c.reset) return 'Removed'
    const value = side === 'before' ? c.before : c.after
    if (c.item.kind !== 'secret' && c.item.control !== 'secret' && isEmptyValue(value)) {
      const meaning = emptyMeaning?.(c, side)
      if (meaning)
        return `empty, so ${meaning.replace(FIXED_OPENING, (opening) => opening.toLowerCase())}`
    }
    return shownValue(c.item, value, side === 'after' && c.reset)
  }
  return (
    <DialogShell
      open={open}
      title={`Review ${pluralize(changes.length, 'change')}`}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={saving}>
            Keep editing
          </Button>
          <Button onClick={onSave} disabled={saving || (risky.length > 0 && !ack)}>
            {saving ? 'Saving…' : `Save ${pluralize(changes.length, 'change')}`}
          </Button>
        </>
      }
    >
      <div className="settings__review">
        <div className="settings__review-changes" tabIndex={0} role="group" aria-label="Changes">
          {changes.map((c) => {
            const what = consequence?.(c) ?? (c.item.needsConfirmation ? c.item.help : undefined)
            return (
              <div key={c.item.key} className="settings__change">
                <p className="settings__label">
                  {c.item.removeOnly ? pathLabel(c.item.label) : c.item.label}
                </p>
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
        </div>
        {restart.length > 0 && (
          <div className="settings__restart-note">
            <p>
              <strong>
                {restart.length === changes.length
                  ? pluralWord(
                      changes.length,
                      `This applies after ${brand.full} restarts.`,
                      `These apply after ${brand.full} restarts.`,
                    )
                  : `${pluralize(restart.length, 'change')} of these apply after ${brand.full} restarts.`}
              </strong>{' '}
              Until then {brand.full} keeps using the old values. A restart pauses chat and the API
              for about a minute.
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
  reason?: string | null
  onRestart?: () => Promise<string>
}

export function RestartBanner({ state }: { state: RestartState }) {
  const brand = useBrand()
  const [showList, setShowList] = useState(false)
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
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
            {pluralize(
              pending.length,
              "saved change isn't live yet.",
              "saved changes aren't live yet.",
            )}
          </strong>{' '}
          {names} {pluralWord(pending.length, 'applies', 'apply')} after {brand.full} restarts.
          {failed && <> {failed}</>}
        </span>
        <span className="settings__banner-actions">
          <Button variant="secondary" size="small" onClick={() => setShowList(true)}>
            See changes
          </Button>
          {state.canRestart && state.onRestart ? (
            <Button size="small" onClick={() => setAsking(true)}>
              Restart now
            </Button>
          ) : (
            <Button variant="secondary" size="small" onClick={() => setAsking(true)}>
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
          <Button variant="secondary" onClick={() => setShowList(false)}>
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
          These are saved, but {brand.full} keeps using the old values until it restarts.
        </p>
      </DialogShell>
      {state.canRestart && state.onRestart ? (
        <ConfirmAction
          open={asking}
          title={`Restart ${brand.full}?`}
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
                setFailed(null)
                setDone(message)
              },
              (err: unknown) => {
                setBusy(false)
                setAsking(false)
                setFailed(err instanceof Error ? err.message : 'The restart could not be started.')
              },
            )
          }}
        />
      ) : (
        <DialogShell
          open={asking}
          title={`Ask your server operator to restart ${brand.full}`}
          onDismiss={() => setAsking(false)}
          actions={
            <Button variant="secondary" onClick={() => setAsking(false)}>
              Close
            </Button>
          }
        >
          <p>{state.reason ?? "This server can't restart itself from the admin page."}</p>
          <p>
            Send them this:{' '}
            <em>
              “Please restart {brand.full} so these saved settings take effect: {names}.”
            </em>
          </p>
        </DialogShell>
      )}
    </>
  )
}

export { AppLink } from './AppLink'
import { AppLink } from './AppLink'
import { PageSkeleton } from './PageSkeleton'
import { SideNav, SideNavPage, SideNavSkeleton, type SideNavItem } from './SideNavPage'
import { Segmented } from './Segmented'
import { pluralize, pluralWord } from './pluralize'
import { formatBytes, formatNumber } from './numberFormat'

export interface AreaNavItem {
  id: string
  name: string
  href: string
  issues?: number
  operator?: boolean
}

export interface AreaNavProps {
  overviewHref: string
  historyHref?: string
  attentionCount?: number
  areas: AreaNavItem[]
  current: string
}

export function AreaNav({
  overviewHref,
  historyHref,
  attentionCount,
  areas,
  current,
}: AreaNavProps) {
  const needs = (n?: number) => pluralWord(n ?? 0, 'thing needs attention', 'things need attention')
  const items: SideNavItem[] = [
    {
      id: 'overview',
      label: 'Overview',
      href: overviewHref,
      count: attentionCount,
      countLabel: needs(attentionCount),
    },
    ...areas.map((a, i) => ({
      id: a.id,
      label: a.name,
      href: a.href,
      count: a.issues,
      countLabel: needs(a.issues),
      separated: i === 0 || !!a.operator,
    })),
    ...(historyHref
      ? [{ id: 'history', label: 'Change history', href: historyHref, separated: true }]
      : []),
  ]
  return (
    <SideNav
      title="Instance settings"
      label="Instance settings areas"
      items={items}
      current={current}
    />
  )
}

export interface SearchEntry {
  id: string
  title: string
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
  answers?: (query: string) => string[]
}

export function SearchBox({
  value,
  onChange,
  onSubmit,
}: {
  value: string
  onChange: (q: string) => void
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

export function useOpenTopResult<T>(data: T, query: string, search: SettingsSearch<T> | undefined) {
  const router = useRouter()
  return () => {
    if (!search || !query.trim()) return
    const { answers, strong } = rankSearch(data, query, search)
    const top = answers[0] ?? strong[0]
    if (top) router.history.push(top.href)
  }
}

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
      <SectionCard
        id={`results-${slug(title)}`}
        title={title}
        meta={pluralize(list.length, 'result')}
      >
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

export interface HistoryEntry {
  id: string
  at: string
  when?: string
  who: string
  areaName?: string
  areas?: string[]
  items: string[]
  lines?: { text: string; href?: string }[]
}

export function HistoryList({ entries }: { entries: HistoryEntry[] }) {
  if (!entries.length) return <StateView state="empty" message="No changes recorded yet." />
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

export function SettingsFrame({ children, nav }: { children: ReactNode; nav?: ReactNode }) {
  return (
    <div className="settings">
      <SideNavPage nav={nav === undefined ? <SideNavSkeleton /> : nav}>
        <div className="settings__main">{children}</div>
      </SideNavPage>
    </div>
  )
}

export function SettingsPending({ nav, label }: { nav?: AreaNavProps; label?: ReactNode }) {
  return (
    <SettingsFrame nav={nav ? <AreaNav {...nav} /> : undefined}>
      <PageSkeleton kind="form" label={label} />
    </SettingsFrame>
  )
}
