import { FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useId } from 'react'
import type { StudioFieldSpec } from './model'

const NONE = '__none__'

export interface DraftFieldProps {
  spec: StudioFieldSpec
  value: string
  onChange: (value: string) => void
}

export function DraftField({ spec, value, onChange }: DraftFieldProps) {
  const id = useId()
  const label = spec.required ? `${spec.label} *` : spec.label
  if (spec.type === 'select')
    return (
      <FormGroup>
        <Label id={id}>{label}</Label>
        <Select
          aria-labelledby={id}
          items={spec.options.map((option) => ({
            value: option || NONE,
            label: option || 'None',
          }))}
          value={value || (spec.options.includes('') ? NONE : '')}
          placeholder="Choose…"
          onValueChange={(next) => onChange(!next || next === NONE ? '' : next)}
        />
      </FormGroup>
    )
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      {spec.type === 'textarea' ? (
        <Textarea
          id={id}
          value={value}
          minRows={3}
          maxRows={16}
          placeholder={spec.placeholder}
          onValueChange={onChange}
        />
      ) : (
        <TextInput id={id} value={value} placeholder={spec.placeholder} onValueChange={onChange} />
      )}
    </FormGroup>
  )
}
