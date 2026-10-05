const FRIENDLY_BACKEND: Record<string, string> = {
  duckdb: 'DuckDB (on-VM file)',
  side_car: 'Side-car Postgres (container)',
  cloud: 'Managed cloud Postgres',
  side_car_in_progress: 'Side-car cutover in progress…',
  cloud_in_progress: 'Cloud cutover in progress…',
}

export function friendlyBackend(id: string): string {
  return FRIENDLY_BACKEND[id] ?? id
}

export function backendBadgeColor(id: string): 'green-inverse' | 'blue-inverse' | 'amber-inverse' {
  if (id === 'cloud') return 'green-inverse'
  if (id === 'side_car') return 'blue-inverse'
  return 'amber-inverse'
}

export function isNotYetSupported(target: string): boolean {
  return target === 'duckdb' || target === 'duckdb_quack'
}

export function transitionLabel(backend: string, target: string): string {
  if (target === 'side_car') {
    return backend === 'cloud' ? 'Move back to side-car Postgres' : 'Enable side-car Postgres'
  }
  if (target === 'cloud') {
    return backend === 'duckdb'
      ? 'Migrate straight to managed Postgres'
      : 'Migrate to managed Postgres'
  }
  if (target === 'duckdb_quack') {
    return 'Migrate to DuckDB Quack (coming soon)'
  }
  if (target === 'duckdb') {
    return 'Migrate back to DuckDB (not yet supported)'
  }
  return `Migrate to ${target}`
}
