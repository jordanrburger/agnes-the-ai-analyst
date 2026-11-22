import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { agentReachKey } from '../agents-list/agentQueries'
import type { PickerAgent } from './api'
import { greeting, type Greeting } from './greeting'
import { landingApi, type Landing } from './landingApi'
import { CANNOT_REACH_DATA, connectionIssuesLine, reachLine, type ReachLine } from './reachLine'
import { landingSource, starterRow, type StarterRow } from './starters'
import { ownerLeft, trustLine } from './trustLine'

export interface LandingSetup {
  heading: string
  lede: string
  action: { label: string; href: string }
}

export interface LandingTopic {
  closed: boolean
}

export interface LandingView {
  greeting: Greeting
  description: string
  reach: ReachLine
  composerNote: ReachLine | null
  skills: { names: string[]; more: number }
  trust: string | null
  setup: LandingSetup | null
  lede: string | null
  offerTools: boolean
  starters: StarterRow | null
  loading: boolean
  failed: boolean
  placeholder: string | null
}

const NONE: ReachLine = { kind: 'none' }

const setupOf = (landing: Landing, brand: string): LandingSetup | null => {
  if (!landing.admin_notice) return null
  const go = landing.connect_options.find((option) => option.primary)
  return {
    heading: `Set up ${brand} for your team`,
    lede: `Nothing is connected yet, so ${brand} answers from general knowledge rather than your company's data. Connect where your data lives and it can answer from your own numbers.`,
    action: go
      ? { label: go.label, href: go.href }
      : { label: 'Add your first data', href: '/admin/data-sources?add=1' },
  }
}

const ledeOf = (landing: Landing, brand: string, shared: boolean): string | null => {
  if (landing.admin_notice) return null
  if (landing.home_no_reach) {
    return `Nothing has been connected for you yet, so ${brand} answers from general knowledge rather than your company's data. Ask your admin for access to the data you need.`
  }
  if (landing.home_returning || shared) return null
  return `Ask in plain language. ${brand} reads only what you can already reach, runs the query itself, and shows its working.`
}

const topicLine = (topic: LandingTopic, who: string) =>
  topic.closed
    ? `This topic with ${who} is done. Reopen it to write here again.`
    : `Your own thread with ${who}, kept apart from the main conversation. Start it with a question or a task.`

export const useLanding = ({
  api,
  brand,
  viewerName,
  preview,
  agent,
  topic,
}: {
  api: ApiClient
  brand: string
  viewerName: string | undefined
  preview: string | null
  agent: PickerAgent | undefined
  topic: LandingTopic | null
}) => {
  const client = useMemo(() => landingApi(api), [api])
  const queryClient = useQueryClient()
  const [hour] = useState(() => new Date().getHours())
  const landing = useQuery({
    queryKey: ['chat', 'landing', preview],
    queryFn: () => client.landing(preview),
    staleTime: 60_000,
    retry: false,
    meta: { errorShownInline: true },
  })
  const journey = useQuery({
    queryKey: ['chat', 'journey'],
    queryFn: () => client.journey(),
    staleTime: 60_000,
    retry: false,
    meta: { errorShownInline: true },
  })
  const shared = agent?.mine === false
  const sharedReach = useQuery({
    queryKey: agentReachKey(agent?.id ?? ''),
    queryFn: () => client.agentReach(agent?.id ?? ''),
    enabled: shared && agent !== undefined && !ownerLeft(agent),
    staleTime: 60_000,
    retry: false,
    meta: { errorShownInline: true },
  })

  const fallback = `${brand} answers from your company’s own data, documents and shared memory — and shows you where each answer came from.`
  const who = agent?.name || brand
  const data = landing.data
  const picked = agent ? { slug: agent.slug, mine: agent.mine } : null
  const sources = data ? landingSource(data, picked) : null
  const issues = sources?.own?.connection_issues ?? []
  const state = sources?.source?.state ?? ''
  const cannotReach = CANNOT_REACH_DATA.has(state)
  const reach =
    !data || shared
      ? NONE
      : issues.length
        ? connectionIssuesLine(issues)
        : reachLine(sources?.source ?? null, data.chat_capabilities, brand)

  const view: LandingView = {
    greeting: greeting(hour, viewerName),
    description: topic ? topicLine(topic, who) : agent?.role || fallback,
    reach,
    composerNote:
      !shared && (issues.length > 0 || cannotReach) && reach.kind !== 'none' ? reach : null,
    skills: {
      names: agent ? (sources?.own?.skills ?? []) : [],
      more: agent ? (sources?.own?.skills_more ?? 0) : 0,
    },
    trust: trustLine(agent, sharedReach.data),
    setup: data ? setupOf(data, brand) : null,
    lede: data ? ledeOf(data, brand, shared) : null,
    offerTools: data !== undefined && data.home_offer_tools && !cannotReach,
    starters: data ? starterRow(data, sources?.source ?? null, brand) : null,
    loading: landing.isPending,
    failed: landing.isError,
    placeholder: data?.admin_notice ? `Ask how to get ${brand} set up…` : null,
  }

  const greetIfNew = useCallback((): boolean => {
    const current = journey.data
    if (!current || current.onboarded) return false
    queryClient.setQueryData(['chat', 'journey'], { ...current, onboarded: true })
    client
      .patchJourney({ onboarded: true })
      .catch(() => void queryClient.invalidateQueries({ queryKey: ['chat', 'journey'] }))
    return true
  }, [client, journey.data, queryClient])

  const journeyState = journey.data
  return {
    view,
    retry: () => void landing.refetch(),
    greetIfNew,
    newcomer:
      journeyState !== undefined && !journeyState.first_asked && !journeyState.stack_setup_done,
    setupPending: data?.admin_setup ? !data.admin_setup.complete : false,
    loaded: data !== undefined,
    needsStack: journeyState !== undefined && !journeyState.stack_setup_done,
    stackDone: () => {
      if (journeyState) {
        queryClient.setQueryData(['chat', 'journey'], { ...journeyState, stack_setup_done: true })
      }
    },
  }
}
