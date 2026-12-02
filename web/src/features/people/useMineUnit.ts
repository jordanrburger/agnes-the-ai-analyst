import { useQuery } from '@tanstack/react-query'
import { peopleApi, personKey, unitsKey } from './api'
import { scopeUnitPath, unitParam } from './model'
import type { MineUnit } from './peopleScope'

export function useMineUnit(email: string | null | undefined, enabled: boolean): MineUnit {
  const asks = enabled && Boolean(email)
  const card = useQuery({
    queryKey: personKey(email ?? ''),
    queryFn: () => peopleApi.person(email ?? ''),
    enabled: asks,
  })
  const bare = !card.data?.unit_path?.length && Boolean(card.data?.unit?.trim())
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units, enabled: asks && bare })
  const path = card.data ? scopeUnitPath(card.data, units.data?.units ?? []) : null
  return {
    path: path && path.length > 0 ? unitParam(path) : undefined,
    pending: asks && (card.isPending || (bare && units.isPending)),
    none:
      asks &&
      (card.isError ||
        (Boolean(card.data) && !card.data?.unit_path?.length && !card.data?.unit?.trim())),
  }
}
