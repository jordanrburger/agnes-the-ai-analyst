import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { CodeBlock, LoadFailed, Note, StateView, type DetailPageProps } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { fetchAgentDetail } from '../agents-list/agentQueries'
import { agentsListApi } from '../agents-list/api'
import { StandingInstructions } from '../personal-agent/StandingInstructions'
import { standingApi } from '../personal-agent/standing'
import { AboutReach } from './AboutReach'
import {
  chatBlocked,
  parseAbout,
  REACH_LOADING,
  REACH_WORDED,
  reachView,
  stateCallouts,
  toolsTitle,
  whoLine,
  viaLine,
  type AboutInfo,
} from './aboutModel'
import {
  displayName,
  type BuilderAgent,
  type IndexRow,
  type PageContext,
} from '../agent-settings/model'
import { PreviewPane } from './PreviewPane'
import type { BuilderPreviewHandle } from './useBuilderPreview'
import { ViaLine } from './ViaLine'
import type { PageHeaderStatus } from '../../patterns/PageHeader'

export const RECIPIENT_NOTE = 'A real session with this agent, as its owner saved it.'

interface AboutInput {
  agent: BuilderAgent
  row: IndexRow | null
  context: PageContext
  status: PageHeaderStatus
}

const muted = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export function useAboutPage(
  api: ApiClient,
  input: AboutInput | null,
  preview: BuilderPreviewHandle,
): DetailPageProps<AboutInfo> | null {
  const agentId = input?.agent.id ?? ''
  const [previewOpen, setPreviewOpen] = useState(false)
  const [focusKey, setFocusKey] = useState(0)
  const queryClient = useQueryClient()
  const about = useQuery({
    queryKey: ['agent-builder', 'about', agentId],
    queryFn: async () => parseAbout(await fetchAgentDetail(queryClient, api, agentId)),
    enabled: !!input,
  })
  const reach = useQuery({
    queryKey: ['agent-builder', 'about-reach', agentId],
    queryFn: () => agentsListApi(api).reach(agentId),
    enabled: !!input,
    staleTime: 0,
    gcTime: 0,
  })
  if (!input) return null
  const { agent, context, status } = input
  const name = displayName(agent, 'Untitled')

  const togglePreview = () => {
    if (previewOpen) preview.controller.restart()
    else setFocusKey((key) => key + 1)
    setPreviewOpen(!previewOpen)
  }

  return {
    query: about,
    loading: 'Loading agent…',
    notFound: <StateView state="not_found" message="This agent no longer exists." />,
    failed: (
      <LoadFailed
        what="this agent"
        query={about}
        notFound={<StateView state="not_found" message="This agent no longer exists." />}
      />
    ),
    header: (info) => {
      const blocked = chatBlocked(info, context.viewer)
      return {
        title: name,
        back: { href: '/agents', label: 'All agents' },
        mark: <AgentAvatar seed={agent.id} size={32} kind="named" />,
        status,
        subtitle: (
          <span className="tw:flex tw:flex-col tw:gap-0.5">
            <ViaLine phrases={viaLine(info)} />
            <span>{whoLine(info)}</span>
          </span>
        ),
        secondaryAction: (
          <Button
            variant="secondary"
            aria-pressed={previewOpen}
            disabledReason={blocked || undefined}
            onClick={togglePreview}
          >
            {previewOpen ? 'Hide preview' : 'Preview'}
          </Button>
        ),
        primaryAction: blocked ? (
          <Button disabledReason={blocked}>Chat →</Button>
        ) : (
          <Button asChild>
            <Link to="/chat" search={{ agent: agent.slug ?? undefined }}>
              Chat →
            </Link>
          </Button>
        ),
      }
    },
    notes: (info) => {
      const items = [
        ...stateCallouts(info, context.viewer).map((callout) => ({
          id: callout.kind,
          tone: 'warn' as const,
          title: callout.title,
          detail: callout.body,
        })),
        ...(info.toolsUnavailable.length > 0
          ? [
              {
                id: 'tools',
                tone: 'warn' as const,
                title: toolsTitle(info.toolsUnavailable.length),
                detail: (
                  <ul className="tw:m-0 tw:pl-4">
                    {info.toolsUnavailable.map((tool) => (
                      <li key={`${tool.source}:${tool.name}`}>
                        {tool.source} · {tool.name}: {tool.reason}
                      </li>
                    ))}
                  </ul>
                ),
              },
            ]
          : []),
      ]
      return items.length > 0 ? <Note items={items} /> : null
    },
    sections: (info) => [
      ...(previewOpen
        ? [
            {
              id: 'preview',
              title: 'Preview',
              body: (
                <div className="tw:flex tw:flex-col" style={{ height: 448 }}>
                  <PreviewPane
                    controller={preview.controller}
                    brand={name}
                    emptyText={`Talk to ${name} the way your team will.`}
                    placeholder={`Ask ${name}…`}
                    greeting={preview.greeting}
                    note={RECIPIENT_NOTE}
                    stale={preview.stale}
                    locked={null}
                    focusKey={focusKey}
                  />
                </div>
              ),
            },
          ]
        : []),
      {
        id: 'what-it-does',
        title: 'What it does',
        body: (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <p className={info.role ? 'tw:m-0' : muted}>{info.role || 'No description yet.'}</p>
            {agent.greeting.trim() && <p className={muted}>Opens with: {agent.greeting}</p>}
          </div>
        ),
      },
      {
        id: 'reach',
        title: reach.data ? reachView(reach.data, info).heading : REACH_WORDED,
        body: reach.isPending ? (
          <StateView state="loading" message={REACH_LOADING} />
        ) : reach.isError ? (
          <LoadFailed what="what this agent can reach" query={reach} />
        ) : (
          <AboutReach reach={reach} info={info} />
        ),
      },
      ...(context.switches.standing_instructions
        ? [
            {
              id: 'standing',
              title: 'Your standing instructions',
              body: (
                <StandingInstructions
                  api={standingApi(api)}
                  agentId={agent.id}
                  inPanel
                  canShare={false}
                  intro={
                    <p className={muted}>
                      What this agent does for you every time. Only you can see your own.
                    </p>
                  }
                />
              ),
            },
          ]
        : []),
      {
        id: 'instructions',
        title: 'How it’s instructed',
        collapsible: 'closed',
        body: agent.instructions.trim() ? (
          <CodeBlock code={agent.instructions} label="Instructions" wrap />
        ) : (
          <p className={muted}>No instructions written yet.</p>
        ),
      },
    ],
  }
}
