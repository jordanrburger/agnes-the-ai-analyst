import { Progress } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { KpiTiles, Note, StateView, type KpiTile } from '../../patterns'
import { formatBytes } from '../admin-telemetry/sections'
import { dashboardApi, type ServerResources } from './api'

const REFRESH_MS = 30_000
const MEMORY_WARN_RATIO = 0.9
const TOP_SOURCES = 3
const GROW_DISK_FIX =
  'Ask whoever runs Agnes to grow the data disk, or unregister tables you no longer need.'

type Variant = 'default' | 'warning' | 'error'

interface Usage {
  used: number
  total: number
  scope: 'container' | 'host'
}

function percent(ratio: number | null | undefined): string {
  return ratio == null ? '—' : `${(ratio * 100).toFixed(1)}%`
}

function memoryUsage(memory: ServerResources['memory']): Usage | null {
  if (memory.limit_bytes && memory.used_bytes != null) {
    return { used: memory.used_bytes, total: memory.limit_bytes, scope: 'container' }
  }
  if (memory.total_bytes && memory.available_bytes != null) {
    return {
      used: memory.total_bytes - memory.available_bytes,
      total: memory.total_bytes,
      scope: 'host',
    }
  }
  return null
}

function diskTile(disk: ServerResources['disk']): KpiTile {
  const data = disk.data
  if (!data) return { label: 'Data disk', value: '—', footnote: 'Could not be read.' }
  return {
    label: 'Data disk',
    value: `${formatBytes(data.free_bytes)} free`,
    footnote: `${formatBytes(data.used_bytes)} used of ${formatBytes(data.total_bytes)}`,
  }
}

function extractsTile(extracts: ServerResources['extracts']): KpiTile {
  const top = extracts.sources
    .slice(0, TOP_SOURCES)
    .map((source) => `${source.source} ${formatBytes(source.bytes)}`)
    .join(' · ')
  return {
    label: 'Synced extracts',
    value: extracts.total_bytes == null ? '—' : formatBytes(extracts.total_bytes),
    footnote: top || 'No synced data yet.',
  }
}

function memoryTile(usage: Usage | null): KpiTile {
  if (!usage) return { label: 'Memory', value: '—', footnote: 'Could not be read.' }
  return {
    label: 'Memory',
    value: formatBytes(usage.used),
    footnote: `used of ${formatBytes(usage.total)} (${usage.scope})`,
  }
}

function cpuTile(cpu: ServerResources['cpu']): KpiTile {
  const load = [cpu.load_1m, cpu.load_5m, cpu.load_15m]
  const loadText = load.every((value) => value == null)
    ? 'Load not available'
    : `Load ${load.map((value) => value ?? '—').join(' / ')} (1/5/15 min)`
  const quota = cpu.quota_cores == null ? '' : ` · container limit ${cpu.quota_cores} cores`
  return {
    label: 'CPU',
    value: cpu.logical_count == null ? '—' : `${cpu.logical_count} cores`,
    footnote: `${loadText}${quota}`,
  }
}

function UsageMeter({
  label,
  used,
  total,
  detail,
  variant,
}: {
  label: string
  used: number
  total: number
  detail: string
  variant: Variant
}) {
  const pct = total > 0 ? Math.min(100, Math.round((used / total) * 100)) : 0
  return (
    <>
      <p>
        {label}: {formatBytes(used)} of {formatBytes(total)} used{detail}
      </p>
      <Progress value={pct} variant={variant} aria-label={`${label} used`} />
    </>
  )
}

function DiskNote({
  status,
  free,
}: {
  status: ServerResources['disk']['status']
  free: number | null | undefined
}) {
  if (status === 'critical') {
    return (
      <Note tone="danger" heading="Data disk is almost full">
        Only {percent(free)} is free. {GROW_DISK_FIX}
      </Note>
    )
  }
  if (status === 'warning') {
    return (
      <Note tone="warn" heading="Data disk is under 10% free">
        {percent(free)} is free. {GROW_DISK_FIX}
      </Note>
    )
  }
  return null
}

function diskVariant(status: ServerResources['disk']['status']): Variant {
  if (status === 'critical') return 'error'
  return status === 'warning' ? 'warning' : 'default'
}

export function ResourcesBody({ resources }: { resources: ServerResources }) {
  const { disk, extracts, memory, cpu } = resources
  const usage = memoryUsage(memory)
  return (
    <>
      <DiskNote status={disk.status} free={disk.data?.free_ratio} />
      <KpiTiles
        label="Server resources"
        tiles={[diskTile(disk), extractsTile(extracts), memoryTile(usage), cpuTile(cpu)]}
        columns={4}
      />
      {disk.data && (
        <UsageMeter
          label="Data disk"
          used={disk.data.used_bytes}
          total={disk.data.total_bytes}
          detail={`, ${percent(disk.data.free_ratio)} free`}
          variant={diskVariant(disk.status)}
        />
      )}
      {disk.state && (
        <UsageMeter
          label="State disk"
          used={disk.state.used_bytes}
          total={disk.state.total_bytes}
          detail={`, ${percent(disk.state.free_ratio)} free`}
          variant="default"
        />
      )}
      {usage && (
        <UsageMeter
          label="Memory"
          used={usage.used}
          total={usage.total}
          detail={` (${usage.scope})`}
          variant={usage.used / usage.total >= MEMORY_WARN_RATIO ? 'warning' : 'default'}
        />
      )}
    </>
  )
}

export function ServerResourcesCard({ api }: { api: ApiClient }) {
  const query = useQuery({
    queryKey: ['admin-dashboard', 'resources'],
    queryFn: () => dashboardApi(api).resources(),
    staleTime: REFRESH_MS,
  })
  if (query.isPending) return <StateView state="loading" message="Reading server resources…" />
  if (query.isError)
    return <StateView state="failed" message="Server resources could not be read." />
  return <ResourcesBody resources={query.data} />
}
