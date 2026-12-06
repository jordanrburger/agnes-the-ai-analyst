import {
  Button,
  ButtonInline,
  Combobox,
  FileUpload,
  FormGroup,
  Label,
  RadioGroup,
  setServerFieldErrors,
  setSubmitError,
  TextInput,
  useAppForm,
  useFieldContext,
  type FileUploadRejection,
  type FileUploadRejectionCode,
} from '@keboola/design'
import type { LANGUAGE_MODE } from '@keboola/design/editors'
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
  type RefObject,
} from 'react'
import { humanError } from '../api/errorMessages'
import { toast } from './toast'
import { ApiError } from '../api/errors'
import type { CodeTool } from './CodeField'
import { ConfirmAction } from './ConfirmAction'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from './quickFilter'
import { LeaveGuard, onlyParamsChanged } from './leaveGuard'
import type { QueryLike } from './IndexPage'
import { pageLoadFailed } from './LoadFailed'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { PersonPicker, type PersonOption } from './PersonPicker'
import { PageSkeleton, SkeletonBlock } from './PageSkeleton'
import { SectionCard } from './SectionCard'
import { UrlTabs, type UrlTab } from './UrlTabs'
import { formatBytes } from './numberFormat'
import './patterns.css'

const CodeField = lazy(() => import('./CodeField'))

export type ComputedNode = ReactNode | ((values: FormValues) => ReactNode)

interface FieldBase {
  name: string
  label: string
  help?: ComputedNode
  tooltip?: ReactNode
  visibleWhen?: (values: FormValues) => boolean
  problems?: readonly string[]
}

export interface FieldPattern {
  regex: string
  message: string
}

export interface TextLimits {
  maxLength?: number
  pattern?: FieldPattern
}

export type FileAccept = Record<string, string[]>

export type FormField =
  | (FieldBase &
      TextLimits & {
        kind: 'text'
        required?: boolean
        placeholder?: string
        type?: 'email' | 'date'
        suggest?: FieldSuggest
      })
  | (FieldBase & {
      kind: 'number'
      required?: boolean
      min?: number
      max?: number
      placeholder?: string
    })
  | (FieldBase &
      TextLimits & {
        kind: 'multiline'
        required?: boolean
        placeholder?: string
        minRows?: number
        action?: FieldAction
      })
  | (FieldBase & { kind: 'toggle' })
  | (FieldBase & {
      kind: 'select'
      required?: boolean
      options: SelectOption[]
      loading?: boolean
    })
  | (FieldBase & {
      kind: 'secret'
      state: SecretState
      input?: 'password' | 'text' | 'multiline'
      placeholder?: string
      pinned?: ReactNode
    })
  | (FieldBase & {
      kind: 'file'
      required?: boolean
      accept?: FileAccept
      maxSize?: number
      current?: ReactNode
    })
  | (FieldBase & {
      kind: 'code'
      required?: boolean
      placeholder?: string
      mode?: LANGUAGE_MODE
      inputLocked?: boolean
      compareTo?: string
      compareLabel?: string
      tools?: CodeTool[]
    })
  | (FieldBase & { kind: 'readonly'; value: ComputedNode; autoComplete?: 'username' })
  | (FieldBase & {
      kind: 'person'
      search: (term: string, values: FormValues) => Promise<PersonOption[]>
      source: string | ((values: FormValues) => string)
      initial?: PersonOption | null
      placeholder?: string
    })
  | (FieldBase & {
      kind: 'choice'
      required?: boolean
      requiredMessage?: string
      options: ChoiceOption[]
      layout?: 'stack' | 'columns'
      disabled?: boolean
    })
  | (FieldBase & { kind: 'custom'; render: (field: CustomFieldProps) => ReactNode })

export interface ChoiceOption {
  value: string
  label: string
  body?: ReactNode
  meta?: ReactNode
}

export interface CustomFieldProps {
  label: string
  help?: ReactNode
  value: string
  onChange: (value: string) => void
  errors: string[]
}

export interface FieldAction {
  label: string
  run: () => Promise<string | null>
}

export interface FieldSuggestion {
  value: string
  label?: string
}

export interface FieldSuggest {
  label: string
  busyLabel: string
  load: (values: FormValues) => Promise<FieldSuggestion[]>
  loaded: (count: number) => string
  empty: (values: FormValues) => string
  unavailable?: (values: FormValues) => string | null
  dependsOn?: string[]
}

export interface SelectOption {
  value: string
  label: string
  hint?: ReactNode
  unavailable?: string | null
  group?: string | null
}

interface SelectGroup {
  label: string
  items: SelectOption[]
}

function grouped(options: readonly SelectOption[]): (SelectOption | SelectGroup)[] {
  if (!options.some((option) => option.group)) return [...options]
  const groups: SelectGroup[] = []
  for (const option of options) {
    const label = option.group ?? ''
    const group = groups.find((entry) => entry.label === label)
    if (group) group.items.push(option)
    else groups.push({ label, items: [option] })
  }
  return groups
}

export type SecretState = 'set' | 'unset' | 'pinned'

export type FormValue = string | number | boolean | File | null
export type FormValues = Record<string, FormValue>

export interface TestResult {
  ok: boolean
  message: string
}

export interface SectionTest {
  label: string
  run: (values: FormValues) => Promise<TestResult>
}

export interface FormSection {
  id: string
  title: string
  description?: ReactNode
  badges?: ReactNode
  collapsible?: 'open' | 'closed'
  intro?: ReactNode
  fields: FormField[]
  values: FormValues
  revision?: string
  submitLabel?: string
  submitDisabled?: boolean
  hideSubmit?: boolean
  inlineSubmit?: boolean
  onValuesChange?: (values: FormValues) => void
  disableSubmitUntilDirty?: boolean
  submitConfirm?: SubmitConfirm | ((values: FormValues) => SubmitConfirm | null)
  test?: SectionTest
  onSubmit: (values: FormValues) => Promise<unknown>
}

export interface FormBodySection {
  id: string
  title: string
  description?: ReactNode
  badges?: ReactNode
  collapsible?: 'open' | 'closed'
  intro?: ReactNode
  body: (onDirtyChange: (dirty: boolean) => void) => ReactNode
}

export type FormPageSection = FormSection | FormBodySection

export interface SubmitConfirm {
  title: string
  body?: ReactNode
  label: string
  tone?: 'primary' | 'danger'
}

export interface DangerAction {
  id: string
  title: string
  description: ReactNode
  actionLabel: string
  confirmTitle: string
  confirmBody?: ReactNode
  confirmLabel: string
  busyLabel?: string
  resetSections?: string[]
  onConfirm: () => Promise<unknown>
}

export interface FormPageTabs<T> {
  label: string
  form: { id: string; title: ReactNode }
  others: (data: T) => UrlTab[]
}

export interface FormPageProps<T> {
  query: QueryLike<T>
  header: (data: T) => PageHeaderProps
  notes?: (data: T) => ReactNode
  sections: (data: T) => FormPageSection[]
  danger?: (data: T) => DangerAction[]
  tabs?: FormPageTabs<T>
  loading: ReactNode
  failed?: ReactNode
  width?: 'narrow'
  viewParams?: readonly string[]
  children?: ReactNode
}

function message(error: unknown): string {
  return humanError(error)
}

function ReadonlyRow({
  label,
  value,
  help,
  name,
  autoComplete,
}: {
  label: string
  value: ReactNode
  help?: ReactNode
  name?: string
  autoComplete?: 'username'
}) {
  const credential = autoComplete && typeof value === 'string'
  return (
    <div className="form-page__readonly" role="group" aria-label={label}>
      <span className="form-page__readonly-label">{label}</span>
      {credential ? (
        <TextInput
          aria-label={label}
          name={name}
          value={value}
          readOnly
          autoComplete={autoComplete}
        />
      ) : (
        <div className="form-page__readonly-value">{value}</div>
      )}
      {help && <p className="form-page__readonly-help">{help}</p>}
    </div>
  )
}

type SecretField = Extract<FormField, { kind: 'secret' }>

function secretPlaceholder(spec: SecretField): string | undefined {
  if (spec.state === 'set') return 'Stored — enter a new value to replace it'
  return spec.placeholder
}

function isEditable(spec: FormField): boolean {
  if (spec.kind === 'readonly') return false
  return !(spec.kind === 'secret' && spec.state === 'pinned')
}

function editableNames(fields: FormField[]): Set<string> {
  return new Set(fields.filter(isEditable).map((f) => f.name))
}

function namesOfKind(fields: FormField[], kind: FormField['kind']): Set<string> {
  return new Set(fields.filter((f) => f.kind === kind).map((f) => f.name))
}

function resolve(node: ComputedNode, values: FormValues): ReactNode {
  return typeof node === 'function' ? node(values) : node
}

function isVisible(spec: FormField, values: FormValues): boolean {
  return spec.visibleWhen?.(values) ?? true
}

function isComputed(spec: FormField): boolean {
  return (
    spec.visibleWhen !== undefined ||
    typeof spec.help === 'function' ||
    (spec.kind === 'person' && typeof spec.source === 'function') ||
    (spec.kind === 'readonly' && typeof spec.value === 'function') ||
    (spec.kind === 'text' && spec.suggest !== undefined)
  )
}

function clearedValue(spec: FormField | undefined, value: FormValue): FormValue {
  if (spec?.kind === 'secret') return ''
  if (spec?.kind === 'file') return null
  return value
}

interface SectionScope {
  field: (name: string) => string
  plain: (values: FormValues) => FormValues
  scoped: (values: FormValues) => FormValues
}

function sectionScope(sectionId: string): SectionScope {
  const prefix = `${sectionId.replace(/[^A-Za-z0-9_-]/g, '-')}__`
  const field = (name: string) => `${prefix}${name}`
  return {
    field,
    plain: (values) =>
      Object.fromEntries(
        Object.entries(values).flatMap(([name, value]) =>
          name.startsWith(prefix) ? [[name.slice(prefix.length), value]] : [],
        ),
      ),
    scoped: (values) =>
      Object.fromEntries(Object.entries(values).map(([name, value]) => [field(name), value])),
  }
}

function initialValues(section: FormSection): FormValues {
  const values: FormValues = {}
  for (const spec of section.fields.filter(isEditable)) {
    values[spec.name] = clearedValue(spec, section.values[spec.name] ?? null)
  }
  return values
}

function submittedValues(fields: FormField[], value: FormValues): FormValues {
  const secrets = namesOfKind(fields, 'secret')
  const files = namesOfKind(fields, 'file')
  const hidden = new Set(fields.filter((f) => !isVisible(f, value)).map((f) => f.name))
  return Object.fromEntries(
    Object.entries(value).filter(([name, v]) => {
      if (hidden.has(name)) return false
      if (secrets.has(name)) return typeof v === 'string' && v.trim() !== ''
      if (files.has(name)) return v instanceof File
      return true
    }),
  )
}

function characterCount(value: FormValue): number {
  return typeof value === 'string' ? Array.from(value).length : 0
}

function textError(limits: TextLimits, value: FormValue): string | undefined {
  if (typeof value !== 'string' || value === '') return undefined
  if (limits.maxLength !== undefined && characterCount(value) > limits.maxLength) {
    return `Use at most ${limits.maxLength} characters.`
  }
  if (limits.pattern && !new RegExp(limits.pattern.regex).test(value)) {
    return limits.pattern.message
  }
  return undefined
}

function hasLimits(spec: FormField): spec is Extract<FormField, { kind: 'text' | 'multiline' }> {
  return (
    (spec.kind === 'text' || spec.kind === 'multiline') &&
    (spec.maxLength !== undefined || spec.pattern !== undefined)
  )
}

function LengthCounter({ value, max }: { value: FormValue; max: number }) {
  const count = characterCount(value)
  return (
    <span className={`form-page__counter${count > max ? ' form-page__counter--over' : ''}`}>
      {count} / {max}
    </span>
  )
}

function formatTypes(accept: FileAccept): string {
  const extensions = [
    ...new Set(
      Object.values(accept).flatMap((list) => list.map((e) => e.replace(/^\./, '').toUpperCase())),
    ),
  ]
  if (extensions.length <= 1) return extensions.join('')
  return `${extensions.slice(0, -1).join(', ')} or ${extensions[extensions.length - 1]}`
}

function fileConstraints(spec: FileField): string | null {
  const types = spec.accept ? formatTypes(spec.accept) : ''
  const size = spec.maxSize !== undefined ? formatBytes(spec.maxSize, { down: true }) : ''
  if (types && size) return `${types}, up to ${size}.`
  if (types) return `${types}.`
  if (size) return `Up to ${size}.`
  return null
}

function rejectionMessage(spec: FileField, rejection: FileUploadRejection): string {
  const name = rejection.file.name
  const copy: Record<FileUploadRejectionCode, string> = {
    'file-invalid-type': `${name} is not an accepted file type.`,
    'file-too-large': `${name} is larger than ${spec.maxSize !== undefined ? formatBytes(spec.maxSize, { down: true }) : 'the limit'}.`,
    'file-too-small': `${name} is empty.`,
    'too-many-files': 'Choose one file.',
  }
  const code = rejection.errors[0]?.code
  return code !== undefined && code in copy
    ? copy[code as FileUploadRejectionCode]
    : `${name} cannot be used.`
}

function errorText(error: unknown): string | undefined {
  if (typeof error === 'string') return error
  if (error && typeof error === 'object' && 'message' in error) return String(error.message)
  return undefined
}

type FileField = Extract<FormField, { kind: 'file' }>

function FileInput({
  spec,
  help,
  value,
  errors,
  onChange,
}: {
  spec: FileField
  help: ReactNode
  value: FormValue
  errors: readonly unknown[]
  onChange: (file: File | null) => void
}) {
  const inputId = useId()
  const [rejected, setRejected] = useState<string[]>([])
  const file = value instanceof File ? value : null
  const messages = [
    ...rejected,
    ...errors.map(errorText).filter((e): e is string => e !== undefined),
  ]
  const constraints = fileConstraints(spec)
  return (
    <FormGroup state={messages.length > 0 ? 'error' : 'default'}>
      <Label htmlFor={inputId}>
        {spec.label}
        {spec.required && <Label.Required />}
      </Label>
      {spec.current && <p className="form-page__file-current">Current file: {spec.current}</p>}
      <FileUpload
        accept={spec.accept}
        maxSize={spec.maxSize}
        maxFiles={1}
        multiple={false}
        onFilesChange={(files) => {
          if (files.length === 0) return
          setRejected([])
          onChange(files[0] ?? null)
        }}
        onFilesRejected={(rejections) => {
          setRejected(rejections.map((rejection) => rejectionMessage(spec, rejection)))
          onChange(null)
        }}
      >
        <FileUpload.DropZone inputId={inputId} />
        {file && (
          <FileUpload.FileList
            files={[file]}
            invalid={messages.length > 0}
            onRemove={() => onChange(null)}
          />
        )}
      </FileUpload>
      {constraints && <FormGroup.Help>{constraints}</FormGroup.Help>}
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
      <FormGroup.Error errors={messages} />
    </FormGroup>
  )
}

function SearchableSelect({
  spec,
  help,
  value,
  errors,
  onChange,
}: {
  spec: Extract<FormField, { kind: 'select' }>
  help: ReactNode
  value: FormValue
  errors: readonly unknown[]
  onChange: (value: string) => void
}) {
  const inputId = useId()
  const messages = errors.map(errorText).filter((e): e is string => e !== undefined)
  const items = useMemo(() => grouped(spec.options), [spec.options])
  return (
    <FormGroup state={messages.length > 0 ? 'error' : 'default'}>
      <Label htmlFor={inputId}>
        {spec.label}
        {spec.required && <Label.Required />}
      </Label>
      <Combobox<SelectOption, SelectGroup>
        id={inputId}
        items={items}
        value={spec.options.find((option) => option.value === value) ?? null}
        allowClear={false}
        filter={(option, query) => matchesAllTerms(option.label, query)}
        itemToStringLabel={(option) => option.label}
        itemToDisabled={(option) => !!option.unavailable}
        isLoading={spec.loading}
        itemToLabel={(option) =>
          option.hint ? (
            <span className="tw:flex tw:flex-col">
              <span>
                {option.unavailable ? `${option.label} · ${option.unavailable}` : option.label}
              </span>
              <span className="tw:text-xs tw:text-muted-foreground">{option.hint}</span>
            </span>
          ) : option.unavailable ? (
            `${option.label} · ${option.unavailable}`
          ) : (
            option.label
          )
        }
        isItemEqualToValue={(a, b) => a.value === b.value}
        onValueChange={(next) => {
          if (next) onChange(next.value)
        }}
      />
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
      <FormGroup.Error errors={messages} />
    </FormGroup>
  )
}

function ChoiceField({
  spec,
  help,
  value,
  errors,
  onChange,
}: {
  spec: Extract<FormField, { kind: 'choice' }>
  help: ReactNode
  value: FormValue
  errors: readonly unknown[]
  onChange: (value: string) => void
}) {
  const labelId = useId()
  const messages = errors.map(errorText).filter((e): e is string => e !== undefined)
  const chosen = spec.options.some((option) => option.value === value) ? String(value) : null
  return (
    <FormGroup state={messages.length > 0 ? 'error' : 'default'}>
      <Label id={labelId}>
        {spec.label}
        {spec.required && <Label.Required />}
      </Label>
      <RadioGroup
        aria-labelledby={labelId}
        variant="radio-block"
        orientation="vertical"
        className={`form-page__choices form-page__choices--${spec.layout ?? 'stack'}`}
        value={chosen}
        disabled={spec.disabled}
        onValueChange={(next: string) => onChange(next)}
      >
        {spec.options.map((option) => (
          <RadioGroup.Item key={option.value} value={option.value} description={option.meta}>
            <span className="form-page__choice">
              <span>{option.label}</span>
              {option.body && <span className="form-page__choice-body">{option.body}</span>}
            </span>
          </RadioGroup.Item>
        ))}
      </RadioGroup>
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
      <FormGroup.Error errors={messages} />
    </FormGroup>
  )
}

function PersonField({
  spec,
  help,
  errors,
  values,
  onChange,
}: {
  spec: Extract<FormField, { kind: 'person' }>
  help: ReactNode
  errors: readonly unknown[]
  values: FormValues
  onChange: (value: string) => void
}) {
  const inputId = useId()
  const [chosen, setChosen] = useState<PersonOption | null>(spec.initial ?? null)
  const messages = errors.map(errorText).filter((e): e is string => e !== undefined)
  return (
    <FormGroup state={messages.length > 0 ? 'error' : 'default'}>
      <Label htmlFor={inputId}>{spec.label}</Label>
      <PersonPicker
        id={inputId}
        search={(term) => spec.search(term, values)}
        source={typeof spec.source === 'function' ? spec.source(values) : spec.source}
        value={chosen}
        placeholder={spec.placeholder}
        onChange={(person) => {
          setChosen(person)
          onChange(person?.id ?? '')
        }}
      />
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
      <FormGroup.Error errors={messages} />
    </FormGroup>
  )
}

function FieldActionButton({
  action,
  onValue,
}: {
  action: FieldAction
  onValue: (value: string) => void
}) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      const value = await action.run()
      if (value !== null) onValue(value)
    } finally {
      setBusy(false)
    }
  }
  return (
    <ButtonInline type="button" disabled={busy} onClick={() => void run()}>
      {action.label}
    </ButtonInline>
  )
}

function SuggestButton({
  suggest,
  values,
  onLoaded,
}: {
  suggest: FieldSuggest
  values: FormValues
  onLoaded: (options: FieldSuggestion[]) => void
}) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    const blocked = suggest.unavailable?.(values)
    if (blocked) {
      toast(blocked, 'error')
      return
    }
    setBusy(true)
    try {
      const options = await suggest.load(values)
      onLoaded(options)
      if (options.length === 0) toast(suggest.empty(values), 'info')
      else toast(suggest.loaded(options.length), 'success')
    } catch (error) {
      toast(`${humanError(error)} Type the name instead.`, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <ButtonInline type="button" disabled={busy} onClick={() => void run()}>
      {busy ? suggest.busyLabel : suggest.label}
    </ButtonInline>
  )
}

function SuggestingText({
  suggest,
  values,
  children,
}: {
  suggest: FieldSuggest | undefined
  values: FormValues
  children: (list: string | undefined, button: ReactNode) => ReactNode
}) {
  const listId = useId()
  const basis = JSON.stringify((suggest?.dependsOn ?? []).map((name) => values[name] ?? ''))
  const [loaded, setLoaded] = useState<{ basis: string; options: FieldSuggestion[] }>({
    basis,
    options: [],
  })
  if (!suggest) return children(undefined, null)
  const options = loaded.basis === basis ? loaded.options : []
  return (
    <>
      {children(
        listId,
        <SuggestButton
          suggest={suggest}
          values={values}
          onLoaded={(next) => setLoaded({ basis, options: next })}
        />,
      )}
      <datalist id={listId}>
        {options.map((option) => (
          <option key={option.value} value={option.value} label={option.label} />
        ))}
      </datalist>
    </>
  )
}

function ShownProblems({ problems }: { problems: readonly string[] }) {
  const field = useFieldContext<string>()
  const target = useRef(field)
  target.current = field
  useEffect(() => {
    const shown = problems.length > 0 ? [...problems] : undefined
    target.current.setMeta((meta) =>
      meta.errorMap.onServer === undefined && shown === undefined
        ? meta
        : {
            ...meta,
            isBlurred: shown !== undefined || meta.isBlurred,
            errorMap: { ...meta.errorMap, onServer: shown },
          },
    )
  }, [problems])
  return null
}

function FieldProblems({
  form,
  name,
  problems,
}: {
  form: SectionForm
  name: string
  problems: readonly string[]
}) {
  useEffect(() => {
    const shown = problems.length > 0 ? [...problems] : undefined
    form.setFieldMeta(name, (meta) =>
      meta === undefined || (meta.errorMap.onServer === undefined && shown === undefined)
        ? meta
        : {
            ...meta,
            isBlurred: shown !== undefined || meta.isBlurred,
            errorMap: { ...meta.errorMap, onServer: shown },
          },
    )
  }, [form, name, problems])
  return null
}

function FieldControl({
  spec,
  form,
  scope,
  values,
}: {
  spec: FormField
  form: SectionForm
  scope: SectionScope
  values: FormValues
}) {
  const help = resolve(spec.help, values)
  if (spec.kind === 'readonly') {
    return (
      <ReadonlyRow
        label={spec.label}
        value={resolve(spec.value, values)}
        help={help}
        name={spec.name}
        autoComplete={spec.autoComplete}
      />
    )
  }
  if (spec.kind === 'secret' && spec.state === 'pinned') {
    return <ReadonlyRow label={spec.label} value={spec.pinned ?? 'Set on the server'} help={help} />
  }
  const control = (
    <form.AppField
      name={scope.field(spec.name)}
      validators={
        hasLimits(spec)
          ? {
              onChange: ({ value, fieldApi }) =>
                isVisible(spec, scope.plain(fieldApi.form.state.values))
                  ? textError(spec, value)
                  : undefined,
            }
          : spec.kind === 'choice' && spec.required
            ? {
                onSubmit: ({ value, fieldApi }) =>
                  isVisible(spec, scope.plain(fieldApi.form.state.values)) &&
                  !spec.options.some((option) => option.value === value)
                    ? (spec.requiredMessage ?? 'Choose one.')
                    : undefined,
              }
            : undefined
      }
    >
      {(field) => {
        switch (spec.kind) {
          case 'text':
            return (
              <SuggestingText suggest={spec.suggest} values={values}>
                {(list, suggestButton) => (
                  <field.TextField
                    label={spec.label}
                    help={help}
                    required={spec.required}
                    placeholder={spec.placeholder}
                    type={spec.type}
                    list={list}
                    action={
                      suggestButton ? (
                        <span className="form-page__field-tools">
                          {spec.maxLength !== undefined && (
                            <LengthCounter value={field.state.value} max={spec.maxLength} />
                          )}
                          {suggestButton}
                        </span>
                      ) : (
                        spec.maxLength !== undefined && (
                          <LengthCounter value={field.state.value} max={spec.maxLength} />
                        )
                      )
                    }
                  />
                )}
              </SuggestingText>
            )
          case 'number':
            return (
              <field.NumberField
                label={spec.label}
                help={help}
                required={spec.required}
                min={spec.min}
                max={spec.max}
                placeholder={spec.placeholder}
              />
            )
          case 'multiline':
            return (
              <field.TextareaField
                label={spec.label}
                help={help}
                required={spec.required}
                placeholder={spec.placeholder}
                minRows={spec.minRows}
                maxRows={spec.minRows}
                action={
                  (spec.action || spec.maxLength !== undefined) && (
                    <span className="form-page__field-tools">
                      {spec.maxLength !== undefined && (
                        <LengthCounter value={field.state.value} max={spec.maxLength} />
                      )}
                      {spec.action && (
                        <FieldActionButton
                          action={spec.action}
                          onValue={(value) => field.handleChange(value)}
                        />
                      )}
                    </span>
                  )
                }
              />
            )
          case 'code':
            return (
              <Suspense fallback={<SkeletonBlock label={`Loading ${spec.label}`} lines={6} />}>
                {spec.problems && <ShownProblems problems={spec.problems} />}
                <CodeField
                  label={spec.label}
                  value={String(field.state.value ?? '')}
                  help={help}
                  required={spec.required}
                  placeholder={spec.placeholder}
                  mode={spec.mode}
                  inputLocked={spec.inputLocked}
                  compareTo={spec.compareTo}
                  compareLabel={spec.compareLabel}
                  tools={spec.tools}
                  onValue={(value) => field.handleChange(value)}
                />
              </Suspense>
            )
          case 'custom':
            return spec.render({
              label: spec.label,
              help,
              value: String(field.state.value ?? ''),
              onChange: (value) => field.handleChange(value),
              errors: field.state.meta.errors.filter(Boolean).map(String),
            })
          case 'toggle':
            return <field.SwitchField description={help}>{spec.label}</field.SwitchField>
          case 'file':
            return (
              <FileInput
                spec={spec}
                help={help}
                value={field.state.value}
                errors={field.state.meta.errors}
                onChange={(file) => field.handleChange(file)}
              />
            )
          case 'select':
            if (spec.loading || spec.options.length > QUICK_FILTER_THRESHOLD)
              return (
                <SearchableSelect
                  spec={spec}
                  help={help}
                  value={field.state.value}
                  errors={field.state.meta.errors}
                  onChange={(next) => field.handleChange(next)}
                />
              )
            return (
              <field.SelectField
                label={spec.label}
                tooltip={spec.tooltip}
                help={help}
                required={spec.required}
                items={spec.options.map((option) => ({
                  value: option.value,
                  label: option.label,
                  hint: option.unavailable ?? option.hint,
                  disabled: !!option.unavailable,
                }))}
              />
            )
          case 'choice':
            return (
              <ChoiceField
                spec={spec}
                help={help}
                value={field.state.value}
                errors={field.state.meta.errors}
                onChange={(next) => field.handleChange(next)}
              />
            )
          case 'person':
            return (
              <PersonField
                spec={spec}
                help={help}
                errors={field.state.meta.errors}
                values={values}
                onChange={(next) => field.handleChange(next)}
              />
            )
          case 'secret':
            if (spec.input === 'multiline') {
              return (
                <field.TextareaField
                  label={spec.label}
                  help={help}
                  placeholder={secretPlaceholder(spec)}
                  spellCheck={false}
                />
              )
            }
            if (spec.input === 'text') {
              return (
                <field.TextField
                  label={spec.label}
                  help={help}
                  placeholder={secretPlaceholder(spec)}
                  autoComplete="off"
                  spellCheck={false}
                />
              )
            }
            return (
              <field.PasswordField
                label={spec.label}
                help={help}
                placeholder={secretPlaceholder(spec)}
                autoComplete="new-password"
                allowPasswordToggle
                passwordToggleLabel={spec.label}
              />
            )
        }
      }}
    </form.AppField>
  )
  if (!spec.problems || spec.kind === 'code') return control
  return (
    <>
      {control}
      <FieldProblems form={form} name={scope.field(spec.name)} problems={spec.problems} />
    </>
  )
}

function sameValues(a: FormValues, b: FormValues): boolean {
  const names = Object.keys(a)
  return (
    names.length === Object.keys(b).length &&
    names.every((name) => Object.hasOwn(b, name) && Object.is(a[name], b[name]))
  )
}

interface PinnedDefaults {
  seen: FormValues
  defaults: FormValues
}

function usePinnedDefaults(section: FormSection, scope: SectionScope): RefObject<PinnedDefaults> {
  const incoming = scope.scoped(initialValues(section))
  const pin = useRef({ seen: incoming, defaults: incoming })
  if (!sameValues(pin.current.seen, incoming)) pin.current = { seen: incoming, defaults: incoming }
  return pin
}

function useSectionForm(section: FormSection, scope: SectionScope, pin: RefObject<PinnedDefaults>) {
  return useAppForm({
    defaultValues: pin.current.defaults,
    canSubmitWhenInvalid: true,
    listeners: {
      onChange: ({ formApi }) => section.onValuesChange?.(scope.plain(formApi.state.values)),
    },
    onSubmit: async ({ value: scopedValue, formApi }) => {
      const value = scope.plain(scopedValue)
      const before = pin.current.seen
      try {
        const sent = submittedValues(section.fields, value)
        await section.onSubmit(sent)
        const specs = new Map(section.fields.map((spec) => [spec.name, spec]))
        const current = scope.plain(formApi.state.values)
        const previous = scope.plain(pin.current.defaults)
        const baseline = Object.fromEntries(
          Object.entries(value).map(([name, v]) => [
            name,
            Object.hasOwn(sent, name) ? clearedValue(specs.get(name), v) : (previous[name] ?? null),
          ]),
        )
        const arrived = pin.current.seen !== before
        pin.current = {
          seen: pin.current.seen,
          defaults: arrived ? pin.current.seen : scope.scoped(baseline),
        }
        formApi.reset(pin.current.defaults)
        for (const [name, newer] of Object.entries(current)) {
          if (newer !== value[name]) formApi.setFieldValue(scope.field(name), newer)
        }
      } catch (error) {
        const names = editableNames(section.fields)
        const mapped =
          error instanceof ApiError
            ? error.fieldErrors
                .filter((e) => names.has(e.field))
                .map((e) => ({ ...e, field: scope.field(e.field) }))
            : []
        const reported = error instanceof ApiError ? error.fieldErrors.length : 0
        if (mapped.length > 0) setServerFieldErrors(formApi, mapped)
        if (mapped.length === 0 || mapped.length < reported) setSubmitError(formApi, message(error))
      }
    },
  })
}

type SectionForm = ReturnType<typeof useSectionForm>

function RevisionSync({
  form,
  section,
  scope,
  pin,
  dirty,
}: {
  form: SectionForm
  section: FormSection
  scope: SectionScope
  pin: RefObject<PinnedDefaults>
  dirty: boolean
}) {
  const synced = useRef(section.revision)
  useEffect(() => {
    if (dirty || synced.current === section.revision) return
    synced.current = section.revision
    const incoming = scope.scoped(initialValues(section))
    pin.current = { seen: incoming, defaults: incoming }
    form.reset(incoming)
  }, [form, section, scope, pin, dirty])
  return null
}

function DirtyReporter({
  id,
  dirty,
  onDirtyChange,
}: {
  id: string
  dirty: boolean
  onDirtyChange: (id: string, dirty: boolean) => void
}) {
  useEffect(() => {
    onDirtyChange(id, dirty)
  }, [id, dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange(id, false), [id, onDirtyChange])
  return null
}

function testedState(state: SectionForm['state']): string {
  return JSON.stringify([state.values, state.submissionAttempts], (_key, value: unknown) =>
    value instanceof File
      ? { name: value.name, size: value.size, type: value.type, lastModified: value.lastModified }
      : value,
  )
}

function TestAction({
  test,
  form,
  scope,
}: {
  test: SectionTest
  form: SectionForm
  scope: SectionScope
}) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<{ tested: string; outcome: TestResult } | null>(null)
  const run = async () => {
    const tested = testedState(form.state)
    setBusy(true)
    setResult(null)
    try {
      setResult({ tested, outcome: await test.run(scope.plain(form.state.values)) })
    } catch (error) {
      setResult({ tested, outcome: { ok: false, message: message(error) } })
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <form.Subscribe selector={testedState}>
        {(current) =>
          result?.tested === current && (
            <span
              role="status"
              className={`form-page__test-result form-page__test-result--${result.outcome.ok ? 'ok' : 'fail'}`}
            >
              {result.outcome.message}
            </span>
          )
        }
      </form.Subscribe>
      <Button type="button" variant="secondary" disabled={busy} onClick={() => void run()}>
        {test.label}
      </Button>
    </>
  )
}

function ConfirmedSubmit({
  confirm,
  label,
  open,
  setOpen,
  submit,
}: {
  confirm: SubmitConfirm
  label: string
  open: boolean
  setOpen: (open: boolean) => void
  submit: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      await submit()
    } finally {
      setBusy(false)
      setOpen(false)
    }
  }
  return (
    <>
      <Button type="button" disabled={busy} onClick={() => setOpen(true)}>
        {label}
      </Button>
      <ConfirmAction
        open={open}
        title={confirm.title}
        body={confirm.body}
        confirmLabel={confirm.label}
        busy={busy}
        tone={confirm.tone ?? 'primary'}
        onCancel={() => setOpen(false)}
        onConfirm={() => void run()}
      />
    </>
  )
}

function SectionForm({
  section,
  onDirtyChange,
}: {
  section: FormSection
  onDirtyChange: (id: string, dirty: boolean) => void
}) {
  const scope = useMemo(() => sectionScope(section.id), [section.id])
  const pin = usePinnedDefaults(section, scope)
  const form = useSectionForm(section, scope, pin)
  const formId = `${section.id}-form`
  const greyUntilDirty =
    section.disableSubmitUntilDirty === true &&
    section.fields.some((field) => field.kind !== 'readonly')
  const [confirming, setConfirming] = useState(false)
  const confirm = section.submitConfirm
  const confirmFor = (values: FormValues) =>
    typeof confirm === 'function' ? confirm(values) : (confirm ?? null)
  const askFirst = (event: FormEvent) => {
    if (section.hideSubmit) {
      event.preventDefault()
      event.stopPropagation()
      return
    }
    if (section.submitDisabled || !confirmFor(scope.plain(form.state.values))) return
    event.preventDefault()
    event.stopPropagation()
    setConfirming(true)
  }
  return (
    <>
      {section.intro && <div className="form-page__intro">{section.intro}</div>}
      <form.Subscribe selector={(state) => !state.isDefaultValue}>
        {(dirty) => (
          <>
            <DirtyReporter id={section.id} dirty={dirty} onDirtyChange={onDirtyChange} />
            <RevisionSync form={form} section={section} scope={scope} pin={pin} dirty={dirty} />
          </>
        )}
      </form.Subscribe>
      <form.AppForm>
        <form.FormBody
          id={formId}
          aria-label={section.title}
          className={section.inlineSubmit ? 'form-page__body--inline-submit' : undefined}
          onSubmitCapture={askFirst}
        >
          {section.fields.map((spec) =>
            isComputed(spec) ? (
              <form.Subscribe key={spec.name} selector={(state) => scope.plain(state.values)}>
                {(values) =>
                  isVisible(spec, values) && (
                    <FieldControl spec={spec} form={form} scope={scope} values={values} />
                  )
                }
              </form.Subscribe>
            ) : (
              <FieldControl
                key={spec.name}
                spec={spec}
                form={form}
                scope={scope}
                values={section.values}
              />
            ),
          )}
          <form.SubmitErrorAlert />
          {!section.hideSubmit && (
            <div className="form-page__actions">
              {section.test && <TestAction test={section.test} form={form} scope={scope} />}
              {section.submitDisabled ? (
                <Button type="button" disabled>
                  {section.submitLabel ?? 'Save'}
                </Button>
              ) : confirm ? (
                <form.Subscribe selector={(state) => scope.plain(state.values)}>
                  {(values) => {
                    const resolved = confirmFor(values)
                    return resolved ? (
                      <ConfirmedSubmit
                        confirm={resolved}
                        label={section.submitLabel ?? 'Save'}
                        open={confirming}
                        setOpen={setConfirming}
                        submit={() => form.handleSubmit()}
                      />
                    ) : (
                      <form.Subscribe
                        selector={(state) => ({
                          pristine: state.isDefaultValue,
                          submitting: state.isSubmitting,
                        })}
                      >
                        {({ pristine, submitting }) => (
                          <Button
                            type="submit"
                            form={formId}
                            variant={greyUntilDirty && pristine ? 'secondary' : 'primary'}
                            disabled={(greyUntilDirty && pristine) || submitting}
                          >
                            {section.submitLabel ?? 'Save'}
                          </Button>
                        )}
                      </form.Subscribe>
                    )
                  }}
                </form.Subscribe>
              ) : (
                <form.Subscribe
                  selector={(state) => ({
                    pristine: state.isDefaultValue,
                    submitting: state.isSubmitting,
                  })}
                >
                  {({ pristine, submitting }) => (
                    <Button
                      type="submit"
                      form={formId}
                      variant={greyUntilDirty && pristine ? 'secondary' : 'primary'}
                      disabled={(greyUntilDirty && pristine) || submitting}
                    >
                      {section.submitLabel ?? 'Save'}
                    </Button>
                  )}
                </form.Subscribe>
              )}
            </div>
          )}
        </form.FormBody>
      </form.AppForm>
    </>
  )
}

function SectionBody({
  section,
  onDirtyChange,
}: {
  section: FormBodySection
  onDirtyChange: (id: string, dirty: boolean) => void
}) {
  const { id } = section
  const report = useCallback((dirty: boolean) => onDirtyChange(id, dirty), [id, onDirtyChange])
  useEffect(() => () => onDirtyChange(id, false), [id, onDirtyChange])
  return (
    <>
      {section.intro && <div className="form-page__intro">{section.intro}</div>}
      {section.body(report)}
    </>
  )
}

function SectionContent({
  section,
  onDirtyChange,
}: {
  section: FormPageSection
  onDirtyChange: (id: string, dirty: boolean) => void
}) {
  return 'body' in section ? (
    <SectionBody section={section} onDirtyChange={onDirtyChange} />
  ) : (
    <SectionForm section={section} onDirtyChange={onDirtyChange} />
  )
}

function Section({
  section,
  onDirtyChange,
}: {
  section: FormPageSection
  onDirtyChange: (id: string, dirty: boolean) => void
}) {
  return (
    <SectionCard
      id={section.id}
      title={section.title}
      badges={section.badges}
      meta={section.description}
      collapsible={section.collapsible}
    >
      <SectionContent section={section} onDirtyChange={onDirtyChange} />
    </SectionCard>
  )
}

function DangerZone({
  actions,
  onDone,
}: {
  actions: DangerAction[]
  onDone: (action: DangerAction) => void
}) {
  const [pending, setPending] = useState<DangerAction | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const cancel = useCallback(() => {
    if (busy) return
    setPending(null)
    setError(null)
  }, [busy])
  const confirm = async () => {
    if (!pending) return
    setBusy(true)
    setError(null)
    try {
      await pending.onConfirm()
      onDone(pending)
      setPending(null)
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <SectionCard id="danger-zone" title="Danger zone" tone="danger">
        {actions.map((action) => (
          <div className="form-page__danger-row" key={action.id}>
            <div className="form-page__danger-text">
              <strong>{action.title}</strong>
              <p>{action.description}</p>
            </div>
            <Button type="button" variant="danger" onClick={() => setPending(action)}>
              {action.actionLabel}
            </Button>
          </div>
        ))}
      </SectionCard>
      <ConfirmAction
        open={pending !== null}
        title={pending?.confirmTitle ?? ''}
        body={error ? <span role="alert">{error}</span> : pending?.confirmBody}
        confirmLabel={pending?.confirmLabel ?? ''}
        busyLabel={pending?.busyLabel}
        busy={busy}
        onCancel={cancel}
        onConfirm={() => void confirm()}
      />
    </>
  )
}

function useDirtySections() {
  const [dirtySections, setDirtySections] = useState<ReadonlySet<string>>(() => new Set())
  const onDirtyChange = useCallback((id: string, dirty: boolean) => {
    setDirtySections((prev) => {
      if (prev.has(id) === dirty) return prev
      const next = new Set(prev)
      if (dirty) next.add(id)
      else next.delete(id)
      return next
    })
  }, [])
  return { dirty: dirtySections.size > 0, onDirtyChange }
}

export interface FormSections {
  body: (section: FormPageSection, recordKey: string) => ReactNode
  guard: ReactNode
  dirty: boolean
  onDirtyChange: (id: string, dirty: boolean) => void
}

export function useFormSections(): FormSections {
  const { dirty, onDirtyChange } = useDirtySections()
  return {
    body: (section, recordKey) => (
      <SectionContent
        key={`${recordKey}:${section.id}`}
        section={section}
        onDirtyChange={onDirtyChange}
      />
    ),
    guard: <LeaveGuard dirty={dirty} />,
    dirty,
    onDirtyChange,
  }
}

export function FormPage<T>({
  query,
  header,
  notes,
  sections,
  danger,
  tabs,
  loading,
  failed,
  width,
  viewParams,
  children,
}: FormPageProps<T>) {
  const { dirty, onDirtyChange } = useDirtySections()
  const [generations, setGenerations] = useState<Readonly<Record<string, number>>>({})
  const resetSections = useCallback((action: DangerAction) => {
    const ids = action.resetSections ?? []
    if (ids.length === 0) return
    setGenerations((prev) => {
      const next = { ...prev }
      for (const id of ids) next[id] = (next[id] ?? 0) + 1
      return next
    })
  }, [])
  if (query.isPending) return <PageSkeleton kind="form" label={loading} />
  if (query.isError) return failed !== undefined ? <>{failed}</> : pageLoadFailed(query)
  const data = query.data as T
  const dangerActions = danger?.(data) ?? []
  const form = (
    <>
      {sections(data).map((section) => (
        <Section
          key={`${section.id}:${generations[section.id] ?? 0}`}
          section={section}
          onDirtyChange={onDirtyChange}
        />
      ))}
      {dangerActions.length > 0 && <DangerZone actions={dangerActions} onDone={resetSections} />}
    </>
  )
  return (
    <>
      <div className={width ? `form-page form-page--${width}` : 'form-page'}>
        <PageHeader {...header(data)} />
        {notes?.(data)}
        {tabs ? (
          <UrlTabs
            label={tabs.label}
            source={{ param: 'tab' }}
            keepMounted
            tabs={[{ ...tabs.form, content: form }, ...tabs.others(data)]}
          />
        ) : (
          form
        )}
      </div>
      <LeaveGuard
        dirty={dirty}
        tabParam={tabs ? 'tab' : undefined}
        allows={
          viewParams ? (current, next) => onlyParamsChanged(current, next, viewParams) : undefined
        }
      />
      {children}
    </>
  )
}
