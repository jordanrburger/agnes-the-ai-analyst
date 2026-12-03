import { useQuery } from '@tanstack/react-query'
import { KEYS, type ArtifactDetailApi } from './api'

export const useParentSpacesQuery = (
  client: ArtifactDetailApi,
  artifactId: string,
  enabled = true,
) =>
  useQuery({
    queryKey: KEYS.spaces(artifactId),
    queryFn: () => client.spaces(artifactId),
    enabled,
  })

export const useSpaceMembersQuery = (
  client: ArtifactDetailApi,
  artifactId: string,
  enabled: boolean,
) =>
  useQuery({
    queryKey: KEYS.spaceMembers(artifactId),
    queryFn: () => client.spaceMembers(artifactId),
    enabled,
  })
