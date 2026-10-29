import { Badge, Button, FormGroup, Label, TextInput } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useId, useRef, type ReactNode } from 'react'
import { addChips } from './autonomyModel'

export interface ChipFieldProps {
  label: ReactNode
  values: readonly string[]
  draft: string
  placeholder: string
  disabled?: boolean
  help?: ReactNode
  onChange: (values: string[], draft: string) => void
}

export function ChipField({
  label,
  values,
  draft,
  placeholder,
  disabled = false,
  help,
  onChange,
}: ChipFieldProps) {
  const id = useId()
  const input = useRef<HTMLInputElement | null>(null)
  const add = () => {
    onChange(addChips(values, draft), '')
    input.current?.focus()
  }
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-1.5">
        {values.map((value, index) => (
          <Badge
            key={value}
            variant="pill"
            color="gray-inverse"
            suffixVariant="inline"
            suffix={
              <Badge.Button
                aria-label={`Remove ${value}`}
                disabled={disabled}
                onClick={() =>
                  onChange(
                    values.filter((_, at) => at !== index),
                    draft,
                  )
                }
              >
                <X aria-hidden size={12} />
              </Badge.Button>
            }
          >
            {value}
          </Badge>
        ))}
      </div>
      <div className="tw:flex tw:items-center tw:gap-2">
        <TextInput
          id={id}
          ref={input}
          value={draft}
          placeholder={placeholder}
          autoComplete="off"
          disabled={disabled}
          onValueChange={(next) => onChange([...values], next)}
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return
            event.preventDefault()
            add()
          }}
        />
        <Button variant="secondary" size="small" disabled={disabled} onClick={add}>
          Add
        </Button>
      </div>
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
    </FormGroup>
  )
}
