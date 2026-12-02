import { Select, Switch, TextInput, Textarea } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { KEYS as DETAIL_KEYS } from '../../artifact-detail/api'
import { SettingRow } from '../../../patterns/SettingRow'
import { toast } from '../../../patterns/toast'

export function errorText(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string') return d
  if (d && typeof d === 'object' && 'message' in d) {
    const x = d as { message: unknown; hint?: unknown }
    return x.hint ? `${String(x.message)} (${String(x.hint)})` : String(x.message)
  }
  return fallback
}

export function useArtifactSave(api: ApiClient, id: string, savedText: string) {
  const queryClient = useQueryClient()
  return async (body: Record<string, unknown>, onSaved?: () => void) => {
    const { error, response } = await api.PATCH('/api/artifacts/{artifact_id}', {
      params: { path: { artifact_id: id } },
      body,
    } as never)
    if (error || !response.ok) throw new Error(errorText(error, 'The setting couldn’t be saved.'))
    if (onSaved) onSaved()
    else toast.success(savedText)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
      queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(id) }),
    ])
  }
}

export function useField<T>(server: T) {
  const [value, setValue] = useState<T>(server)
  const [error, setError] = useState<ReactNode>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    setValue(server)
  }, [server])
  const commit = async (next: T, save: () => Promise<void>) => {
    setValue(next)
    setError(null)
    setBusy(true)
    try {
      await save()
    } catch (e) {
      setValue(server)
      setError(e instanceof Error ? e.message : 'The setting couldn’t be saved.')
    } finally {
      setBusy(false)
    }
  }
  return { value, setValue, error, setError, busy, commit }
}

interface RowBase {
  label: ReactNode
  description?: ReactNode
  disabled?: boolean
}

export function SwitchRow({
  label,
  description,
  disabled = false,
  checked,
  save,
}: RowBase & { checked: boolean; save: (next: boolean) => Promise<void> }) {
  const field = useField(checked)
  return (
    <SettingRow
      label={label}
      description={description}
      error={field.error}
      disabled={disabled}
      control={({ controlId, descriptionId }) => (
        <Switch
          id={controlId}
          aria-describedby={descriptionId}
          checked={field.value}
          disabled={disabled || field.busy}
          onCheckedChange={(next) => void field.commit(next, () => save(next))}
        />
      )}
    />
  )
}

export function SelectRow({
  label,
  description,
  disabled = false,
  value,
  items,
  placeholder,
  layout = 'inline',
  save,
}: RowBase & {
  value: string
  items: { value: string; label: string }[]
  placeholder?: string
  layout?: 'inline' | 'stacked'
  save: (next: string) => Promise<void>
}) {
  const field = useField(value)
  return (
    <SettingRow
      label={label}
      description={description}
      layout={layout}
      error={field.error}
      disabled={disabled}
      control={({ controlId, descriptionId }) => (
        <Select
          id={controlId}
          aria-describedby={descriptionId}
          items={items}
          value={field.value}
          placeholder={placeholder}
          disabled={disabled || field.busy}
          onValueChange={(next) => void field.commit(next, () => save(next))}
        />
      )}
    />
  )
}

export function TextRow({
  label,
  description,
  disabled = false,
  value,
  placeholder,
  type,
  inputMode,
  multiline = false,
  validate,
  save,
}: RowBase & {
  value: string
  placeholder?: string
  type?: 'date'
  inputMode?: 'numeric'
  multiline?: boolean
  validate?: (next: string) => string | null
  save: (next: string) => Promise<void>
}) {
  const field = useField(value)
  const finish = () => {
    if (field.busy || field.value === value) return
    const problem = validate?.(field.value) ?? null
    if (problem) {
      field.setError(problem)
      return
    }
    void field.commit(field.value, () => save(field.value))
  }
  return (
    <SettingRow
      label={label}
      description={description}
      layout="stacked"
      error={field.error}
      disabled={disabled}
      control={({ controlId, descriptionId }) =>
        multiline ? (
          <Textarea
            id={controlId}
            aria-describedby={descriptionId}
            minRows={4}
            placeholder={placeholder}
            disabled={disabled || field.busy}
            value={field.value}
            onValueChange={(next) => {
              field.setValue(next)
              field.setError(null)
            }}
            onBlur={finish}
          />
        ) : (
          <TextInput
            id={controlId}
            aria-describedby={descriptionId}
            type={type}
            inputMode={inputMode}
            placeholder={placeholder}
            autoComplete="off"
            disabled={disabled || field.busy}
            value={field.value}
            onValueChange={(next) => {
              field.setValue(next)
              field.setError(null)
            }}
            onBlur={finish}
            onKeyDown={(event) => {
              if (event.key === 'Enter') finish()
            }}
          />
        )
      }
    />
  )
}
