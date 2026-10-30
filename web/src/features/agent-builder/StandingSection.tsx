import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { BuilderSection } from '../../patterns/BuilderShell'
import { StandingInstructions } from '../personal-agent/StandingInstructions'
import { standingApi, standingKeys } from '../personal-agent/standing'

export interface StandingSectionProps {
  api: ApiClient
  agentId: string
  owner: boolean
  number: number
}

export function standingSummary(count: number | undefined, failed: boolean): string {
  if (failed) return ''
  if (count === undefined) return '…'
  return count ? `${count} ${count === 1 ? 'instruction' : 'instructions'}` : 'None yet'
}

export function StandingSection({ api, agentId, owner, number }: StandingSectionProps) {
  const client = useMemo(() => standingApi(api), [api])
  const list = useQuery({
    queryKey: standingKeys(agentId),
    queryFn: () => client.list(agentId),
  })
  return (
    <BuilderSection
      number={number}
      title="Your standing instructions"
      summary={standingSummary(list.data?.data.length, list.isError)}
      defaultOpen={false}
    >
      <StandingInstructions
        api={client}
        agentId={agentId}
        inPanel
        canShare={owner}
        intro={
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            What this agent does for you every time. Only you can see your own; the agent follows
            them in your chats and runs.
          </p>
        }
      />
    </BuilderSection>
  )
}
