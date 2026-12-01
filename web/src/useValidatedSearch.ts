import type { AnyRoute, AnyRouter, Expand } from '@tanstack/react-router'

type RouteSearch<TRoute extends AnyRoute> = Expand<TRoute['types']['fullSearchSchema']>

export function useValidatedSearch<TRoute extends AnyRoute>(
  route: TRoute & (keyof RouteSearch<TRoute> extends never ? never : unknown),
): RouteSearch<TRoute> {
  return route.useMatch<AnyRouter, RouteSearch<TRoute>>({
    select: (match) => match._strictSearch,
    structuralSharing: true,
  }) as RouteSearch<TRoute>
}
