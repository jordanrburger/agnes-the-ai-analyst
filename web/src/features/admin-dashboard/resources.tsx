import { Button, Progress } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { KpiTiles, Note, StateView, type KpiTile } from '../../patterns'
import { formatBytes as formatSize } from '../../patterns/numberFormat'
import { dashboardApi, type ServerResources } from './api'
import { useBrand } from '../../brand'

const REFRESH_MS = 30_000
const TOP_SOURCES = 3

type Variant = 'default' | 'warning' | 'error'

interface Usage {
  used: number
  total: number
  limited: boolean
}

function formatBytes(value: number | null | undefined): string {
  return value == null ? '—' : formatSize(value)
}

function memoryUsage(memory: ServerResources['memory']): Usage | null {
  if (memory.limit_bytes && memory.used_bytes != null) {
    return { used: memory.used_bytes, total: memory.limit_bytes, limited: true }
  }
  if (memory.total_bytes && memory.available_bytes != null) {
    return {
      used: memory.total_bytes - memory.available_bytes,
      total: memory.total_bytes,
      limited: false,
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
  const more = extracts.sources.length - TOP_SOURCES
  return {
    label: 'Synced extracts',
    value: extracts.total_bytes == null ? '—' : formatBytes(extracts.total_bytes),
    footnote: more > 0 ? `${top} · +${more} more` : top || 'No synced data yet.',
  }
}

function memoryTile(usage: Usage | null): KpiTile {
  if (!usage) return { label: 'Memory', value: '—', footnote: 'Could not be read.' }
  return {
    label: 'Memory',
    value: `${formatBytes(usage.used)} used`,
    footnote: usage.limited
      ? `of ${formatBytes(usage.total)}, the limit for this server`
      : `of ${formatBytes(usage.total)} on this machine`,
  }
}

function cpuTile(cpu: ServerResources['cpu']): KpiTile {
  const { load_1m: now, load_5m: five, load_15m: fifteen } = cpu
  const load =
    now == null || five == null || fifteen == null
      ? 'Load not available'
      : `Load ${now} now, ${five} over 5 min, ${fifteen} over 15 min`
  const limit = cpu.quota_cores == null ? '' : `Limited to ${cpu.quota_cores} cores. `
  return {
    label: 'CPU',
    value: cpu.logical_count == null ? '—' : `${cpu.logical_count} cores`,
    footnote: `${limit}${load}`,
  }
}

function UsageMeter({
  label,
  used,
  total,
  variant,
}: {
  label: string
  used: number
  total: number
  variant: Variant
}) {
  const pct = total > 0 ? Math.min(100, Math.round((used / total) * 100)) : 0
  return <Progress value={pct} variant={variant} aria-label={`${label} used`} />
}

function DiskNote({
  status,
  free,
}: {
  status: ServerResources['disk']['status']
  free: number | null | undefined
}) {
  const brand = useBrand()
  if (status !== 'error' && status !== 'warning') return null
  return (
    <Note
      tone={status === 'error' ? 'danger' : 'warn'}
      heading={status === 'error' ? 'Data disk is almost full' : 'Data disk is running low'}
      actions={[{ label: 'Open tables', href: '/admin/tables' }]}
    >
      {formatBytes(free)} is free: ask whoever runs {brand.full} to grow the data disk.
    </Note>
  )
}

function diskVariant(status: ServerResources['disk']['status']): Variant {
  if (status === 'error') return 'error'
  return status === 'warning' ? 'warning' : 'default'
}

export function ResourcesBody({ resources }: { resources: ServerResources }) {
  const { disk, extracts, memory, cpu } = resources
  const usage = memoryUsage(memory)
  return (
    <>
      <DiskNote status={disk.status} free={disk.data?.free_bytes} />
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
          variant={diskVariant(disk.status)}
        />
      )}
      {disk.state && (
        <UsageMeter
          label="State disk"
          used={disk.state.used_bytes}
          total={disk.state.total_bytes}
          variant="default"
        />
      )}
      {usage && (
        <UsageMeter label="Memory" used={usage.used} total={usage.total} variant="default" />
      )}
    </>
  )
}

export function ServerResourcesCard({ api }: { api: ApiClient }) {
  const query = useQuery({
    queryKey: ['admin-dashboard', 'resources'],
    queryFn: () => dashboardApi(api).resources(),
    staleTime: REFRESH_MS,
    refetchInterval: REFRESH_MS,
  })
  if (query.isPending) return <StateView state="loading" message="Reading server resources…" />
  if (query.isError)
    return (
      <StateView
        state="failed"
        message="Server resources could not be read."
        action={
          <Button variant="secondary" onClick={() => void query.refetch()}>
            Try again
          </Button>
        }
      />
    )
  return <ResourcesBody resources={query.data} />
}
