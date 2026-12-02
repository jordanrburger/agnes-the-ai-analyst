import { Button, Checkbox } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure } from './api'
import { holdEmpty, type HeldField } from './reviewApi'

const FIELDS: { value: HeldField; label: string }[] = [
  { value: 'unit', label: 'Unit' },
  { value: 'manager_email', label: 'Manager' },
  { value: 'title', label: 'Title' },
  { value: 'name', label: 'Name' },
]

export interface HeldEmptyDialogProps {
  source: string
  label?: string
  held: readonly string[]
  onClose: () => void
}

function listed(words: string[]): string {
  if (words.length < 2) return words.join('')
  return `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`
}

export function HeldEmptyDialog({ source, label = source, held, onClose }: HeldEmptyDialogProps) {
  const queryClient = useQueryClient()
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set(held))
  const [error, setError] = useState<string | undefined>()
  const save = useMutation({
    mutationFn: () =>
      holdEmpty(
        source,
        FIELDS.filter((field) => chosen.has(field.value)).map((field) => field.value),
      ),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      const words = FIELDS.filter((field) => chosen.has(field.value)).map((field) =>
        field.label.toLowerCase(),
      )
      toast.success(
        words.length > 0
          ? `${label} now holds ${listed(words)} even when empty.`
          : `${label} no longer holds a field when it is empty.`,
      )
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      onClose()
    },
    onError: (failure) => setError(directoryFailure(failure)),
  })
  return (
    <DialogShell
      open
      title="Fields held even when empty"
      body={`When ${label} sends one of these empty, the person's value stays empty instead of being filled in by a source further down.`}
      error={error}
      onDismiss={() => {
        if (!save.isPending) onClose()
      }}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={save.isPending} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            isLoading={save.isPending}
            onClick={() => {
              setError(undefined)
              save.mutate()
            }}
          >
            Save
          </Button>
        </>
      }
    >
      {FIELDS.map((field) => (
        <Checkbox
          key={field.value}
          id={`held-empty-${field.value}`}
          checked={chosen.has(field.value)}
          disabled={save.isPending}
          onCheckedChange={(checked) =>
            setChosen((current) => {
              const next = new Set(current)
              if (checked === true) next.add(field.value)
              else next.delete(field.value)
              return next
            })
          }
        >
          {field.label}
        </Checkbox>
      ))}
    </DialogShell>
  )
}
