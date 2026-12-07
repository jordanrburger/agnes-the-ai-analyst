import { Button, Combobox, FormGroup, Label } from '@keboola/design'
import { useId, useState, type ReactNode } from 'react'
import { StateView } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { matchesAllTerms } from '../../patterns/quickFilter'

export interface PlaceOption {
  value: string
  label: string
}

export const NONE = ''

export interface PlacePickerProps {
  open: boolean
  title: string
  intro: string
  label: string
  placeholder: string
  options: readonly PlaceOption[] | undefined
  loading: string
  failed: boolean
  empty: string
  emptyAction?: ReactNode
  current: string
  saving: boolean
  error: string | undefined
  onRetry: () => void
  onSave: (value: string) => void
  onClose: () => void
}

export function PlacePicker({
  open,
  title,
  intro,
  label,
  placeholder,
  options,
  loading,
  failed,
  empty,
  emptyAction,
  current,
  saving,
  error,
  onRetry,
  onSave,
  onClose,
}: PlacePickerProps) {
  const fieldId = useId()
  const [picked, setPicked] = useState<string | null>(null)
  const chosen = picked ?? current
  const items = options ?? []
  const selected = items.find((option) => option.value === chosen) ?? null
  const close = () => {
    setPicked(null)
    onClose()
  }
  const reason = picked === null || picked === current ? 'Pick a different one first.' : undefined
  let content
  if (failed)
    content = (
      <StateView
        state="failed"
        message="The choices couldn’t be loaded."
        action={
          <Button size="small" variant="secondary" onClick={onRetry}>
            Try again
          </Button>
        }
      />
    )
  else if (!options) content = <StateView state="loading" message={loading} />
  else if (items.length <= 1)
    content = <StateView state="empty" message={empty} action={emptyAction} />
  else
    content = (
      <FormGroup>
        <Label htmlFor={fieldId}>{label}</Label>
        <Combobox<PlaceOption>
          id={fieldId}
          placeholder={placeholder}
          items={items}
          value={selected}
          allowClear={false}
          disabled={saving}
          filter={(option, query) => matchesAllTerms(option.label, query)}
          itemToStringLabel={(option) => option.label}
          isItemEqualToValue={(a, b) => a.value === b.value}
          onValueChange={(next) => {
            if (next) setPicked(next.value)
          }}
        />
      </FormGroup>
    )
  return (
    <DialogShell
      open={open}
      title={title}
      body={intro}
      initialFocusId={fieldId}
      dirty={picked !== null && picked !== current}
      error={error}
      onDismiss={close}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={saving}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={saving || reason !== undefined}
            disabledReason={saving ? undefined : reason}
            onClick={() => picked !== null && onSave(picked)}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      {content}
    </DialogShell>
  )
}
