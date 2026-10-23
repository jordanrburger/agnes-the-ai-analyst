import type { ApiClient } from '../../api/client'

export async function embedSrc(
  api: ApiClient,
  artifact: { id: string; url?: string | null },
  version: number,
  vs?: number | null,
  opts: { reading?: boolean } = {},
): Promise<string | null> {
  if (!artifact.url) return null
  const { data, error } = await api.POST('/api/artifacts/{artifact_id}/embed-codes', {
    params: { path: { artifact_id: artifact.id } },
    body: { versions: [version], ...(opts.reading ? { purpose: 'view' } : {}) },
  } as never)
  if (error || !data) return null
  const code = (data as { codes?: Record<string, string> }).codes?.[String(version)]
  if (!code) return null
  const params = new URLSearchParams({ c: code })
  if (opts.reading) params.set('view', '1')
  if (vs && vs !== version) params.set('vs', String(vs))
  return `${artifact.url}/v/${version}/embed?${params.toString()}`
}
