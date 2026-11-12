import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { AppLink, type IndexAside, type StatusTone } from '../../patterns'
import { topicItemKey } from './TopicItemPanel'
import { useQuery } from '@tanstack/react-query'
import { unwrap } from '../../api/errors'
import { TOPICS_KEY } from './useTopics'
import { topicHref, type Topic, type TopicShape } from './topics'

export function topicMark(t: Pick<Topic, 'state' | 'disagreements'>): {
  tone: StatusTone
  label: string
} | null {
  switch (t.state) {
    case 'conflict':
      return { tone: 'failed', label: 'Conflict' }
    case 'waiting':
      return { tone: 'paused', label: 'Waiting' }
    case 'agreed':
      return { tone: 'ready', label: 'Agreed' }
    default:
      return { tone: 'draft', label: 'Not reviewed' }
  }
}

export function useTopicOf(api: ApiClient, bootstrap: Pick<Bootstrap, 'switches'>) {
  const shapes = useQuery({
    queryKey: TOPICS_KEY,
    queryFn: () =>
      unwrap(api.GET('/api/knowledge/topics')).then((body) => body.topics as TopicShape[]),
    enabled: bootstrap.switches?.knowledge === true,
    staleTime: 60_000,
  })
  return useMemo(() => {
    const of = new Map<string, Pick<Topic, 'id' | 'name'>>()
    for (const t of shapes.data ?? []) {
      for (const key of [...t.definitions, ...t.answers]) of.set(topicItemKey.definition(key), t)
      for (const id of t.decisions) of.set(topicItemKey.decision(id), t)
      for (const id of t.memory) of.set(topicItemKey.memory(id), t)
    }
    return (sel: string) => of.get(sel)
  }, [shapes.data])
}

export function withTopic(
  aside: IndexAside,
  topic: Pick<Topic, 'id' | 'name'> | undefined,
): IndexAside {
  if (!aside.open || !topic) return aside
  return {
    ...aside,
    content: (
      <>
        <p className="tw:m-0 tw:mb-3 tw:text-sm tw:text-muted-foreground">
          Part of <AppLink href={topicHref(topic.id)}>{topic.name}</AppLink>
        </p>
        {aside.content}
      </>
    ),
  }
}
