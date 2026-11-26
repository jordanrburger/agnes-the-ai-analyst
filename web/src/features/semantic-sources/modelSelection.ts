import type {
  ModelSettings,
  ObjectKind,
  SemanticPreviewModel,
  SemanticSource,
  SemanticSourcePreview,
} from './types'

export const OBJECT_KINDS: ObjectKind[] = [
  'datasets',
  'fields',
  'metrics',
  'relationships',
  'glossary',
]

export const DEFAULT_SYNC_INTERVAL_HOURS = 6

export const SYNC_INTERVAL_OPTIONS = [
  { value: '1', label: 'Every hour' },
  { value: '6', label: 'Every 6 hours' },
  { value: '12', label: 'Every 12 hours' },
  { value: '24', label: 'Every day' },
  { value: '168', label: 'Every week' },
  { value: '0', label: 'Only when synced by hand' },
]

export function intervalLabel(hours: number): string {
  return (
    SYNC_INTERVAL_OPTIONS.find((o) => o.value === String(hours))?.label ?? `Every ${hours} hours`
  )
}

function names(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
}

export function settingsFromConfig(
  config: Record<string, unknown> | null | undefined,
): ModelSettings {
  const c = config ?? {}
  const interval = c.sync_interval_hours
  const objects: ModelSettings['exclude_objects'] = {}
  const raw = c.exclude_objects
  if (raw && typeof raw === 'object') {
    for (const [model, kinds] of Object.entries(raw as Record<string, unknown>)) {
      if (!kinds || typeof kinds !== 'object') continue
      const picked: Partial<Record<ObjectKind, string[]>> = {}
      for (const kind of OBJECT_KINDS) {
        const list = names((kinds as Record<string, unknown>)[kind])
        if (list.length) picked[kind] = list
      }
      objects[model] = picked
    }
  }
  return {
    include_models: Array.isArray(c.include_models) ? names(c.include_models) : null,
    exclude_models: names(c.exclude_models),
    exclude_objects: objects,
    sync_interval_hours: typeof interval === 'number' ? interval : DEFAULT_SYNC_INTERVAL_HOURS,
  }
}

export function settingsFromSource(source: SemanticSource): ModelSettings {
  return settingsFromConfig(source.config as Record<string, unknown> | null | undefined)
}

export function settingsFromPreview(preview: SemanticSourcePreview): ModelSettings {
  return settingsFromConfig(preview as unknown as Record<string, unknown>)
}

export const EMPTY_SETTINGS: ModelSettings = {
  include_models: null,
  exclude_models: [],
  exclude_objects: {},
  sync_interval_hours: DEFAULT_SYNC_INTERVAL_HOURS,
}

export function syncsNewModels(settings: ModelSettings): boolean {
  return settings.include_models === null
}

export function isModelSelected(settings: ModelSettings, name: string): boolean {
  if (settings.include_models !== null && !settings.include_models.includes(name)) return false
  return !settings.exclude_models.includes(name)
}

export function setModelSelected(
  settings: ModelSettings,
  name: string,
  selected: boolean,
): ModelSettings {
  if (settings.include_models !== null) {
    const include = settings.include_models.filter((n) => n !== name)
    return {
      ...settings,
      include_models: selected ? [...include, name].sort() : include,
      exclude_models: settings.exclude_models.filter((n) => n !== name),
    }
  }
  const exclude = settings.exclude_models.filter((n) => n !== name)
  return { ...settings, exclude_models: selected ? exclude : [...exclude, name].sort() }
}

export function setSyncsNewModels(
  settings: ModelSettings,
  models: SemanticPreviewModel[],
  on: boolean,
): ModelSettings {
  const selected = models.filter((m) => isModelSelected(settings, m.name)).map((m) => m.name)
  if (on) {
    const exclude = models.filter((m) => !selected.includes(m.name)).map((m) => m.name)
    return { ...settings, include_models: null, exclude_models: exclude.sort() }
  }
  return { ...settings, include_models: selected.sort(), exclude_models: [] }
}

export function excludedOf(settings: ModelSettings, model: string, kind: ObjectKind): string[] {
  return settings.exclude_objects[model]?.[kind] ?? []
}

export function setObjectExcluded(
  settings: ModelSettings,
  model: string,
  kind: ObjectKind,
  name: string,
  excluded: boolean,
): ModelSettings {
  const current = excludedOf(settings, model, kind).filter((n) => n !== name)
  const next = excluded ? [...current, name].sort() : current
  const kinds = { ...settings.exclude_objects[model], [kind]: next }
  const objects = { ...settings.exclude_objects, [model]: kinds }
  return { ...settings, exclude_objects: objects }
}

export interface Removed {
  datasets: Set<string>
  fields: Set<string>
  metrics: Set<string>
  relationships: Set<string>
  glossary: Set<string>
}

function allMetrics(model: SemanticPreviewModel) {
  return [...(model.metrics ?? []), ...(model.datasets ?? []).flatMap((d) => d.metrics ?? [])]
}

export function removedObjects(settings: ModelSettings, model: SemanticPreviewModel): Removed {
  const tableNames = new Set((model.datasets ?? []).map((d) => d.name))
  const datasets = new Set(
    excludedOf(settings, model.name, 'datasets').filter((name) => tableNames.has(name)),
  )
  const fieldsOut = new Set(excludedOf(settings, model.name, 'fields'))
  const fields = new Set(
    (model.datasets ?? [])
      .filter((d) => !datasets.has(d.name))
      .flatMap((d) => (d.fields ?? []).map((f) => `${d.name}.${f}`))
      .filter((f) => fieldsOut.has(f)),
  )
  const metricsOut = new Set(excludedOf(settings, model.name, 'metrics'))
  const metrics = new Set(
    allMetrics(model)
      .filter(
        (m) =>
          metricsOut.has(m.name) ||
          (m.reads_datasets ?? []).some((d) => datasets.has(d)) ||
          (m.reads_fields ?? []).some((f) => fields.has(f)),
      )
      .map((m) => m.name),
  )
  const relationshipsOut = new Set(excludedOf(settings, model.name, 'relationships'))
  const relationships = new Set(
    (model.relationships ?? [])
      .filter(
        (r) =>
          relationshipsOut.has(r.name) ||
          datasets.has(r.from) ||
          datasets.has(r.to) ||
          (r.from_columns ?? []).some((c) => fields.has(`${r.from}.${c}`)) ||
          (r.to_columns ?? []).some((c) => fields.has(`${r.to}.${c}`)),
      )
      .map((r) => r.name),
  )
  const glossaryOut = new Set(excludedOf(settings, model.name, 'glossary'))
  const glossary = new Set((model.glossary ?? []).filter((t) => glossaryOut.has(t)))
  return { datasets, fields, metrics, relationships, glossary }
}

export function removedCount(removed: Removed): number {
  return OBJECT_KINDS.reduce((sum, kind) => sum + removed[kind].size, 0)
}

export function metricCount(model: SemanticPreviewModel): number {
  return allMetrics(model).length
}

function cleanObjects(settings: ModelSettings, models: SemanticPreviewModel[] | null) {
  const known = models ? new Set(models.map((m) => m.name)) : null
  const out: Record<string, Partial<Record<ObjectKind, string[]>>> = {}
  for (const [model, kinds] of Object.entries(settings.exclude_objects)) {
    if (known && !known.has(model)) continue
    const picked: Partial<Record<ObjectKind, string[]>> = {}
    for (const kind of OBJECT_KINDS) {
      const list = kinds[kind] ?? []
      if (list.length) picked[kind] = list
    }
    if (Object.keys(picked).length) out[model] = picked
  }
  return out
}

export function settingsBody(settings: ModelSettings, models: SemanticPreviewModel[] | null) {
  return {
    include_models: settings.include_models,
    exclude_models: settings.exclude_models,
    exclude_objects: cleanObjects(settings, models),
    sync_interval_hours: settings.sync_interval_hours,
  }
}

export function sameSettings(a: ModelSettings, b: ModelSettings): boolean {
  return JSON.stringify(settingsBody(a, null)) === JSON.stringify(settingsBody(b, null))
}
