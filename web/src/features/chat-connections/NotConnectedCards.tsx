import { useQuery } from '@tanstack/react-query'
import { Button } from '@keboola/design'
import { ChatCard, ChatCardHead } from '../../patterns'
import { McpIcon } from '../mcp-sources/McpIcon'
import type { ToolPart } from '../chat/model'
import { notConnectedTarget, type ConnectTarget } from '../chat/toolText'
import { connectionCardKey, type ChatConnectionsClient } from './api'
import { ConnectionOfferCard } from './ConnectionOfferCard'
import { markSignInStarted } from './signInReturn'
import { useBrand } from '../../brand'

const signInHref = (sourceId: string, sessionId: string) =>
  `/api/mcp/sources/${encodeURIComponent(sourceId)}/oauth/authorize?origin=chat&session=${encodeURIComponent(sessionId)}`

const logoSlug = (target: ConnectTarget) =>
  target.sourceId.includes('.')
    ? target.label.toLowerCase().replace(/[^a-z0-9]+/g, '-')
    : target.sourceId

const Fallback = ({ target, sessionId }: { target: ConnectTarget; sessionId?: string }) => {
  const brand = useBrand()
  return (
    <ChatCard label={`Connection: ${target.label}`}>
      <ChatCardHead
        mark={<McpIcon slug={logoSlug(target)} name={target.label} size={32} />}
        title={`Connect ${target.label} to continue`}
        sub={`${brand.full} needs your ${target.label} account for this step.`}
        status={
          <Button
            variant="primary"
            size="small"
            onClick={() => {
              markSignInStarted(sessionId, target.sourceId)
              window.location.assign(
                sessionId ? signInHref(target.sourceId, sessionId) : target.href,
              )
            }}
          >
            Connect
          </Button>
        }
      />
    </ChatCard>
  )
}

const NotConnectedCard = ({
  target,
  sessionId,
  client,
  offerId,
}: {
  target: ConnectTarget
  sessionId: string
  client: ChatConnectionsClient
  offerId: string
}) => {
  const card = useQuery({
    queryKey: connectionCardKey(sessionId, target.sourceId),
    queryFn: () => client.card({ sourceId: target.sourceId }, sessionId),
    retry: false,
    staleTime: 30_000,
  })
  if (card.isError) return <Fallback target={target} sessionId={sessionId} />
  if (!card.data) return null
  return <ConnectionOfferCard card={card.data} client={client} offerId={offerId} />
}

export const connectTargetsOf = (parts: readonly ToolPart[]): ConnectTarget[] =>
  parts
    .map((part) => notConnectedTarget(part.result))
    .filter(
      (target, at, all): target is ConnectTarget =>
        target !== null && all.findIndex((other) => other?.sourceId === target.sourceId) === at,
    )

const offerIdOf = (parts: readonly ToolPart[], target: ConnectTarget): string => {
  const part = parts.find((each) => notConnectedTarget(each.result)?.sourceId === target.sourceId)
  return `${part?.tool_use_id ?? ''}|${target.sourceId}`
}

export const NotConnectedCards = ({
  parts,
  sessionId,
  client,
}: {
  parts: readonly ToolPart[]
  sessionId: string | undefined
  client: ChatConnectionsClient | undefined
}) => (
  <>
    {connectTargetsOf(parts).map((target) =>
      client && sessionId ? (
        <NotConnectedCard
          key={target.sourceId}
          target={target}
          sessionId={sessionId}
          client={client}
          offerId={offerIdOf(parts, target)}
        />
      ) : (
        <Fallback key={target.sourceId} target={target} sessionId={sessionId} />
      ),
    )}
  </>
)
