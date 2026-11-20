import { useQuery } from '@tanstack/react-query'
import { peopleApi, personKey } from './api'
import { unitParam } from './model'
import type { MineUnit } from './peopleScope'

export function useMineUnit(email: string | null | undefined, enabled: boolean): MineUnit {
  const card = useQuery({
    queryKey: personKey(email ?? ''),
    queryFn: () => peopleApi.person(email ?? ''),
    enabled: enabled && Boolean(email),
  })
  const path = card.data?.unit_path
  return {
    path: path && path.length > 0 ? unitParam(path) : undefined,
    pending: enabled && Boolean(email) && card.isPending,
  }
}
