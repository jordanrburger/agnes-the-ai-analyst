import type { AnyRoute, AnyRouter } from '@tanstack/react-router'

export function useValidatedSearch<TRoute extends AnyRoute>(
  route: TRoute,
): TRoute['types']['fullSearchSchema'] {
  return route.useMatch<AnyRouter, TRoute['types']['fullSearchSchema']>({
    select: (match) => match._strictSearch,
    structuralSharing: true,
  })
}
