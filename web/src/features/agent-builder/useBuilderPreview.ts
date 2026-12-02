import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { agentBuilderApi } from '../agent-settings/api'
import type { BuilderAgent, PageContext } from '../agent-settings/model'
import { previewTransport } from './previewTransport'
import type { AgentBuilder } from './useAgentBuilder'
import { usePreviewSession } from './usePreviewSession'

type RuntimeFields = Pick<
  BuilderAgent,
  'slug' | 'name' | 'instructions' | 'tone' | 'greeting' | 'knowledge' | 'plugins'
>

export const runtimeFingerprint = (agent: RuntimeFields): string =>
  JSON.stringify({
    slug: agent.slug,
    name: agent.name,
    instructions: agent.instructions,
    tone: agent.tone,
    greeting: agent.greeting,
    knowledge: agent.knowledge,
    plugins: agent.plugins,
  })

interface Snapshot {
  key: string
  greeting: string
}

const snapshotOf = (agent: RuntimeFields): Snapshot => ({
  key: runtimeFingerprint(agent),
  greeting: agent.greeting,
})

export const SAVE_FAILED = 'The configuration could not be saved, so the preview did not start'
export const LOAD_FAILED = 'The agent could not be loaded, so the preview did not start'

export function useBuilderPreview(api: ApiClient, builder: AgentBuilder, recipient: boolean) {
  const client = useMemo(() => agentBuilderApi(api), [api])
  const transport = useMemo(() => previewTransport(api), [api])
  const queryClient = useQueryClient()
  const agent = builder.load.kind === 'ready' ? builder.load.agent : null
  const latest = useRef({ agent, builder, recipient, live: false })
  const agentId = useRef<string | null>(null)
  const pending = useRef<Snapshot | null>(null)
  const [opened, setOpened] = useState<Snapshot | null>(null)

  const controller = usePreviewSession({
    transport,
    resolveLabel: 'Saving configuration…',
    archiveOnLeave: true,
    readOnly: () => latest.current.recipient,
    sessionKey: () => agentId.current ?? latest.current.agent?.id ?? '',
    resolveSlug: async () => {
      const { agent: current, builder: owner, recipient: reader, live } = latest.current
      if (!current) return null
      agentId.current = current.id
      if (reader) {
        const fresh = await client.agent(current.id).catch((failure: unknown) => {
          throw new Error(`${LOAD_FAILED}: ${owner.failText(failure)}`)
        })
        pending.current = snapshotOf({ ...fresh, slug: current.slug })
        return current.slug
      }
      const sent = current
      const saved = await owner.save({ quiet: true })
      if (!saved && !live) {
        const reason = owner.saveError()
        throw new Error(reason ? `${SAVE_FAILED}: ${reason}` : `${SAVE_FAILED}.`)
      }
      if (saved) {
        agentId.current = saved.id
        pending.current = snapshotOf({ ...sent, slug: saved.slug })
      }
      return saved?.slug ?? current.slug
    },
    onSession: (_id, fresh) => {
      if (fresh) setOpened(pending.current)
    },
    onDailyLimit: () => {
      window.dispatchEvent(new CustomEvent('agnes:daily-limit-reached'))
      queryClient.setQueriesData<PageContext>({ queryKey: ['agent-builder', 'context'] }, (ctx) =>
        ctx?.daily_limit
          ? {
              ...ctx,
              daily_limit: {
                ...ctx.daily_limit,
                limit_reached: true,
                as_of: new Date().toISOString(),
              },
            }
          : ctx,
      )
    },
  })
  latest.current = {
    agent,
    builder,
    recipient,
    live: !!controller.state.sessionId && controller.state.live,
  }

  const shown = controller.state.sessionId ? opened : null
  const restart = () => {
    controller.restart()
    pending.current = null
    setOpened(null)
  }
  const currentId = agent?.id ?? null
  const restartRef = useRef(restart)
  restartRef.current = restart
  useEffect(() => {
    if (!currentId || !agentId.current || agentId.current === currentId) return
    agentId.current = null
    restartRef.current()
  }, [currentId])
  return {
    controller: { ...controller, restart },
    stale: !!shown && !!agent && runtimeFingerprint(agent) !== shown.key,
    greeting: shown ? shown.greeting : (agent?.greeting ?? ''),
  }
}

export type BuilderPreviewHandle = ReturnType<typeof useBuilderPreview>
