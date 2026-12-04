import { ButtonInline, FieldItem, FormGroup, TextInput } from '@keboola/design'
import { useMemo, useState } from 'react'
import {
  ListRow,
  OverflowMenu,
  ResourcePicker,
  StateView,
  type PickerItem,
  type PickerKind,
} from '../../../patterns'
import type { ComputedNode, CustomFieldProps, FormField } from '../../../patterns/FormPage'
import { formatNumber } from '../../../patterns/numberFormat'
import type { Definition } from '../types'
import type { BindingTools } from './BindingsSection'
import {
  MAX_COLLECTIONS,
  MAX_TABLES,
  boundCollection,
  collectionReferences,
  countInput,
  dataRows,
  decodeData,
  encodeData,
  withCollections,
  withoutCollection,
  withoutTable,
  withTables,
  type AgentData,
  type DataRow,
  type DataSourceChoices,
  type NewBinding,
} from './agentData'
import { useBrand } from '../../../brand'

const ALREADY = 'This step already reads it.'
const NEEDS_BINDING = 'Add a collection binding for it in Workflow settings first.'

export function pickedData(
  data: AgentData,
  chosen: readonly PickerItem[],
  definition: Definition | null | undefined,
): { data: AgentData; created: NewBinding[] } {
  const tables = chosen.filter((item) => item.kind === 'table').map((item) => item.id)
  const picks = chosen
    .filter((item) => item.kind === 'collection')
    .map((item) => ({ id: item.id, name: item.name }))
  const { references, created } = collectionReferences(definition, picks)
  return { data: withCollections(withTables(data, tables), references), created }
}

export function withoutRow(data: AgentData, row: Pick<DataRow, 'kind' | 'value'>): AgentData {
  return row.kind === 'table' ? withoutTable(data, row.value) : withoutCollection(data, row.value)
}

function unavailableFor(
  data: AgentData,
  definition: Definition | null | undefined,
  canBind: boolean,
): (item: PickerItem) => string | null {
  const chosenCollections = new Set(
    data.collections.flatMap((reference) => {
      const bound = boundCollection(definition, reference)
      return bound ? [bound.id] : []
    }),
  )
  return (item) => {
    if (item.kind === 'table') {
      if (data.tables.includes(item.id)) return ALREADY
      if (data.tables.length >= MAX_TABLES)
        return `A step reads at most ${formatNumber(MAX_TABLES)} tables.`
      return null
    }
    if (chosenCollections.has(item.id)) return ALREADY
    if (data.collections.length >= MAX_COLLECTIONS)
      return `A step reads at most ${formatNumber(MAX_COLLECTIONS)} collections.`
    if (canBind) return null
    const { created } = collectionReferences(definition, [{ id: item.id, name: item.name }])
    return created.length > 0 ? NEEDS_BINDING : null
  }
}

function emptyText(choices: DataSourceChoices | undefined): string {
  if (!choices) return 'There is no table or collection you can read yet.'
  if (choices.tables.state === 'failed' && choices.collections.state === 'failed')
    return 'The tables and collections you can read could not be loaded. Close this and use Try again.'
  if (choices.tables.state === 'loading' || choices.collections.state === 'loading')
    return 'The tables and collections you can read are still on their way. Try again in a moment.'
  return 'There is no table or collection you can read yet.'
}

function DataRows({
  rows,
  label,
  onRemove,
}: {
  rows: readonly DataRow[]
  label: string
  onRemove?: (row: DataRow) => void
}) {
  return (
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:p-0">
      {rows.map((row) => (
        <li key={`${row.kind}:${row.value}`}>
          <ListRow
            interactive={false}
            title={row.title}
            sub={row.sub}
            tooltip={row.title}
            trailing={
              onRemove ? (
                <OverflowMenu
                  label={`More for ${row.title} in ${label}`}
                  variant="invisible"
                  items={[{ label: `Remove from ${label}`, onSelect: () => onRemove(row) }]}
                />
              ) : undefined
            }
          />
        </li>
      ))}
    </ul>
  )
}

function DataSourcesEditor({
  label,
  help,
  value,
  onChange,
  definition,
  choices,
  tools,
}: CustomFieldProps & {
  definition: Definition
  choices: DataSourceChoices | undefined
  tools: BindingTools | undefined
}) {
  const brand = useBrand()
  const [picking, setPicking] = useState(false)
  const data = decodeData(value)
  const rows = dataRows(data, definition, choices)
  const failed = choices?.tables.state === 'failed' && choices.collections.state === 'failed'
  const kinds: PickerKind[] = [
    { key: 'table', label: 'Tables', glyph: 'table', items: choices?.tables.items ?? [] },
    {
      key: 'collection',
      label: 'Collections',
      glyph: 'collection',
      items: choices?.collections.items ?? [],
    },
  ]
  const unavailable = useMemo(
    () => unavailableFor(decodeData(value), definition, tools !== undefined),
    [value, definition, tools],
  )
  return (
    <>
      <FieldItem
        label={label}
        help={help}
        labelling="aria-labelledby"
        action={
          <ButtonInline type="button" onClick={() => setPicking(true)}>
            Add data…
          </ButtonInline>
        }
      >
        {(control) => (
          <div
            role="group"
            id={control.id}
            aria-labelledby={control['aria-labelledby']}
            aria-describedby={control['aria-describedby']}
            className="tw:flex tw:flex-col tw:gap-2"
          >
            {rows.length > 0 ? (
              <DataRows
                rows={rows}
                label={label}
                onRemove={(row) => onChange(encodeData(withoutRow(data, row)))}
              />
            ) : (
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                None yet, so the agent reads no {brand.full} data.
              </p>
            )}
            {failed && choices ? (
              <StateView
                state="failed"
                size="inline"
                message="The tables and collections you can read could not be loaded."
                action={
                  <ButtonInline type="button" onClick={choices.retry}>
                    Try again
                  </ButtonInline>
                }
              />
            ) : null}
          </div>
        )}
      </FieldItem>
      <ResourcePicker
        open={picking}
        title={`Add ${brand.full} data`}
        kinds={kinds}
        noun={{ one: 'table or collection', other: 'tables and collections' }}
        unavailable={unavailable}
        held={(item) => unavailable(item) === ALREADY}
        empty={emptyText(choices)}
        source="workflow-agent-data"
        submitLabel={(count) => (count > 1 ? `Add all ${formatNumber(count)}` : 'Add it')}
        onSubmit={(chosen) => {
          const next = pickedData(data, chosen, definition)
          const write = () => onChange(encodeData(next.data))
          if (next.created.length > 0 && tools) tools.put(next.created, write)
          else write()
        }}
        onDismiss={() => setPicking(false)}
      />
    </>
  )
}

function DataSourcesView({
  label,
  data,
  definition,
  choices,
}: {
  label: string
  data: AgentData
  definition: Definition
  choices: DataSourceChoices | undefined
}) {
  const rows = dataRows(data, definition, choices)
  return (
    <FieldItem label={label} labelling="aria-labelledby">
      {(control) => (
        <div role="group" id={control.id} aria-labelledby={control['aria-labelledby']}>
          {rows.length > 0 ? (
            <DataRows rows={rows} label={label} />
          ) : (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">None</p>
          )}
        </div>
      )}
    </FieldItem>
  )
}

export function agentDataField(spec: {
  name: string
  label: string
  help?: ComputedNode
  problems?: readonly string[]
  definition: Definition
  choices: DataSourceChoices | undefined
  tools?: BindingTools
  fixed?: AgentData
}): FormField {
  const { fixed } = spec
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    help: fixed ? undefined : spec.help,
    problems: spec.problems,
    render: (field) =>
      fixed ? (
        <DataSourcesView
          label={field.label}
          data={fixed}
          definition={spec.definition}
          choices={spec.choices}
        />
      ) : (
        <DataSourcesEditor
          {...field}
          definition={spec.definition}
          choices={spec.choices}
          tools={spec.tools}
        />
      ),
  }
}

export function limitWords(fallback: number | null): string | null {
  return fallback === null ? null : `Not set, so ${formatNumber(fallback)} applies`
}

export function limitProblem(text: string, max: number | null): string | null {
  const count = countInput(text)
  if (count === null) return null
  if (count === 'invalid' || (max !== null && count > max))
    return max === null
      ? 'Type a whole number of at least 1. Nothing changes until you do.'
      : `Type a whole number from 1 to ${formatNumber(max)}. Nothing changes until you do.`
  return null
}

function DataLimitEditor({
  label,
  help,
  value,
  onChange,
  fallback,
  max,
}: CustomFieldProps & { fallback: number | null; max: number | null }) {
  const problem = limitProblem(value, max)
  const words = countInput(value) === null ? limitWords(fallback) : null
  return (
    <FieldItem label={label} help={help}>
      {(control) => (
        <span className="tw:flex tw:flex-col tw:gap-1">
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1">
            <TextInput
              {...control}
              className="tw:w-32"
              inputMode="numeric"
              autoComplete="off"
              value={value}
              placeholder={fallback !== null ? formatNumber(fallback) : undefined}
              onValueChange={(next: string) => onChange(next)}
            />
            {words ? <span className="tw:text-sm tw:text-muted-foreground">{words}</span> : null}
          </span>
          {problem ? <FormGroup.Error>{problem}</FormGroup.Error> : null}
        </span>
      )}
    </FieldItem>
  )
}

export function dataLimitField(spec: {
  name: string
  label: string
  help?: ComputedNode
  problems?: readonly string[]
  fallback: number | null
  max: number | null
  visibleWhen?: FormField['visibleWhen']
}): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    help: spec.help,
    problems: spec.problems,
    visibleWhen: spec.visibleWhen,
    render: (field) => <DataLimitEditor {...field} fallback={spec.fallback} max={spec.max} />,
  }
}
