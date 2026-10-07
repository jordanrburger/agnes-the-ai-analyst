import { ApiError } from '../../api/errors'
import type { FormValues } from '../FormPage'
import type { QueryLike } from '../IndexPage'

export type PackageStatus = 'active' | 'draft' | 'archived'

export interface PackageRow {
  id: string
  name: string
  description: string
  owner: string
  tables: number
  status: PackageStatus
  updatedAt: string
}

export const PACKAGES: PackageRow[] = [
  {
    id: 'sales-orders',
    name: 'Sales orders',
    description: 'Orders, line items and refunds for the sales team.',
    owner: 'jane.doe@example.com',
    tables: 6,
    status: 'active',
    updatedAt: '2026-09-28',
  },
  {
    id: 'marketing-analytics',
    name: 'Marketing analytics',
    description: 'Campaign spend, attribution and web sessions.',
    owner: 'john.smith@example.com',
    tables: 9,
    status: 'active',
    updatedAt: '2026-09-30',
  },
  {
    id: 'finance',
    name: 'Finance',
    description: 'Invoices, payments and the general ledger.',
    owner: 'jane.doe@example.com',
    tables: 4,
    status: 'draft',
    updatedAt: '2026-10-01',
  },
  {
    id: 'customer-support',
    name: 'Customer support',
    description: 'Tickets, satisfaction scores and response times.',
    owner: 'alex.taylor@example.com',
    tables: 3,
    status: 'archived',
    updatedAt: '2026-08-14',
  },
]

export interface PackageTable {
  name: string
  rows: number
  mode: 'local' | 'remote'
}

export interface PackageDetail {
  id: string
  name: string
  description: string
  owner: string
  status: PackageStatus
  createdAt: string
  updatedAt: string
  groups: string[]
  tables: PackageTable[]
}

export const PACKAGE_DETAIL: PackageDetail = {
  id: 'sales-orders',
  name: 'Sales orders',
  description: 'Orders, line items and refunds for the sales team.',
  owner: 'jane.doe@example.com',
  status: 'active',
  createdAt: '2026-03-12',
  updatedAt: '2026-09-28',
  groups: ['Sales', 'Finance'],
  tables: [
    { name: 'orders', rows: 1284330, mode: 'local' },
    { name: 'order_items', rows: 5120774, mode: 'local' },
    { name: 'refunds', rows: 20412, mode: 'local' },
    { name: 'web_sessions', rows: 225000000, mode: 'remote' },
  ],
}

export const PACKAGE_DETAIL_EMPTY: PackageDetail = {
  ...PACKAGE_DETAIL,
  id: 'finance',
  name: 'Finance',
  description: 'Invoices, payments and the general ledger.',
  status: 'draft',
  groups: [],
  tables: [],
}

export interface PackageSettings extends FormValues {
  name: string
  description: string
  refreshHours: number
  autoSync: boolean
  contact: string
  retentionDays: number
}

export const PACKAGE_SETTINGS: PackageSettings = {
  name: 'Sales orders',
  description: 'Orders, line items and refunds for the sales team.',
  refreshHours: 6,
  autoSync: true,
  contact: 'jane.doe@example.com',
  retentionDays: 90,
}

export function loaded<T>(data: T): QueryLike<T> {
  return { data, isPending: false, isError: false }
}

export function pending<T>(): QueryLike<T> {
  return { isPending: true, isError: false }
}

export function failed<T>(error: unknown): QueryLike<T> {
  return { isPending: false, isError: true, error }
}

export const SERVER_ERROR = new ApiError('The server could not load this data package.', 500)

export const NOT_FOUND = new ApiError('Data package not found', 404)

export const NAME_TAKEN = new ApiError('Validation failed', 422, [
  { field: 'name', message: 'A data package with this name already exists.' },
])

export const SAVE_FAILED = new ApiError('Could not save the settings. Try again in a moment.', 503)
