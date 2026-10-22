import type { components } from '../../api/schema'

export type DbState = components['schemas']['DbStateResponse']
export type DbJobStatus = components['schemas']['DbJobStatus']
export type MigrateRequest = components['schemas']['MigrateRequest']

export type BackendId =
  | 'duckdb'
  | 'side_car'
  | 'cloud'
  | 'side_car_in_progress'
  | 'cloud_in_progress'
  | 'duckdb_quack'

export type JobStatus = DbJobStatus['status']
