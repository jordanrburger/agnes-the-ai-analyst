import type { ExclusiveFacet, Facet } from '../facets'

export interface Dataset {
  id: string
  name: string
  owner: string
  domain: 'Sales' | 'Marketing' | 'Finance' | 'Operations'
  mode: 'local' | 'remote' | 'materialized'
  tags: string[]
  regions: string[]
  rows: number
  updated: string
}

export const DATASETS: Dataset[] = [
  {
    id: 'sales_orders',
    name: 'Sales orders',
    owner: 'jane.doe@example.com',
    domain: 'Sales',
    mode: 'local',
    tags: ['core', 'daily'],
    regions: ['Austria', 'Belgium', 'Czechia'],
    rows: 1_284_310,
    updated: '2026-10-05 06:12',
  },
  {
    id: 'marketing_analytics',
    name: 'Marketing analytics',
    owner: 'john.smith@example.com',
    domain: 'Marketing',
    mode: 'remote',
    tags: ['campaigns'],
    regions: ['Denmark', 'Estonia', 'Finland'],
    rows: 22_540_118,
    updated: '2026-10-05 04:40',
  },
  {
    id: 'finance_ledger',
    name: 'Finance ledger',
    owner: 'jane.doe@example.com',
    domain: 'Finance',
    mode: 'materialized',
    tags: ['core', 'monthly'],
    regions: ['France', 'Germany'],
    rows: 98_201,
    updated: '2026-10-01 23:00',
  },
  {
    id: 'web_sessions',
    name: 'Web sessions',
    owner: 'alex.taylor@example.com',
    domain: 'Marketing',
    mode: 'remote',
    tags: ['events', 'daily'],
    regions: ['Greece', 'Hungary', 'Ireland'],
    rows: 225_000_000,
    updated: '2026-10-05 07:55',
  },
  {
    id: 'customer_accounts',
    name: 'Customer accounts',
    owner: 'john.smith@example.com',
    domain: 'Sales',
    mode: 'local',
    tags: ['core'],
    regions: ['Italy', 'Latvia'],
    rows: 41_872,
    updated: '2026-10-04 18:20',
  },
  {
    id: 'invoices',
    name: 'Invoices',
    owner: 'sam.lee@example.com',
    domain: 'Finance',
    mode: 'local',
    tags: ['monthly'],
    regions: ['Lithuania', 'Netherlands', 'Poland'],
    rows: 310_455,
    updated: '2026-10-02 09:05',
  },
  {
    id: 'campaign_spend',
    name: 'Campaign spend',
    owner: 'alex.taylor@example.com',
    domain: 'Marketing',
    mode: 'materialized',
    tags: ['campaigns', 'daily'],
    regions: ['Portugal', 'Spain'],
    rows: 12_904,
    updated: '2026-10-05 05:30',
  },
  {
    id: 'warehouse_stock',
    name: 'Warehouse stock',
    owner: 'sam.lee@example.com',
    domain: 'Operations',
    mode: 'local',
    tags: [],
    regions: ['Sweden'],
    rows: 7_310,
    updated: '2026-10-03 12:00',
  },
]

export const DATASET_FACETS: Facet<Dataset>[] = [
  { key: 'domain', label: 'Domain', values: (d) => [d.domain] },
  { key: 'mode', label: 'Query mode', values: (d) => [d.mode] },
  { key: 'owner', label: 'Owner', values: (d) => [d.owner] },
  { key: 'tags', label: 'Tags', values: (d) => d.tags, multi: true },
]

export const REGION_FACET: Facet<Dataset> = {
  key: 'regions',
  label: 'Region',
  values: (d) => d.regions,
  multi: true,
}

export const STATUS_FACET: ExclusiveFacet = {
  key: 'status',
  label: 'Suggestion status',
  defaultValue: 'pending',
  options: [
    { value: 'pending', label: 'Pending', count: 12, tone: 'warn' },
    { value: 'accepted', label: 'Accepted', count: 48, tone: 'success' },
    { value: 'rejected', label: 'Rejected', count: 7, tone: 'danger' },
    { value: 'archived', label: 'Archived', count: 0, tone: 'muted', disabled: true },
  ],
}

export function formatRows(n: number): string {
  return n.toLocaleString('en-US')
}
