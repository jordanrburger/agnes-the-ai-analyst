import { Button } from '@keboola/design'
import { DropdownMenu } from './DropdownMenu'
import { ChevronDown } from '@keboola/design/icons'
import type { ReactNode, Ref } from 'react'
import { TagsEditor, type TagCount } from './TagsEditor'

export interface FactMenuOption {
  value: string
  label: string
}

export type FactEdit =
  | {
      kind: 'menu'
      options: FactMenuOption[]
      current: string
      onChange: (value: string) => void
    }
  | {
      kind: 'tags'
      tags: readonly string[]
      tagCounts: readonly TagCount[]
      onChange: (change: { add: string[]; remove: string[] }) => Promise<unknown>
    }

export interface Fact {
  label: string
  value?: ReactNode
  tone?: 'warn' | 'danger'
  id?: string
  key?: string
  edit?: FactEdit
  title?: string
  bare?: boolean
  valueRef?: Ref<HTMLElement>
}

export interface FactListProps {
  facts: Fact[]
  layout?: 'rows' | 'grid' | 'columns' | 'stacked' | 'properties'
  label?: string
  wrapLabels?: boolean
}

function rowKeys(facts: Fact[]): string[] {
  const seen = new Map<string, number>()
  return facts.map((fact) => {
    const base = fact.key ?? fact.label
    const count = seen.get(base) ?? 0
    seen.set(base, count + 1)
    return count === 0 ? base : `${base}#${count}`
  })
}

function FactMenu({ fact, edit }: { fact: Fact; edit: Extract<FactEdit, { kind: 'menu' }> }) {
  const shown = edit.options.find((option) => option.value === edit.current)?.label ?? ''
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`${fact.label}: ${shown}`}
        >
          {fact.value}
          <ChevronDown aria-hidden size={14} style={{ color: 'var(--ds-text-muted)' }} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        <DropdownMenu.RadioGroup value={edit.current} onValueChange={edit.onChange}>
          {edit.options.map((option) => (
            <DropdownMenu.RadioItem
              key={option.value}
              value={option.value}
              indicator="check"
              closeOnSelect
            >
              {option.label}
            </DropdownMenu.RadioItem>
          ))}
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function FactValue({ fact, wrap }: { fact: Fact; wrap: boolean }) {
  const { edit } = fact
  if (edit?.kind === 'menu') return <FactMenu fact={fact} edit={edit} />
  if (edit?.kind === 'tags')
    return <TagsEditor value={edit.tags} tagCounts={edit.tagCounts} onChange={edit.onChange} />
  return wrap || fact.title ? <span title={fact.title}>{fact.value}</span> : fact.value
}

export function FactList({ facts, layout = 'rows', label, wrapLabels = false }: FactListProps) {
  const keys = rowKeys(facts)
  return (
    <dl
      className="pattern-facts"
      data-layout={layout}
      data-labels={wrapLabels ? 'wrap' : undefined}
      aria-label={label}
    >
      {facts.map((fact, index) => (
        <div className="pattern-facts__row" key={keys[index]} data-edit={fact.edit?.kind}>
          <dt className="pattern-facts__label">{fact.label}</dt>
          <dd
            className="pattern-facts__value"
            id={fact.id}
            data-tone={fact.tone}
            data-bare={fact.bare || fact.edit ? '' : undefined}
            ref={fact.valueRef}
          >
            <FactValue fact={fact} wrap={layout === 'properties' && !fact.bare} />
          </dd>
        </div>
      ))}
    </dl>
  )
}
