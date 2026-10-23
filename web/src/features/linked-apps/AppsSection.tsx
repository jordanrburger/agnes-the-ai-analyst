import { Button, Checkbox, Combobox, FormGroup, Label, Select } from '@keboola/design'
import { useState } from 'react'
import { ListSearch, Note, StateView, matchesAllTerms } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import type { Server } from './lister'
import {
  MAP_FIELDS,
  emptied,
  fullySkipped,
  plural,
  type FetchState,
  type ReadResult,
} from './model'

const NOUN = { one: 'app', other: 'apps' }
const AUTO = '__auto__'

interface Option {
  value: string
  label: string
}

function Picker({
  id,
  label,
  items,
  value,
  disabled,
  onPick,
}: {
  id: string
  label?: string
  items: Option[]
  value: string | undefined
  disabled: boolean
  onPick: (value: string) => void
}) {
  if (items.length <= 6)
    return (
      <Select
        id={id}
        aria-label={label}
        sizing="medium"
        items={items}
        value={value}
        disabled={disabled}
        onValueChange={(next) => next && onPick(next)}
      />
    )
  return (
    <Combobox<Option>
      id={id}
      aria-label={label}
      sizing="medium"
      items={items}
      value={items.find((item) => item.value === value) ?? null}
      allowClear={false}
      disabled={disabled}
      filter={(item, query) => matchesAllTerms(item.label, query)}
      itemToStringLabel={(item) => item.label}
      isItemEqualToValue={(a, b) => a.value === b.value}
      onValueChange={(next) => next && onPick(next.value)}
    />
  )
}

export interface AppsSectionProps {
  server: Server | undefined
  fetch: FetchState
  draining: boolean
  toolId: string | null
  stalePick: boolean
  onToolPick: (id: string) => void
  onRead: () => void
  chosen: Set<string>
  onChosen: (chosen: Set<string>) => void
  mapDraft: Record<string, string>
  onMapDraft: (map: Record<string, string>) => void
  mapSaving: boolean
  mapError: string | null
  onSaveMap: () => void
  disabled: boolean
  appsPage: boolean
}

function summaryText(server: Server | undefined, fetch: FetchState, chosen: Set<string>) {
  if (!server || fetch.kind !== 'read') return 'not read yet'
  const result = fetch.result
  if (fullySkipped(result)) return `${result.skipped} listed, none readable`
  if (emptied(result)) return `none listed, ${result.apps.length} kept`
  if (result.apps.length === 0) return 'none listed'
  return `${chosen.size} of ${result.apps.length}`
}

function fetchLabel(fetch: FetchState, draining: boolean) {
  if (draining) return 'Finishing the previous request…'
  if (fetch.kind === 'fetching') return 'Reading…'
  if (fetch.kind === 'read') return 'Read again'
  return '+ Read the app list'
}

function Lister({
  server,
  toolId,
  stalePick,
  disabled,
  onToolPick,
}: Pick<AppsSectionProps, 'toolId' | 'stalePick' | 'disabled' | 'onToolPick'> & {
  server: Server
}) {
  const candidates = server.listerCandidates
  const [only] = candidates
  if (candidates.length === 1 && only)
    return <p className="tw:m-0 tw:text-sm">Reading with {only.name}.</p>
  return (
    <>
      <FormGroup>
        <Label htmlFor="linked-apps-lister">
          Tool that reads the list — Agnes picked the one most likely to list apps
        </Label>
        <Picker
          id="linked-apps-lister"
          label="Tool that reads the app list"
          items={candidates.map((tool) => ({ value: tool.id, label: tool.name }))}
          value={toolId ?? undefined}
          disabled={disabled}
          onPick={onToolPick}
        />
      </FormGroup>
      {stalePick && (
        <Note tone="warn">
          The chosen tool is no longer offered by this server. Pick another before reading.
        </Note>
      )}
    </>
  )
}

function ReadNotes({ result }: { result: ReadResult }) {
  const kept = result.apps.length > 0
  if (fullySkipped(result))
    return (
      <Note
        tone="warn"
        heading={`The server listed ${plural(result.skipped, 'app', 'apps')}, but none could be read.`}
      >
        {plural(result.skipped, 'row', 'rows')} could not be read — the columns did not match what
        Agnes expects of an app (an id and a URL).
        {result.columns.length > 0 && ` Columns offered: ${result.columns.join(', ')}.`}
        {kept && ' What is listed below was cataloged by an earlier read and left as it was.'}
      </Note>
    )
  if (emptied(result))
    return (
      <Note tone="neutral" heading="The server listed no apps.">
        It answered, and the list was empty. What is listed below was cataloged by an earlier read
        and left as it was.
      </Note>
    )
  if (result.apps.length === 0)
    return (
      <Note tone="neutral" heading="The server listed no apps.">
        It answered, and the list was empty.
      </Note>
    )
  if (result.skipped > 0)
    return (
      <Note tone="warn">
        {plural(result.skipped, 'row', 'rows')} could not be read — the columns did not match what
        Agnes expects of an app.
      </Note>
    )
  return null
}

function MappingPanel({
  result,
  mapDraft,
  onMapDraft,
  mapSaving,
  mapError,
  onSaveMap,
  disabled,
}: Pick<
  AppsSectionProps,
  'mapDraft' | 'onMapDraft' | 'mapSaving' | 'mapError' | 'onSaveMap' | 'disabled'
> & { result: ReadResult }) {
  const set = (key: string, value: string) => {
    const next = { ...mapDraft }
    if (value === AUTO) delete next[key]
    else next[key] = value
    onMapDraft(next)
  }
  return (
    <Note tone="neutral" heading="Which columns carry what">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0">
          Agnes guesses which of the columns this tool emits hold an app's id, URL and name. Name
          them here when the guess is wrong; the list above is read again with your choice.
        </p>
        {MAP_FIELDS.map((field) => {
          const current = mapDraft[field.key]
          const stale = current && !result.columns.includes(current)
          const items = [
            { value: AUTO, label: 'auto — let Agnes guess' },
            ...(stale ? [{ value: current, label: `${current} — not emitted by this tool` }] : []),
            ...result.columns.map((column) => ({ value: column, label: column })),
          ]
          return (
            <FormGroup key={field.key}>
              <Label htmlFor={`linked-apps-map-${field.key}`}>{field.label}</Label>
              <Picker
                id={`linked-apps-map-${field.key}`}
                items={items}
                value={current || AUTO}
                disabled={disabled || mapSaving}
                onPick={(value) => set(field.key, value)}
              />
            </FormGroup>
          )
        })}
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Moving the app id to another column re-keys the apps. So does choosing auto, when Agnes
          would guess a different column than the one stored: the rows already cataloged are hidden
          together with their grants, and the new ones need granting again.
        </p>
        {mapError && <Note tone="warn">Could not save the column mapping: {mapError}</Note>}
        <div>
          <Button variant="secondary" disabled={disabled || mapSaving} onClick={onSaveMap}>
            {mapSaving ? 'Saving…' : 'Save the mapping and read again'}
          </Button>
        </div>
      </div>
    </Note>
  )
}

function AppList({
  result,
  chosen,
  onChosen,
  disabled,
}: {
  result: ReadResult
  chosen: Set<string>
  onChosen: (chosen: Set<string>) => void
  disabled: boolean
}) {
  const [term, setTerm] = useState('')
  const apps = result.apps
  const visible = term.trim()
    ? apps.filter((app) =>
        matchesAllTerms(`${app.name} ${app.description} ${app.url}`, term.trim()),
      )
    : apps
  const toggle = (slug: string, on: boolean) => {
    const next = new Set(chosen)
    if (on) next.add(slug)
    else next.delete(slug)
    onChosen(next)
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {apps.length > 6 && (
        <ListSearch count={apps.length} noun={NOUN} value={term} onChange={setTerm} />
      )}
      {visible.length === 0 ? (
        <StateView state="nothing_found" message="No app matches your search." />
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
          {visible.map((app) => (
            <li key={app.slug} className="tw:flex tw:items-start tw:gap-2">
              <Checkbox
                id={`app-${app.slug}`}
                checked={chosen.has(app.slug)}
                disabled={disabled}
                onCheckedChange={(checked) => toggle(app.slug, checked === true)}
              />
              <Label htmlFor={`app-${app.slug}`} className="tw:flex tw:flex-col">
                {app.name}
                {app.url && <span className="tw:text-xs tw:text-muted-foreground">{app.url}</span>}
              </Label>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

export function AppsSection(props: AppsSectionProps) {
  const { server, fetch, draining, toolId, stalePick, onRead, chosen, onChosen, disabled } = props
  const busy = draining || fetch.kind === 'fetching' || props.mapSaving
  const body = () => {
    if (!server)
      return (
        <StateView
          state="empty"
          message="Pick a server first. Its apps are read from the server itself, so there is nothing to show until you choose one."
        />
      )
    const result = fetch.kind === 'read' ? fetch.result : null
    const showMapping =
      result !== null &&
      result.columns.length > 0 &&
      (result.skipped > 0 || Object.keys(result.map).length > 0)
    return (
      <>
        <p className="tw:m-0">
          Read from the server itself. Turn off anything that should not appear{' '}
          {props.appsPage ? 'on the Apps page' : 'in the Library'}.
        </p>
        <Lister
          server={server}
          toolId={toolId}
          stalePick={stalePick}
          disabled={disabled || busy}
          onToolPick={props.onToolPick}
        />
        {fetch.kind === 'idle' && (
          <Note tone="neutral" heading="This server lists apps.">
            {props.appsPage
              ? 'Agnes can read the list and catalog it here, so the apps show up on the Apps page for the groups you grant. Reading it writes the catalog; nothing is shared until you grant.'
              : 'Agnes can read the list and catalog it here, so the apps show up in the Library for the groups you grant. Reading it writes the catalog; nothing is shared until you grant.'}
          </Note>
        )}
        {fetch.kind === 'error' && <Note tone="warn">{fetch.message}</Note>}
        {result && <ReadNotes result={result} />}
        {result && showMapping && <MappingPanel {...props} result={result} />}
        {result && result.apps.length > 0 && (
          <AppList result={result} chosen={chosen} onChosen={onChosen} disabled={disabled} />
        )}
        <div className="tw:flex tw:flex-col tw:gap-1">
          <div>
            <Button
              variant="secondary"
              disabled={disabled || busy || !toolId || stalePick}
              onClick={onRead}
            >
              {fetchLabel(fetch, draining)}
            </Button>
          </div>
          {result && (
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
              This is what the server listed when you read it. Read again to pick up anything added
              since.
            </p>
          )}
        </div>
      </>
    )
  }
  return (
    <BuilderSection number={2} title="Apps" summary={summaryText(server, fetch, chosen)}>
      {body()}
    </BuilderSection>
  )
}
