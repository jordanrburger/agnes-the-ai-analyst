import { useQuery } from '@tanstack/react-query'
import { createApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type DesignSystemSummary = components['schemas']['DesignSystemOut']
export type ResolvedDesignSystem = components['schemas']['DesignSystemResolved']

export const SWATCH_ROLES = ['background', 'surface', 'text', 'accent', 'border'] as const

const SAFE_COLOUR =
  /^(?:#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})|(?:rgba?|hsla?)\(\s*[0-9.%]+(?:\s*,\s*[0-9.%]+){2}(?:\s*,\s*[0-9.]+)?\s*\)|(?:rgba?|hsla?)\(\s*[0-9.%]+(?:\s+[0-9.%]+){2}(?:\s*\/\s*[0-9.%]+)?\s*\))$/

const client = createApiClient('')

export const DESIGN_KEYS = {
  list: (q: string) => ['artifact-editor', 'design-systems', q] as const,
  resolve: (ref: string) => ['artifact-editor', 'design-system', ref] as const,
}

export function swatchColours(summary: DesignSystemSummary | undefined): string[] {
  const swatches = summary?.swatches
  if (!swatches) return []
  const found: string[] = []
  for (const role of SWATCH_ROLES) {
    const value = swatches[role]
    if (typeof value === 'string' && SAFE_COLOUR.test(value.trim())) found.push(value.trim())
  }
  return found
}

export function useDesignSystemList(q: string) {
  return useQuery({
    queryKey: DESIGN_KEYS.list(q),
    queryFn: () => unwrap(client.GET('/api/design-systems', { params: { query: q ? { q } : {} } })),
    staleTime: 0,
    retry: false,
  })
}

export function useResolvedDesignSystem(ref: string | null, fresh = false) {
  return useQuery({
    queryKey: DESIGN_KEYS.resolve(ref ?? ''),
    queryFn: () =>
      unwrap(client.GET('/api/design-systems/resolve', { params: { query: { ref: ref ?? '' } } })),
    enabled: ref !== null,
    staleTime: fresh ? 0 : Infinity,
    refetchOnMount: fresh ? 'always' : true,
    retry: false,
  })
}

export function useInheritedDesignSystem(artifactId: string | null): string | null {
  const found = useQuery({
    queryKey: ['artifact-editor', 'inherited-design-system', artifactId ?? ''],
    queryFn: () =>
      unwrap(
        client.GET('/api/artifacts/{artifact_id}', {
          params: { path: { artifact_id: artifactId ?? '' } } as never,
        }),
      ),
    enabled: artifactId !== null,
    staleTime: 30_000,
    retry: false,
  })
  const ref = (found.data as { design_system_ref?: string | null } | undefined)?.design_system_ref
  return typeof ref === 'string' && ref ? ref : null
}
