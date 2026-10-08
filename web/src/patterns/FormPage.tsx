import {
  Button,
  ButtonInline,
  setServerFieldErrors,
  setSubmitError,
  useAppForm,
} from '@keboola/design'
import { useBlocker } from '@tanstack/react-router'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { ApiError } from '../api/errors'
import { ConfirmAction } from './ConfirmAction'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { SectionCard } from './SectionCard'
import './patterns.css'

interface FieldBase {
  name: string
  label: string
  help?: ReactNode
}

export type FormField =
  | (FieldBase & { kind: 'text'; required?: boolean; placeholder?: string })
  | (FieldBase & { kind: 'number'; required?: boolean; min?: number; max?: number })
  | (FieldBase & {
      kind: 'multiline'
      required?: boolean
      placeholder?: string
      minRows?: number
      action?: FieldAction
    })
  | (FieldBase & { kind: 'toggle' })
  | (FieldBase & { kind: 'select'; required?: boolean; options: SelectOption[] })
  | (FieldBase & {
      kind: 'secret'
      state: SecretState
      input?: 'password' | 'text' | 'multiline'
      placeholder?: string
      pinned?: ReactNode
    })
  | (FieldBase & { kind: 'readonly'; value: ReactNode })

export interface FieldAction {
  label: string
  run: () => Promise<string | null>
}

export interface SelectOption {
  value: string
  label: string
}

export type SecretState = 'set' | 'unset' | 'pinned'

export type FormValue = string | number | boolean | null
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
  intro?: ReactNode
  fields: FormField[]
  values: FormValues
  submitLabel?: string
  submitDisabled?: boolean
  test?: SectionTest
  onSubmit: (values: FormValues) => Promise<unknown>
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

export interface FormPageProps<T> {
  query: QueryLike<T>
  header: (data: T) => PageHeaderProps
  notes?: (data: T) => ReactNode
  sections: (data: T) => FormSection[]
  danger?: (data: T) => DangerAction[]
  loading: ReactNode
  failed?: ReactNode
  children?: ReactNode
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function ReadonlyRow({
  label,
  value,
  help,
}: {
  label: string
  value: ReactNode
  help?: ReactNode
}) {
  return (
    <div className="form-page__readonly" role="group" aria-label={label}>
      <span className="form-page__readonly-label">{label}</span>
      <div className="form-page__readonly-value">{value}</div>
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

function secretNames(fields: FormField[]): Set<string> {
  return new Set(fields.filter((f) => f.kind === 'secret').map((f) => f.name))
}

function initialValues(section: FormSection): FormValues {
  const secrets = secretNames(section.fields)
  const values: FormValues = {}
  for (const name of editableNames(section.fields)) {
    values[name] = secrets.has(name) ? '' : (section.values[name] ?? null)
  }
  return values
}

function submittedValues(fields: FormField[], value: FormValues): FormValues {
  const secrets = secretNames(fields)
  return Object.fromEntries(
    Object.entries(value).filter(
      ([name, v]) => !secrets.has(name) || (typeof v === 'string' && v.trim() !== ''),
    ),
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

function FieldControl({ spec, form }: { spec: FormField; form: SectionForm }) {
  if (spec.kind === 'readonly') {
    return <ReadonlyRow label={spec.label} value={spec.value} help={spec.help} />
  }
  if (spec.kind === 'secret' && spec.state === 'pinned') {
    return (
      <ReadonlyRow label={spec.label} value={spec.pinned ?? 'Set on the server'} help={spec.help} />
    )
  }
  return (
    <form.AppField name={spec.name}>
      {(field) => {
        switch (spec.kind) {
          case 'text':
            return (
              <field.TextField
                label={spec.label}
                help={spec.help}
                required={spec.required}
                placeholder={spec.placeholder}
              />
            )
          case 'number':
            return (
              <field.NumberField
                label={spec.label}
                help={spec.help}
                required={spec.required}
                min={spec.min}
                max={spec.max}
              />
            )
          case 'multiline':
            return (
              <field.TextareaField
                label={spec.label}
                help={spec.help}
                required={spec.required}
                placeholder={spec.placeholder}
                minRows={spec.minRows}
                maxRows={spec.minRows}
                action={
                  spec.action && (
                    <FieldActionButton
                      action={spec.action}
                      onValue={(value) => field.handleChange(value)}
                    />
                  )
                }
              />
            )
          case 'toggle':
            return <field.SwitchField description={spec.help}>{spec.label}</field.SwitchField>
          case 'select':
            return (
              <field.SelectField
                label={spec.label}
                help={spec.help}
                required={spec.required}
                items={spec.options}
              />
            )
          case 'secret':
            if (spec.input === 'multiline') {
              return (
                <field.TextareaField
                  label={spec.label}
                  help={spec.help}
                  placeholder={secretPlaceholder(spec)}
                  spellCheck={false}
                />
              )
            }
            if (spec.input === 'text') {
              return (
                <field.TextField
                  label={spec.label}
                  help={spec.help}
                  placeholder={secretPlaceholder(spec)}
                  autoComplete="off"
                  spellCheck={false}
                />
              )
            }
            return (
              <field.PasswordField
                label={spec.label}
                help={spec.help}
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
}

function useSectionForm(section: FormSection) {
  return useAppForm({
    defaultValues: initialValues(section),
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        await section.onSubmit(submittedValues(section.fields, value))
        const secrets = secretNames(section.fields)
        const current = formApi.state.values
        const baseline = Object.fromEntries(
          Object.entries(value).map(([name, v]) => [name, secrets.has(name) ? '' : v]),
        )
        formApi.reset(baseline)
        for (const [name, newer] of Object.entries(current)) {
          if (newer !== value[name]) formApi.setFieldValue(name, newer)
        }
      } catch (error) {
        const names = editableNames(section.fields)
        const mapped =
          error instanceof ApiError ? error.fieldErrors.filter((e) => names.has(e.field)) : []
        const reported = error instanceof ApiError ? error.fieldErrors.length : 0
        if (mapped.length > 0) setServerFieldErrors(formApi, mapped)
        if (mapped.length === 0 || mapped.length < reported) setSubmitError(formApi, message(error))
      }
    },
  })
}

type SectionForm = ReturnType<typeof useSectionForm>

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
  return JSON.stringify([state.values, state.submissionAttempts])
}

function TestAction({ test, form }: { test: SectionTest; form: SectionForm }) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<{ tested: string; outcome: TestResult } | null>(null)
  const run = async () => {
    const tested = testedState(form.state)
    setBusy(true)
    setResult(null)
    try {
      setResult({ tested, outcome: await test.run(form.state.values) })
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
      <Button type="button" variant="outline" disabled={busy} onClick={() => void run()}>
        {test.label}
      </Button>
    </>
  )
}

function Section({
  section,
  onDirtyChange,
}: {
  section: FormSection
  onDirtyChange: (id: string, dirty: boolean) => void
}) {
  const form = useSectionForm(section)
  const formId = `${section.id}-form`
  return (
    <SectionCard
      id={section.id}
      title={section.title}
      badges={section.badges}
      meta={section.description}
    >
      {section.intro}
      <form.Subscribe selector={(state) => !state.isDefaultValue}>
        {(dirty) => <DirtyReporter id={section.id} dirty={dirty} onDirtyChange={onDirtyChange} />}
      </form.Subscribe>
      <form.AppForm>
        <form.FormBody id={formId} aria-label={section.title}>
          {section.fields.map((spec) => (
            <FieldControl key={spec.name} spec={spec} form={form} />
          ))}
          <form.SubmitErrorAlert />
          <div className="form-page__actions">
            {section.test && <TestAction test={section.test} form={form} />}
            {section.submitDisabled ? (
              <Button type="button" disabled>
                {section.submitLabel ?? 'Save'}
              </Button>
            ) : (
              <form.SubmitButton form={formId}>{section.submitLabel ?? 'Save'}</form.SubmitButton>
            )}
          </div>
        </form.FormBody>
      </form.AppForm>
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

function LeaveGuard({ dirty }: { dirty: boolean }) {
  const blocker = useBlocker({
    shouldBlockFn: () => dirty,
    enableBeforeUnload: () => dirty,
    withResolver: true,
  })
  const blocked = blocker.status === 'blocked'
  return (
    <ConfirmAction
      open={blocked}
      title="Leave with unsaved changes?"
      body="Changes you have not saved will be lost."
      confirmLabel="Leave"
      busy={false}
      onCancel={() => blocked && blocker.reset()}
      onConfirm={() => blocked && blocker.proceed()}
    />
  )
}

export function FormPage<T>({
  query,
  header,
  notes,
  sections,
  danger,
  loading,
  failed,
  children,
}: FormPageProps<T>) {
  const [dirtySections, setDirtySections] = useState<ReadonlySet<string>>(() => new Set())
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
  const onDirtyChange = useCallback((id: string, dirty: boolean) => {
    setDirtySections((prev) => {
      if (prev.has(id) === dirty) return prev
      const next = new Set(prev)
      if (dirty) next.add(id)
      else next.delete(id)
      return next
    })
  }, [])
  if (query.isPending) return <>{loading}</>
  if (query.isError) return failed !== undefined ? <>{failed}</> : null
  const data = query.data as T
  const dangerActions = danger?.(data) ?? []
  return (
    <>
      <div className="form-page">
        <PageHeader {...header(data)} />
        {notes?.(data)}
        {sections(data).map((section) => (
          <Section
            key={`${section.id}:${generations[section.id] ?? 0}`}
            section={section}
            onDirtyChange={onDirtyChange}
          />
        ))}
        {dangerActions.length > 0 && <DangerZone actions={dangerActions} onDone={resetSections} />}
      </div>
      <LeaveGuard dirty={dirtySections.size > 0} />
      {children}
    </>
  )
}
