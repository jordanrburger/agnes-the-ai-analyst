import { ButtonInline, Checkbox, Collapsible, FormGroup, Label, Select } from '@keboola/design'
import {
  formatNumber,
  LongList,
  matchesAllTerms,
  pluralize,
  pluralWord,
  SidePanelSection,
  StateView,
} from '../../patterns'
import {
  excludedOf,
  isModelSelected,
  metricCount,
  removedObjects,
  setModelSelected,
  setObjectExcluded,
  setSyncsNewModels,
  SYNC_INTERVAL_OPTIONS,
  syncsNewModels,
  type Removed,
} from './modelSelection'
import type {
  ModelSettings,
  ObjectKind,
  SemanticPreviewModel,
  SemanticSourcePreview,
} from './types'

export function SyncIntervalField({
  id,
  value,
  onChange,
  disabled,
}: {
  id: string
  value: number
  onChange: (hours: number) => void
  disabled?: boolean
}) {
  return (
    <FormGroup>
      <Label htmlFor={id}>Sync</Label>
      <Select
        id={id}
        items={SYNC_INTERVAL_OPTIONS}
        value={String(value)}
        disabled={disabled}
        onValueChange={(next) => onChange(Number(next))}
      />
      <FormGroup.Help>
        How often the scheduled sync imports this source. Sync now always works.
      </FormGroup.Help>
    </FormGroup>
  )
}

interface ObjectListProps {
  title: string
  noun: { one: string; other: string }
  kind: ObjectKind
  items: { name: string; label?: string; hint?: string }[]
  model: string
  settings: ModelSettings
  removed: Set<string>
  disabled?: boolean
  onChange: (settings: ModelSettings) => void
}

function ObjectList({
  title,
  noun,
  kind,
  items,
  model,
  settings,
  removed,
  disabled,
  onChange,
}: ObjectListProps) {
  if (items.length === 0) return null
  const explicit = new Set(excludedOf(settings, model, kind))
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <strong className="tw:text-sm">
        {title} · {pluralize(items.length - removed.size, noun.one, noun.other)} of{' '}
        {formatNumber(items.length)}
      </strong>
      <LongList
        rows={items}
        noun={noun}
        initialCount={10}
        searchFrom={6}
        matches={(item, term) => matchesAllTerms([item.label ?? item.name, item.hint ?? ''], term)}
      >
        {(visible, state) =>
          state === 'nothing_found' ? (
            <StateView state="nothing_found" message={`No ${noun.one} matches.`} />
          ) : (
            visible.map((item) => {
              const carried = removed.has(item.name) && !explicit.has(item.name)
              return (
                <Checkbox
                  key={item.name}
                  checked={!removed.has(item.name)}
                  disabled={disabled || carried}
                  title={
                    carried ? 'Left out because it uses a left-out table or column.' : undefined
                  }
                  onCheckedChange={(on) =>
                    onChange(setObjectExcluded(settings, model, kind, item.name, on !== true))
                  }
                >
                  {item.label ?? item.name}
                  {carried ? ' — left out with what it uses' : item.hint ? ` — ${item.hint}` : ''}
                </Checkbox>
              )
            })
          )
        }
      </LongList>
    </div>
  )
}

function ColumnLists({
  model,
  settings,
  removed,
  disabled,
  onChange,
}: {
  model: SemanticPreviewModel
  settings: ModelSettings
  removed: Removed
  disabled?: boolean
  onChange: (settings: ModelSettings) => void
}) {
  const datasets = (model.datasets ?? []).filter(
    (d) => (d.fields ?? []).length > 0 && !removed.datasets.has(d.name),
  )
  if (datasets.length === 0) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <strong className="tw:text-sm">Columns</strong>
      {datasets.map((dataset) => {
        const fields = (dataset.fields ?? []).map((field) => ({
          name: `${dataset.name}.${field}`,
          label: field,
        }))
        const out = fields.filter((f) => removed.fields.has(f.name)).length
        return (
          <Collapsible key={dataset.name}>
            <Collapsible.Trigger asChild>
              <ButtonInline color="muted">
                {dataset.name} · {pluralize(fields.length - out, 'column')} kept
                {out ? `, ${out} left out` : ''}
              </ButtonInline>
            </Collapsible.Trigger>
            <Collapsible.Content>
              <ObjectList
                title={dataset.name}
                noun={{ one: 'column', other: 'columns' }}
                kind="fields"
                items={fields}
                model={model.name}
                settings={settings}
                removed={removed.fields}
                disabled={disabled}
                onChange={onChange}
              />
            </Collapsible.Content>
          </Collapsible>
        )
      })}
    </div>
  )
}

function removedSummary(removed: Removed): string {
  const parts = [
    removed.datasets.size && pluralize(removed.datasets.size, 'table'),
    removed.fields.size && pluralize(removed.fields.size, 'column'),
    removed.metrics.size && pluralize(removed.metrics.size, 'metric'),
    removed.relationships.size && pluralize(removed.relationships.size, 'relationship'),
    removed.glossary.size && pluralize(removed.glossary.size, 'glossary term'),
  ].filter(Boolean)
  return parts.length ? `Leaves out ${parts.join(', ')}.` : 'Keeps everything.'
}

function ModelEntry({
  model,
  settings,
  disabled,
  onChange,
}: {
  model: SemanticPreviewModel
  settings: ModelSettings
  disabled?: boolean
  onChange: (settings: ModelSettings) => void
}) {
  const selected = isModelSelected(settings, model.name)
  const removed = removedObjects(settings, model)
  const datasets = model.datasets ?? []
  const metrics = [...(model.metrics ?? []), ...datasets.flatMap((d) => d.metrics ?? [])].map(
    (m) => ({ name: m.name }),
  )
  const facts = [
    pluralize(datasets.length, 'table'),
    pluralize(metricCount(model), 'metric'),
    (model.relationships ?? []).length
      ? pluralize((model.relationships ?? []).length, 'relationship')
      : null,
    (model.glossary ?? []).length
      ? pluralize((model.glossary ?? []).length, 'glossary term')
      : null,
  ].filter(Boolean)
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <Checkbox
        checked={selected}
        disabled={disabled}
        onCheckedChange={(on) => onChange(setModelSelected(settings, model.name, on === true))}
      >
        <strong>{model.name}</strong>
      </Checkbox>
      <span className="tw:text-sm tw:text-muted-foreground">
        {!selected
          ? 'Not synced. If it was imported before, the next sync removes it.'
          : datasets.length > 0 && removed.datasets.size >= datasets.length
            ? 'Every table is left out, so this model is not synced. If it was imported before, the next sync removes it.'
            : `${facts.join(' · ')}. ${removedSummary(removed)}`}
      </span>
      {selected && (
        <Collapsible>
          <Collapsible.Trigger asChild>
            <ButtonInline>Choose what to keep</ButtonInline>
          </Collapsible.Trigger>
          <Collapsible.Content>
            <div className="tw:mt-2 tw:flex tw:flex-col tw:gap-4">
              <ObjectList
                title="Tables"
                noun={{ one: 'table', other: 'tables' }}
                kind="datasets"
                items={datasets.map((d) => ({ name: d.name, hint: d.source ?? undefined }))}
                model={model.name}
                settings={settings}
                removed={removed.datasets}
                disabled={disabled}
                onChange={onChange}
              />
              <ColumnLists
                model={model}
                settings={settings}
                removed={removed}
                disabled={disabled}
                onChange={onChange}
              />
              <ObjectList
                title="Metrics"
                noun={{ one: 'metric', other: 'metrics' }}
                kind="metrics"
                items={metrics}
                model={model.name}
                settings={settings}
                removed={removed.metrics}
                disabled={disabled}
                onChange={onChange}
              />
              <ObjectList
                title="Relationships"
                noun={{ one: 'relationship', other: 'relationships' }}
                kind="relationships"
                items={(model.relationships ?? []).map((r) => ({
                  name: r.name,
                  hint: `${r.from} → ${r.to}`,
                }))}
                model={model.name}
                settings={settings}
                removed={removed.relationships}
                disabled={disabled}
                onChange={onChange}
              />
              <ObjectList
                title="Glossary terms"
                noun={{ one: 'glossary term', other: 'glossary terms' }}
                kind="glossary"
                items={(model.glossary ?? []).map((term) => ({ name: term }))}
                model={model.name}
                settings={settings}
                removed={removed.glossary}
                disabled={disabled}
                onChange={onChange}
              />
            </div>
          </Collapsible.Content>
        </Collapsible>
      )}
    </div>
  )
}

export function ModelPicker({
  preview,
  settings,
  disabled,
  onChange,
}: {
  preview: SemanticSourcePreview
  settings: ModelSettings
  disabled?: boolean
  onChange: (settings: ModelSettings) => void
}) {
  const models = preview.models ?? []
  const selected = models.filter((m) => isModelSelected(settings, m.name)).length
  return (
    <SidePanelSection
      title="Models"
      description={
        models.length
          ? `${pluralize(selected, 'model')} of ${formatNumber(models.length)} sync. Anything left out is removed on the next sync and stays out.`
          : undefined
      }
    >
      {models.length === 0 ? (
        <StateView
          state="empty"
          message="The source has no models right now. Check what it scans, or sync it once models exist upstream."
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-3">
          <Checkbox
            checked={syncsNewModels(settings)}
            disabled={disabled}
            onCheckedChange={(on) => onChange(setSyncsNewModels(settings, models, on === true))}
          >
            Also sync models added upstream later
          </Checkbox>
          <LongList
            rows={models}
            noun={{ one: 'model', other: 'models' }}
            initialCount={20}
            searchFrom={6}
            matches={(model, term) => matchesAllTerms([model.name, model.description ?? ''], term)}
          >
            {(visible, state) =>
              state === 'nothing_found' ? (
                <StateView state="nothing_found" message="No model matches." />
              ) : (
                <div className="tw:flex tw:flex-col tw:gap-4">
                  {visible.map((model) => (
                    <ModelEntry
                      key={model.name}
                      model={model}
                      settings={settings}
                      disabled={disabled}
                      onChange={onChange}
                    />
                  ))}
                </div>
              )
            }
          </LongList>
          {preview.unreadable_documents ? (
            <span className="tw:text-sm tw:text-muted-foreground">
              {pluralize(preview.unreadable_documents, 'document')} could not be read and{' '}
              {pluralWord(preview.unreadable_documents, 'is', 'are')} not listed.
            </span>
          ) : null}
        </div>
      )}
    </SidePanelSection>
  )
}
