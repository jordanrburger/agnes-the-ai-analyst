import type { components } from '../../api/schema'

export type ApprovalBlock = components['schemas']['ApprovalBlock']
export type MetricCatalog = components['schemas']['MetricCatalog']
export type MetricRow = components['schemas']['MetricCatalogRow']
export type ApprovalPreview = components['schemas']['ApprovalPreview']
export type ApprovalFinding = components['schemas']['ApprovalFinding']
export type Capabilities = components['schemas']['ApprovalCapabilities']
export type MetricWaiting = components['schemas']['MetricWaitingOut']

export type ContractFields = {
  time_column: string
  time_column_cast: '' | 'DATE' | 'TIMESTAMP'
  required_predicates: string[]
  dimensions: string[]
  grains: string[]
}

export type Contract = Omit<ContractFields, 'time_column_cast'> & {
  time_column_cast?: 'DATE' | 'TIMESTAMP'
  table: string
  aggregate: string
  timezone: string
}

export type OwnerFacet = 'all' | 'mine' | 'unassigned'
export type ApprovalFacet = 'all' | 'attention' | 'approved' | 'lapsed' | 'none'

export interface CatalogSearch {
  q?: string
  domain?: string[]
  source?: string[]
  model?: string[]
  no_model?: boolean
  from_chat?: string
  owner?: Exclude<OwnerFacet, 'all'>
  approval?: Exclude<ApprovalFacet, 'all'>
}

export interface MetricDefinition {
  description_text?: string
  type?: string
  unit?: string
  grain?: string
  table_name?: string
  tables?: string[]
  dimensions?: string[]
  synonyms?: string[]
  notes?: string[]
  expression?: string
  sql?: string
  source?: string
  time_column?: string
  filters?: string[]
  sql_variants?: Record<string, string>
  validation?: Record<string, unknown>
}

export function definitionOf(row: MetricRow): MetricDefinition {
  return row as MetricDefinition
}

export interface EditorMetric {
  id: string
  label: string
  grain?: string | null
}
