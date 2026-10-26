import type { components } from '../../api/schema'

export type RegistryRow = components['schemas']['TableRegistryRow']
export type TablesOverview = components['schemas']['AdminTablesOverview']
export type TableDelivery = components['schemas']['TableDelivery']

export interface PackageOption {
  id: string
  name: string
}

export interface TableRow {
  row: RegistryRow
  id: string
  name: string
  internal: boolean
  project: string
  delivery: TableDelivery | undefined
}
