import type { ReactNode } from 'react'
import type { components } from '../../api/schema'

export type SemanticModelOverview = components['schemas']['SemanticModelOverview']
export type OverviewTab = SemanticModelOverview['active_tab']

export const OVERVIEW_TABS: readonly OverviewTab[] = [
  'datasets',
  'metrics',
  'constraints',
  'relationships',
  'glossary',
]

export const TAB_LABELS: Record<OverviewTab, string> = {
  datasets: 'Datasets',
  metrics: 'Metrics',
  constraints: 'Constraints',
  relationships: 'Relationships',
  glossary: 'Glossary',
}

export const TAB_NOUNS: Record<OverviewTab, string> = {
  datasets: 'datasets',
  metrics: 'metrics',
  constraints: 'constraints',
  relationships: 'relationships',
  glossary: 'glossary terms',
}

export interface OverviewSearch {
  tab?: OverviewTab
  q?: string
  model_id?: string
  from_chat?: string
}

export interface OverviewRow {
  key: string
  cells: Record<string, ReactNode>
}

export type PendingAction = 'detach' | 'reattach' | null

export type DatasetTable = NonNullable<SemanticModelOverview['datasets'][number]['table']>

export interface DatasetLinkActions {
  link: (dataset: string) => void
  unlink: (dataset: string) => void
}
