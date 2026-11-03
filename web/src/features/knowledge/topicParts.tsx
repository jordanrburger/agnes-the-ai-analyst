import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { AppLink, type IndexAside, type StatusTone } from '../../patterns'
import { topicItemKey } from './TopicItemPanel'
import { useTopics } from './useTopics'
import { topicHref, type Topic } from './topics'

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

export function useTopicOf(api: ApiClient, bootstrap: Pick<Bootstrap, 'switches' | 'user'>) {
  const { topics } = useTopics(api, bootstrap)
  return useMemo(() => {
    const of = new Map<string, Topic>()
    for (const t of topics) {
      for (const d of [...t.definitions, ...t.answers]) {
        of.set(topicItemKey.definition(d.key), t)
        if (d.glossary) of.set(topicItemKey.definition(`def:term:${d.glossary.id}`), t)
      }
      for (const d of t.decisions) of.set(topicItemKey.decision(d.decision!.id), t)
      for (const m of t.memory) of.set(topicItemKey.memory(m.item.id), t)
    }
    return (sel: string) => of.get(sel)
  }, [topics])
}

export function withTopic(aside: IndexAside, topic: Topic | undefined): IndexAside {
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
