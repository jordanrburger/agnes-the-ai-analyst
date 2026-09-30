import { Button, setServerFieldErrors, setSubmitError, useAppForm } from '@keboola/design'
import { useBlocker } from '@tanstack/react-router'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { ApiError } from '../api/errors'
import { ConfirmAction } from './ConfirmAction'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import './patterns.css'

interface FieldBase {
  name: string
  label: string
  help?: ReactNode
}

export type FormField =
  | (FieldBase & { kind: 'text'; required?: boolean; placeholder?: string })
  | (FieldBase & { kind: 'number'; required?: boolean; min?: number; max?: number })
  | (FieldBase & { kind: 'multiline'; required?: boolean; placeholder?: string })
  | (FieldBase & { kind: 'toggle' })

export type FormValue = string | number | boolean | null
export type FormValues = Record<string, FormValue>

export interface FormSection {
  id: string
  title: string
  description?: ReactNode
  fields: FormField[]
  values: FormValues
  submitLabel?: string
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

function FieldControl({ spec, form }: { spec: FormField; form: SectionForm }) {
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
              />
            )
          case 'toggle':
            return <field.SwitchField description={spec.help}>{spec.label}</field.SwitchField>
        }
      }}
    </form.AppField>
  )
}

function useSectionForm(section: FormSection) {
  return useAppForm({
    defaultValues: section.values,
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        await section.onSubmit(value)
        const current = formApi.state.values
        formApi.reset(value)
        for (const [name, newer] of Object.entries(current)) {
          if (newer !== value[name]) formApi.setFieldValue(name, newer)
        }
      } catch (error) {
        const names = new Set(section.fields.map((f) => f.name))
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
    <div className="dsec" id={section.id}>
      <div className="dsec-head">
        <div className="dsec-grow">
          <h3>{section.title}</h3>
          {section.description && <div className="dsec-sub">{section.description}</div>}
        </div>
      </div>
      <div className="dsec-body">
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
              <form.SubmitButton form={formId}>{section.submitLabel ?? 'Save'}</form.SubmitButton>
            </div>
          </form.FormBody>
        </form.AppForm>
      </div>
    </div>
  )
}

function DangerZone({ actions }: { actions: DangerAction[] }) {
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
      setPending(null)
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="dsec form-page__danger" id="danger-zone">
      <div className="dsec-head">
        <div className="dsec-grow">
          <h3>Danger zone</h3>
        </div>
      </div>
      <div className="dsec-body">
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
      </div>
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
    </div>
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
          <Section key={section.id} section={section} onDirtyChange={onDirtyChange} />
        ))}
        {dangerActions.length > 0 && <DangerZone actions={dangerActions} />}
      </div>
      <LeaveGuard dirty={dirtySections.size > 0} />
      {children}
    </>
  )
}
