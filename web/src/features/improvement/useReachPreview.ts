import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { ImprovementApi } from './api'
import { domainLabel } from './format'
import { describeReach } from './reach'
import type { Domain, ShareTarget } from './types'

const GROUP_PREFIX = 'group:'

export interface ReachPreviewText {
  text: string
  warning: string | null
}

function groupName(scope: string, audiences: readonly ShareTarget[]): string {
  const id = scope.startsWith(GROUP_PREFIX) ? scope.slice(GROUP_PREFIX.length) : scope
  return audiences.find((target) => target.id === id)?.name ?? 'That group'
}

function domainNames(ids: readonly string[], domains: readonly Domain[]): string {
  return ids.map((id) => domainLabel(domains, id)).join(', ')
}

export function useReachPreview(
  reach: ImprovementApi['reach'] | undefined,
  scope: string,
  domainIds: readonly string[],
  context: { domains: readonly Domain[]; audiences: readonly ShareTarget[] },
): ReachPreviewText | null {
  const query = useQuery({
    queryKey: ['improvement', 'reach', scope, [...domainIds].sort()],
    queryFn: () => (reach ? reach(scope, domainIds) : Promise.reject(new Error('no reach'))),
    enabled: reach !== undefined,
    placeholderData: keepPreviousData,
    retry: false,
  })
  if (!query.data) return null
  const text = describeReach(query.data.shared_with, context.domains).text
  const warning = query.data.reaches_almost_no_one
    ? `${groupName(scope, context.audiences)} can't read ${domainNames(domainIds, context.domains)}: this would reach almost no one.`
    : null
  return { text, warning }
}
