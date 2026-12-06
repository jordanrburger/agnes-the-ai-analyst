import {
  Button,
  ButtonInline,
  FieldItem,
  HelpBlock,
  Select,
  useFieldContext,
} from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'
import {
  AppLink,
  DialogShell,
  ListRow,
  ListSearch,
  matchesAllTerms,
  OverflowMenu,
  QUICK_FILTER_THRESHOLD,
  ResourcePicker,
  SidePanelSection,
  StateView,
  pluralize,
  pluralWord,
  type OverflowMenuItem,
  type PickerItem,
  type PickerKind,
} from '../../../patterns'
import {
  useFormSections,
  type ComputedNode,
  type CustomFieldProps,
  type FormField,
  type FormValues,
  type SelectOption,
} from '../../../patterns/FormPage'
import type { PickerSearchPage } from '../../../patterns/ResourcePicker'
import { workflowsApi } from '../api'
import { CONNECTIONS_HREF } from './ToolSystemHeader'
import { clip, humanize, isObj, str, type Obj } from '../present'
import type { Definition, EditOp } from '../types'
import { applyWithUndo, namesInUse, type ApplyView } from './structure'
import { stepsOf, stepTitles, titleOf } from './ops'
import type { PlacedIssue } from './problems'
import type { WorkflowEditor } from './useWorkflowEditor'

export interface BindingTools {
  kinds: readonly string[]
  create: (kinds: readonly string[], done: (reference: string) => void, suggested?: string) => void
  put: (entries: readonly { name: string; value: Obj }[], done: () => void) => void
  change: (name: string) => void
  add: () => void
  remove: (name: string) => void
}

export interface BindingEntry {
  name: string
  kind: string
  value: string
  entry: Obj
}

export interface BindingUse {
  steps: string[]
  elsewhere: boolean
}

const NAME_PATTERN = '^[a-z][a-z0-9_]{0,31}$'
const NAME = new RegExp(NAME_PATTERN)
const NAME_MESSAGE =
  'Start with a lower-case letter, then use lower-case letters, digits or _ (at most 32 characters).'
const VALUE_LIMIT = 200
const REFERENCE = /\$bindings\.([A-Za-z0-9_]+)/g
const AGENTS_KEY = ['workflows', 'editor', 'agents'] as const
const CONNECTION_OPTIONS_KEY = ['workflows', 'editor', 'connection-options'] as const
export const COLLECTIONS_KEY = ['workflows', 'editor', 'collections'] as const

const KIND_LABELS: Record<string, string> = {
  agent: 'Agent',
  person: 'Person',
  role: 'Role',
  slack_channel: 'Slack channel',
  linear_project: 'Linear project',
  linear_issue: 'Linear issue',
  jira_project: 'Jira project',
  email: 'Email address',
  phone: 'Phone number',
  artifact: 'Artifact',
  collection: 'Collection',
  connection: 'Connection',
  web_domain: 'Web domain',
}

const TYPED: Record<string, { placeholder?: string; help: string }> = {
  agent: { help: 'The short name (slug) of one of the owner’s agents.' },
  role: {
    placeholder: 'lead:Finance',
    help: 'A role address: lead:<unit>, manager:<email> or responsible:<topic>. It names a person when the step runs.',
  },
  slack_channel: { placeholder: '#support-alerts', help: 'The channel’s name or id.' },
  jira_project: {
    placeholder: 'site-id/KEY/Task',
    help: 'Written as <site id>/<project key>/<issue type name>.',
  },
  email: { placeholder: 'name@example.com', help: 'One email address.' },
  phone: { placeholder: '+420000000000', help: 'A phone number with its country code.' },
  connection: { help: 'The connection’s id or its name.' },
  web_domain: { placeholder: 'example.com', help: 'One host name, without https:// or a path.' },
}

const SWITCHABLE_KINDS: readonly (readonly string[])[] = [['person', 'role']]

export function switchableKinds(kind: string): string[] {
  const group = SWITCHABLE_KINDS.find((kinds) => kinds.includes(kind))
  return group ? [kind, ...group.filter((each) => each !== kind)] : [kind]
}

const TYPED_HELP = 'Typed as text and checked with the rest of the workflow.'

export function bindingKindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? humanize(kind)
}

export function nothingToPick(kinds: readonly string[], creatable: boolean): string {
  const nouns = kinds.map((kind) => bindingKindLabel(kind).toLowerCase())
  const named =
    nouns.length === 0
      ? 'binding this field takes'
      : nouns.length === 1
        ? nouns[0]!
        : `${nouns.slice(0, -1).join(', ')} or ${nouns[nouns.length - 1]}`
  const none = `This workflow has no ${named} yet`
  return creatable ? `${none}. Choose Add a binding… to add one.` : `${none}.`
}

export function bindingKinds(schema: unknown): string[] {
  let node: unknown = schema
  for (const key of ['properties', 'bindings', 'additionalProperties', 'propertyNames', 'enum']) {
    node = isObj(node) ? node[key] : undefined
  }
  return Array.isArray(node)
    ? node.filter((kind): kind is string => typeof kind === 'string' && kind !== 'owner')
    : []
}

export function bindingEntries(definition: Definition | null | undefined): BindingEntry[] {
  const bindings = isObj(definition?.bindings) ? definition.bindings : {}
  return Object.entries(bindings).flatMap(([name, entry]) => {
    if (!isObj(entry)) return []
    const kind = Object.keys(entry).find((key) => key !== 'owner')
    if (!kind) return []
    return [{ name, kind, value: str(entry[kind]), entry }]
  })
}

function referencesIn(value: unknown, out: Set<string>): void {
  if (typeof value === 'string') {
    for (const match of value.matchAll(REFERENCE)) out.add(match[1]!)
  } else if (Array.isArray(value)) {
    for (const item of value) referencesIn(item, out)
  } else if (isObj(value)) {
    for (const item of Object.values(value)) referencesIn(item, out)
  }
}

function without(value: unknown, keys: readonly string[]): unknown {
  if (!isObj(value)) return value
  return Object.fromEntries(Object.entries(value).filter(([key]) => !keys.includes(key)))
}

function ownPart(body: Obj): Obj {
  const out: Obj = {}
  for (const [key, value] of Object.entries(body)) {
    if (key === 'fork' || (key === 'do' && Array.isArray(value))) continue
    if (key === 'switch' && Array.isArray(value))
      out.switch = value.map((entry) => without(entry, ['do', 'default']))
    else if (key === 'for' || key === 'rework') out[key] = without(value, ['do'])
    else out[key] = value
  }
  return out
}

export function bindingUses(definition: Definition | null | undefined): Map<string, BindingUse> {
  const uses = new Map<string, BindingUse>()
  const entryFor = (name: string) => {
    const found = uses.get(name) ?? { steps: [], elsewhere: false }
    uses.set(name, found)
    return found
  }
  for (const [step, body] of stepsOf(definition)) {
    const found = new Set<string>()
    referencesIn(ownPart(body), found)
    for (const name of found) entryFor(name).steps.push(step)
  }
  const other = new Set<string>()
  referencesIn(definition?.trigger, other)
  referencesIn(definition?.consents, other)
  referencesIn(definition?.bindings, other)
  for (const name of other) entryFor(name).elsewhere = true
  return uses
}

function joined(names: readonly string[]): string {
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

export function usedByText(
  name: string,
  uses: ReadonlyMap<string, BindingUse>,
  titles: ReadonlyMap<string, string>,
): string | null {
  const steps = uses.get(name)?.steps ?? []
  if (steps.length === 0) return null
  const shown = steps.map((step) => `“${titleOf(titles, step)}”`)
  return `${humanize(name)} is used by ${pluralize(steps.length, 'step')}: ${joined(shown)}.`
}

export function removeReason(use: BindingUse | undefined): string | undefined {
  if (!use) return undefined
  if (use.steps.length > 0)
    return `${pluralize(use.steps.length, 'step')} ${pluralWord(use.steps.length, 'uses', 'use')} it. Pick another binding there first.`
  if (use.elsewhere)
    return 'The start form, a consent or another binding uses it. Change that in the YAML first.'
  return undefined
}

export function suggestName(kind: string, taken: ReadonlySet<string>): string {
  const base = NAME.test(kind) ? kind : 'binding'
  if (!taken.has(base)) return base
  for (let n = 2; ; n++) {
    const next = `${base.slice(0, 28)}_${n}`
    if (!taken.has(next)) return next
  }
}

function valueName(kind: string): string {
  return `value_${kind.replace(/[^a-z0-9_]/g, '_')}`
}

async function ownAgents(api: ApiClient): Promise<SelectOption[]> {
  const body: unknown = await unwrap(
    api.GET('/api/v1/agents', { params: { query: { runnable: true, view: 'picker' } } }),
  )
  const rows = (isObj(body) && Array.isArray(body.data) ? body.data : []).filter(isObj)
  const agents = rows.filter((row) => str(row.slug) !== '' && row.status !== 'scratch')
  const own = agents.some((row) => row.mine === true)
    ? agents.filter((row) => row.mine === true)
    : agents
  return own.map((row) => ({
    value: str(row.slug),
    label: str(row.name) || str(row.slug),
    hint: str(row.slug),
  }))
}

export async function collectionItems(api: ApiClient): Promise<PickerItem[]> {
  const body: unknown = await unwrap(api.GET('/api/collections'))
  const rows = (isObj(body) && Array.isArray(body.items) ? body.items : []).filter(isObj)
  return rows
    .filter((row) => str(row.id) !== '')
    .map((row) => ({
      id: str(row.id),
      kind: 'collection',
      name: str(row.name) || str(row.slug) || str(row.id),
      meta: str(row.slug) || undefined,
    }))
}

async function searchArtifacts(
  api: ApiClient,
  term: string,
  offset = 0,
): Promise<PickerSearchPage> {
  const page = await unwrap(
    api.GET('/api/artifacts', {
      params: { query: { q: term, view: 'all', include_trashed: false, limit: 25, offset } },
    }),
  )
  const next = offset + page.data.length
  return {
    items: page.data
      .filter((row) => row.status !== 'trashed')
      .map((row) => ({
        id: row.id,
        kind: 'artifact',
        name: row.title || row.id,
        meta: row.owner_name ?? undefined,
      })),
    total: page.total,
    nextOffset: next < page.total ? next : null,
  }
}

function BindingSelect({
  label,
  help,
  value,
  onChange,
  options,
  kinds,
  tools,
  required,
}: CustomFieldProps & {
  options: readonly SelectOption[]
  kinds: readonly string[]
  tools?: BindingTools
  required?: boolean
}) {
  const field = useFieldContext<string>()
  const shown =
    value && !options.some((option) => option.value === value)
      ? [
          ...options,
          {
            value,
            label: value.startsWith('$bindings.') ? humanize(value.slice(10)) : value,
          },
        ]
      : options
  const creatable = tools ? kinds.filter((kind) => tools.kinds.includes(kind)) : []
  return (
    <FieldItem
      label={label}
      help={help}
      required={required}
      action={
        tools && creatable.length > 0 ? (
          <ButtonInline type="button" onClick={() => tools.create(creatable, onChange)}>
            Add a binding…
          </ButtonInline>
        ) : undefined
      }
    >
      {(control) => (
        <span className="tw:flex tw:flex-col tw:gap-1">
          <Select
            {...control}
            className="tw:w-full"
            items={shown.map((option) => ({
              value: option.value,
              label: option.label,
              hint: option.unavailable ?? option.hint,
              disabled: !!option.unavailable,
            }))}
            value={value}
            onValueChange={(next) => {
              if (next !== '') onChange(next)
            }}
            onBlur={field.handleBlur}
          />
          {shown.length === 0 && (
            <HelpBlock>{nothingToPick(kinds, creatable.length > 0)}</HelpBlock>
          )}
        </span>
      )}
    </FieldItem>
  )
}

export function bindingField(spec: {
  name: string
  label: string
  help?: ComputedNode
  required?: boolean
  options: readonly SelectOption[]
  kinds: readonly string[]
  tools?: BindingTools
  problems?: readonly string[]
  visibleWhen?: (values: FormValues) => boolean
}): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    help: spec.help,
    problems: spec.problems,
    visibleWhen: spec.visibleWhen,
    render: (field) => (
      <BindingSelect
        {...field}
        options={spec.options}
        kinds={spec.kinds}
        tools={spec.tools}
        required={spec.required}
      />
    ),
  }
}

export interface BindingChoice {
  reference: string
  name: string
  kind: string
  value: string
}

const ADDRESS_KINDS = new Set(['email', 'phone'])

export function bindingAddLabel(kinds: readonly string[]): string {
  return kinds.length > 0 && kinds.every((kind) => ADDRESS_KINDS.has(kind))
    ? 'Add an address…'
    : 'Add a binding…'
}

export function creatableKinds(kinds: readonly string[], tools?: BindingTools): string[] {
  return tools ? kinds.filter((kind) => tools.kinds.includes(kind)) : []
}

function BindingChecklist({
  label,
  help,
  value,
  onChange,
  choices,
  fixed,
  kinds,
  tools,
}: CustomFieldProps & {
  choices: readonly BindingChoice[]
  fixed: readonly string[]
  kinds: readonly string[]
  tools?: BindingTools
}) {
  const chosen = value.split('\n').filter(Boolean)
  const toggle = (reference: string, on: boolean) => {
    const rest = chosen.filter((each) => each !== reference)
    onChange((on ? [...rest, reference] : rest).join('\n'))
  }
  const [term, setTerm] = useState('')
  const creatable = creatableKinds(kinds, tools)
  const addresses = kinds.length > 0 && kinds.every((kind) => ADDRESS_KINDS.has(kind))
  const included = chosen.flatMap((reference) => {
    const found = choices.find((choice) => choice.reference === reference)
    return found ? [found] : []
  })
  const unused = choices.filter((choice) => !chosen.includes(choice.reference))
  const searchable = included.length > QUICK_FILTER_THRESHOLD || term !== ''
  const shownChoices = included.filter((choice) =>
    matchesAllTerms([humanize(choice.name), choice.value], term),
  )
  const addMenu: OverflowMenuItem[] = [
    ...unused.map((choice) => ({
      label: humanize(choice.name),
      description: `${bindingKindLabel(choice.kind)}: ${clip(choice.value, 60) || 'not set'}`,
      onSelect: () => toggle(choice.reference, true),
    })),
    ...(tools && creatable.length > 0
      ? [
          {
            label: addresses ? 'New address…' : 'New binding…',
            separator: unused.length > 0,
            onSelect: () => tools.create(creatable, (reference) => toggle(reference, true)),
          },
        ]
      : []),
  ]
  const addTrigger = <ButtonInline type="button">{bindingAddLabel(kinds)}</ButtonInline>
  let action: ReactNode = undefined
  if (unused.length > 0 && addMenu.length > 0)
    action = <OverflowMenu label={bindingAddLabel(kinds)} trigger={addTrigger} items={addMenu} />
  else if (tools && creatable.length > 0)
    action = (
      <ButtonInline
        type="button"
        onClick={() => tools.create(creatable, (reference) => toggle(reference, true))}
      >
        {bindingAddLabel(kinds)}
      </ButtonInline>
    )
  return (
    <FieldItem label={label} help={help} labelling="aria-labelledby" action={action}>
      {(control) => (
        <>
          {searchable ? (
            <ListSearch
              count={included.length}
              noun={
                addresses
                  ? { one: 'address', other: 'addresses' }
                  : { one: 'binding', other: 'bindings' }
              }
              value={term}
              onChange={setTerm}
            />
          ) : null}
          {searchable && shownChoices.length === 0 ? (
            <StateView state="nothing_found" size="inline" message="Nothing matches your search." />
          ) : null}
          <ul
            id={control.id}
            aria-labelledby={control['aria-labelledby']}
            aria-describedby={control['aria-describedby']}
            className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:p-0"
          >
            {fixed.map((text) => {
              const shown = clip(text, 60)
              const binding = text.startsWith('$bindings.') ? text.slice('$bindings.'.length) : null
              const fromData = binding === null && text.startsWith('$')
              return (
                <li key={`fixed-${text}`}>
                  <ListRow
                    interactive={false}
                    title={
                      binding !== null
                        ? `Binding ${humanize(binding)}`
                        : fromData
                          ? `From ${shown}`
                          : `Fixed value: ${shown}`
                    }
                    sub={
                      binding !== null
                        ? 'Not one of the bindings this field takes; change it with Edit as YAML.'
                        : fromData
                          ? 'Filled in from the run when it sends; change it with Edit as YAML.'
                          : 'Written in the definition; change it with Edit as YAML.'
                    }
                    tooltip={text}
                  />
                </li>
              )
            })}
            {shownChoices.map((choice) => {
              const name = humanize(choice.name)
              const shown = clip(choice.value, 60)
              const change = addresses ? 'Change address' : 'Change'
              return (
                <li key={choice.reference}>
                  <ListRow
                    interactive={false}
                    title={name}
                    sub={`${bindingKindLabel(choice.kind)}: ${shown || 'not set'}`}
                    tooltip={choice.value || undefined}
                    trailing={
                      <span className="tw:flex tw:items-center tw:gap-3">
                        {tools ? (
                          <ButtonInline
                            type="button"
                            aria-label={`${change} of the binding ${name}`}
                            onClick={() => tools.change(choice.name)}
                          >
                            {change}
                          </ButtonInline>
                        ) : null}
                        <OverflowMenu
                          label={`More for ${name} in ${label}`}
                          variant="invisible"
                          items={[
                            {
                              label: `Remove from ${label}`,
                              onSelect: () => toggle(choice.reference, false),
                            },
                          ]}
                        />
                      </span>
                    }
                  />
                </li>
              )
            })}
          </ul>
          {included.length === 0 && fixed.length === 0 ? (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">None chosen yet.</p>
          ) : null}
        </>
      )}
    </FieldItem>
  )
}

export function bindingChecklistField(spec: {
  name: string
  label: string
  help?: ComputedNode
  choices: readonly BindingChoice[]
  fixed: readonly string[]
  kinds: readonly string[]
  tools?: BindingTools
  problems?: readonly string[]
}): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    help: spec.help,
    problems: spec.problems,
    render: (field) => (
      <BindingChecklist
        {...field}
        choices={spec.choices}
        fixed={spec.fixed}
        kinds={spec.kinds}
        tools={spec.tools}
      />
    ),
  }
}

function ResourceValue({
  api,
  kind,
  label,
  help,
  value,
  onChange,
}: CustomFieldProps & { api: ApiClient; kind: 'artifact' | 'collection' }) {
  const field = useFieldContext<string>()
  const [picking, setPicking] = useState(false)
  const [names, setNames] = useState<Readonly<Record<string, string>>>({})
  const collections = useQuery({
    queryKey: COLLECTIONS_KEY,
    queryFn: () => collectionItems(api),
    enabled: kind === 'collection',
    staleTime: 60_000,
    retry: false,
  })
  const noun = kind === 'artifact' ? 'an artifact' : 'a collection'
  const kinds: PickerKind[] =
    kind === 'artifact'
      ? [
          {
            key: 'artifact',
            label: 'Artifacts',
            glyph: 'doc',
            search: (term, offset) => searchArtifacts(api, term, offset),
          },
        ]
      : [
          {
            key: 'collection',
            label: 'Collections',
            glyph: 'collection',
            items: collections.data ?? [],
          },
        ]
  const shown = value
    ? (names[value] ?? collections.data?.find((item) => item.id === value)?.name ?? value)
    : 'Nothing chosen yet'
  return (
    <>
      <FieldItem label={label} help={help} required labelling="aria-labelledby">
        {(control) => (
          <div
            role="group"
            id={control.id}
            aria-labelledby={control['aria-labelledby']}
            aria-describedby={control['aria-describedby']}
            className="tw:flex tw:flex-wrap tw:items-center tw:gap-2"
          >
            <span>{shown}</span>
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => setPicking(true)}
              onBlur={field.handleBlur}
            >
              {value ? 'Choose another…' : `Choose ${noun}…`}
            </Button>
          </div>
        )}
      </FieldItem>
      <ResourcePicker
        open={picking}
        single
        title={`Choose ${noun}`}
        kinds={kinds}
        noun={
          kind === 'artifact'
            ? { one: 'artifact', other: 'artifacts' }
            : { one: 'collection', other: 'collections' }
        }
        empty={
          kind === 'artifact'
            ? 'Type at least two letters of its title.'
            : collections.isPending
              ? 'Loading the collections…'
              : 'There is no collection you can read yet.'
        }
        source={`workflow-binding-${kind}`}
        submitLabel={() => 'Use it'}
        onSubmit={(chosen) => {
          const item = chosen[0]
          if (!item) return
          setNames((now) => ({ ...now, [item.id]: item.name }))
          onChange(item.id)
        }}
        onDismiss={() => setPicking(false)}
      />
    </>
  )
}

interface BindingRequest {
  id: number
  name?: string
  kinds: readonly string[]
  suggested?: string
  done?: (reference: string) => void
}

function valueField(
  kind: string,
  {
    api,
    current,
    agents,
    connections,
    visibleWhen,
  }: {
    api: ApiClient
    current: BindingEntry | undefined
    agents: { options: readonly SelectOption[] | undefined; pending: boolean } | null
    connections: ConnectionOptions | null
    visibleWhen?: (values: FormValues) => boolean
  },
): FormField {
  const name = valueName(kind)
  const label = bindingKindLabel(kind)
  const now = current?.kind === kind ? current.value : ''
  if (kind === 'person') {
    const client = workflowsApi(api)
    return {
      kind: 'person',
      name,
      label,
      help: 'The person’s email address is kept in the workflow.',
      placeholder: 'Find a person by name or email',
      source: 'workflow-binding-people',
      search: async (term) =>
        (await client.people(term)).map((person) => ({
          id: person.email,
          email: person.email,
          name: person.name,
        })),
      initial: now ? { id: now, email: now } : null,
      visibleWhen,
    }
  }
  if (kind === 'artifact' || kind === 'collection')
    return {
      kind: 'custom',
      name,
      label,
      help:
        kind === 'artifact'
          ? 'The owner needs to be able to change it.'
          : 'The owner needs to be able to read it.',
      visibleWhen,
      render: (field) => <ResourceValue {...field} api={api} kind={kind} />,
    }
  if (kind === 'agent' && agents?.options && agents.options.length > 0) {
    const options =
      now && !agents.options.some((option) => option.value === now)
        ? [...agents.options, { value: now, label: now }]
        : [...agents.options]
    return {
      kind: 'select',
      name,
      label,
      help: 'One of your agents.',
      required: true,
      options,
      visibleWhen,
    }
  }
  if (kind === 'connection' && connections && connections.options.length === 0)
    return {
      kind: 'custom',
      name,
      label,
      visibleWhen,
      render: (field) => (
        <FieldItem label={field.label} labelling="aria-labelledby">
          {(control) => (
            <p
              id={control.id}
              aria-labelledby={control['aria-labelledby']}
              className="tw:m-0 tw:text-sm tw:text-muted-foreground"
            >
              You have no connection you can use yet.{' '}
              <AppLink href={CONNECTIONS_HREF} external>
                Open Connections
              </AppLink>
            </p>
          )}
        </FieldItem>
      ),
    }
  if (kind === 'connection' && connections && connections.options.length > 0) {
    const options =
      now && !connections.options.some((option) => option.value === now)
        ? [...connections.options, { value: now, label: now }]
        : [...connections.options]
    return {
      kind: 'select',
      name,
      label,
      help: 'One of the connections you can use.',
      required: true,
      options,
      visibleWhen,
    }
  }
  const typed = TYPED[kind]
  return {
    kind: 'text',
    name,
    label,
    help:
      kind === 'agent' && agents?.pending ? 'Loading your agents…' : (typed?.help ?? TYPED_HELP),
    placeholder: typed?.placeholder,
    required: true,
    maxLength: VALUE_LIMIT,
    visibleWhen,
  }
}

function sameValues(a: FormValues, b: FormValues): boolean {
  const names = new Set([...Object.keys(a), ...Object.keys(b)])
  for (const name of names) if ((a[name] ?? '') !== (b[name] ?? '')) return false
  return true
}

export interface ConnectionOptions {
  options: readonly SelectOption[]
  suggested: string
}

export function connectionOptions(
  sources: readonly { name: string; display_name: string; attention?: string | null }[],
  suggested: string | undefined,
): ConnectionOptions {
  const options = sources
    .filter((source) => source.attention !== 'no_longer_available')
    .map((source) => ({ value: source.name, label: source.display_name || source.name }))
  const wanted = (suggested ?? '').toLowerCase()
  const match = wanted ? options.find((option) => option.value.toLowerCase() === wanted) : undefined
  return { options, suggested: match?.value ?? '' }
}

function BindingDialog(props: {
  api: ApiClient
  definition: Definition
  isOwner: boolean
  request: BindingRequest
  apply: (op: EditOp) => void
  together: (run: () => void) => void
  onClose: () => void
}) {
  const { api, definition, request, onClose } = props
  const current =
    request.name !== undefined
      ? bindingEntries(definition).find((entry) => entry.name === request.name)
      : undefined
  const kinds = current ? switchableKinds(current.kind) : request.kinds
  const wantsConnections = kinds.includes('connection')
  const sources = useQuery({
    queryKey: CONNECTION_OPTIONS_KEY,
    queryFn: async () =>
      (await unwrap(api.GET('/api/me/connections', { params: { query: {} } }))).sources,
    enabled: wantsConnections,
    staleTime: 60_000,
    retry: false,
  })
  if (wantsConnections && sources.isPending)
    return (
      <DialogShell open title="Add a binding" onDismiss={onClose} actions={null}>
        <StateView state="loading" message="Loading your connections…" />
      </DialogShell>
    )
  return (
    <BindingDialogBody
      {...props}
      connections={
        wantsConnections && sources.data ? connectionOptions(sources.data, request.suggested) : null
      }
    />
  )
}

function BindingDialogBody({
  api,
  definition,
  isOwner,
  request,
  apply,
  together,
  onClose,
  connections,
}: {
  api: ApiClient
  definition: Definition
  isOwner: boolean
  request: BindingRequest
  apply: (op: EditOp) => void
  together: (run: () => void) => void
  onClose: () => void
  connections: ConnectionOptions | null
}) {
  const forms = useFormSections()
  const entries = useMemo(() => bindingEntries(definition), [definition])
  const current =
    request.name !== undefined ? entries.find((entry) => entry.name === request.name) : undefined
  const kinds = current ? switchableKinds(current.kind) : request.kinds
  const first = kinds[0] ?? ''
  const taken = new Set(entries.map((entry) => entry.name))
  const used = namesInUse(definition)
  const [start] = useState<FormValues>(() => ({
    name: current?.name ?? suggestName(request.suggested ?? first, used),
    kind: first,
    ...(current ? { [valueName(current.kind)]: current.value } : {}),
    ...(!current && connections?.suggested
      ? { [valueName('connection')]: connections.suggested }
      : {}),
  }))
  const [values, setValues] = useState<FormValues>(start)
  const wantsAgents = isOwner && kinds.includes('agent')
  const agents = useQuery({
    queryKey: AGENTS_KEY,
    queryFn: () => ownAgents(api),
    enabled: wantsAgents,
    staleTime: 60_000,
    retry: false,
  })
  const kind = str(values.kind) || first
  const name = (current?.name ?? str(values.name)).trim()
  const value = str(values[valueName(kind)]).trim()
  const uses = current
    ? usedByText(current.name, bindingUses(definition), stepTitles(definition))
    : null
  const clash =
    current || !NAME.test(name)
      ? null
      : taken.has(name)
        ? `Another binding is already named ${name}.`
        : stepsOf(definition).has(name)
          ? `A step is already named ${name}.`
          : used.has(name)
            ? `${name} already means something else in this workflow.`
            : null
  const blocked = !NAME.test(name)
    ? NAME_MESSAGE
    : (clash ??
      (value === ''
        ? `Choose the ${bindingKindLabel(kind).toLowerCase()} first.`
        : current && kind === current.kind && value === current.value
          ? 'Choose a different value first.'
          : null))
  const visibleFor = (each: string) =>
    kinds.length > 1 ? (shown: FormValues) => (str(shown.kind) || first) === each : undefined
  const fields: FormField[] = []
  if (!current)
    fields.push({
      kind: 'text',
      name: 'name',
      label: 'Name',
      required: true,
      maxLength: 32,
      pattern: { regex: NAME_PATTERN, message: NAME_MESSAGE },
      problems: clash ? [clash] : undefined,
      help: (shown) => `Steps refer to it as $bindings.${str(shown.name).trim() || 'name'}.`,
    })
  fields.push(
    kinds.length > 1
      ? {
          kind: 'select',
          name: 'kind',
          label: 'Kind',
          required: true,
          options: kinds.map((each) => ({ value: each, label: bindingKindLabel(each) })),
        }
      : { kind: 'readonly', name: 'kind-shown', label: 'Kind', value: bindingKindLabel(kind) },
  )
  for (const each of kinds)
    fields.push(
      valueField(each, {
        api,
        current,
        agents: wantsAgents ? { options: agents.data, pending: agents.isPending } : null,
        connections,
        visibleWhen: visibleFor(each),
      }),
    )
  const save = () => {
    if (blocked) return
    const owner = current && 'owner' in current.entry ? { owner: current.entry.owner } : {}
    together(() => {
      apply({ op: 'set_binding', name, value: { [kind]: value, ...owner } })
      request.done?.(`$bindings.${name}`)
    })
    onClose()
  }
  return (
    <DialogShell
      open
      title={current ? `Change the binding ${humanize(current.name)}` : 'Add a binding'}
      onDismiss={onClose}
      dirty={!sameValues(values, start)}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" disabledReason={blocked ?? undefined} onClick={save}>
            {current ? 'Change it' : 'Add it'}
          </Button>
        </>
      }
    >
      {uses ? <p>{`${uses} Changing the value changes it for all of them.`}</p> : null}
      {forms.body(
        {
          id: 'workflow-binding',
          title: 'Binding',
          fields,
          values: start,
          hideSubmit: true,
          onValuesChange: setValues,
          onSubmit: async () => {},
        },
        `workflow-binding-${request.id}`,
      )}
    </DialogShell>
  )
}

export function useBindingEditor({
  api,
  definition,
  editor,
  isOwner,
  schema,
}: {
  api: ApiClient
  definition: Definition | undefined
  editor: ApplyView & Pick<WorkflowEditor, 'applyTogether'>
  isOwner: boolean
  schema: unknown
}): { tools: BindingTools; dialog: ReactNode } {
  const latest = useRef(editor)
  latest.current = editor
  const current = useCallback(() => latest.current, [])
  const { apply, applyTogether } = editor
  const [request, setRequest] = useState<BindingRequest | null>(null)
  const kinds = useMemo(() => bindingKinds(schema), [schema])
  const open = useCallback(
    (next: Omit<BindingRequest, 'id'>) =>
      setRequest((now) => ({ ...next, id: (now?.id ?? 0) + 1 })),
    [],
  )
  const tools = useMemo<BindingTools>(
    () => ({
      kinds,
      create: (allowed, done, suggested) => open({ kinds: allowed, done, suggested }),
      put: (entries, done) =>
        applyTogether(() => {
          for (const entry of entries)
            apply({ op: 'set_binding', name: entry.name, value: entry.value })
          done()
        }),
      change: (name) => open({ name, kinds: [] }),
      add: () => open({ kinds }),
      remove: (name) =>
        applyWithUndo(
          current,
          [{ op: 'remove_binding', name }],
          `Removed the binding “${humanize(name)}”`,
        ),
    }),
    [kinds, open, current, apply, applyTogether],
  )
  const dialog =
    request && definition ? (
      <BindingDialog
        key={request.id}
        api={api}
        definition={definition}
        isOwner={isOwner}
        request={request}
        apply={apply}
        together={applyTogether}
        onClose={() => setRequest(null)}
      />
    ) : null
  return { tools, dialog }
}

function problemsOf(placed: readonly PlacedIssue[], name: string): string[] {
  const key = `bindings.${name}`
  return placed
    .filter(
      (entry) => entry.step === null && (entry.key === key || entry.key.startsWith(`${key}.`)),
    )
    .map((entry) => entry.text)
}

export function BindingsSection({
  definition,
  tools,
  placed,
  names,
}: {
  definition: Definition
  tools?: BindingTools
  placed: readonly PlacedIssue[]
  names?: ReadonlyMap<string, string>
}) {
  const entries = bindingEntries(definition)
  const uses = bindingUses(definition)
  return (
    <SidePanelSection
      title="Used values"
      description="Bindings: the people, agents and places the steps use by name."
      end={
        tools ? (
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabledReason={
              tools.kinds.length === 0 ? 'The kinds of binding could not be loaded.' : undefined
            }
            onClick={tools.add}
          >
            Add a binding
          </Button>
        ) : undefined
      }
    >
      {entries.length === 0 ? (
        <StateView
          state="empty"
          size="inline"
          message={
            tools
              ? 'No bindings yet. Add one for a person, an agent or a place the steps use.'
              : 'No bindings: the steps name everything they use themselves.'
          }
        />
      ) : (
        entries.map((entry) => {
          const use = uses.get(entry.name)
          const count = use?.steps.length ?? 0
          const reason = removeReason(use)
          const problems = problemsOf(placed, entry.name)
          const named = names?.get(`${entry.kind}:${entry.value}`)
          const shown = clip(named ?? entry.value, 60)
          const label = humanize(entry.name)
          return (
            <ListRow
              key={entry.name}
              title={label}
              sub={`${bindingKindLabel(entry.kind)}: ${shown || 'not set'}`}
              aria-label={
                tools
                  ? `${label}, ${bindingKindLabel(entry.kind)}: ${shown || 'not set'}`
                  : undefined
              }
              tooltip={
                named
                  ? shown !== named
                    ? `${named} (${entry.value})`
                    : entry.value
                  : shown !== entry.value
                    ? entry.value
                    : undefined
              }
              meta={
                count > 0
                  ? `Used by ${pluralize(count, 'step')}`
                  : use?.elsewhere
                    ? 'Used outside the steps'
                    : 'Not used yet'
              }
              note={problems[0]}
              noteTone="danger"
              interactive={tools !== undefined}
              onClick={tools ? () => tools.change(entry.name) : undefined}
              actionReveal="hover"
              action={
                tools ? (
                  <OverflowMenu
                    label={`More for the binding ${label}`}
                    items={[
                      { label: 'Change…', onSelect: () => tools.change(entry.name) },
                      {
                        label: 'Remove',
                        danger: true,
                        disabled: reason !== undefined,
                        disabledReason: reason,
                        onSelect: () => tools.remove(entry.name),
                      },
                    ]}
                  />
                ) : undefined
              }
            />
          )
        })
      )}
    </SidePanelSection>
  )
}
