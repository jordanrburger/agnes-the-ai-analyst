import { retryWhileServerIsAway } from '../../api/queryClient'
import { readBootstrap } from '../../bootstrap'
import { Button, ButtonInline } from '@keboola/design'
import { Link2Icon } from '@keboola/design/icons'
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  AppLink,
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  ChatFold,
  LogoOrMonogram,
  Note,
  PairNode,
  PairStage,
  SkeletonBlock,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useAgentConversationHost } from '../agent-conversation/host'
import { sameOriginParent } from '../chat/railBridge'
import { connectionCardKey, type ChatConnectionsClient, type ConnectionCard } from './api'
import { cardHintFor, rememberCardHint } from '../agents-list/revealHints'
import { cardDetail, cardState, cardTitle, dismissedState, oauthHint } from './copy'
import { dismissedKindOf, forgetCardDismissed, rememberCardDismissed } from './dismissedCards'
import { returnParams } from './returnParams'
import { markSignInStarted } from './signInReturn'

const FAILED = 'That didn’t work. Try again.'

const SIGN_IN_FAILED = 'Sign-in didn’t finish. Try again.'

const returnedConnected = (sourceId: string | null | undefined): boolean =>
  Boolean(sourceId) && returnParams().get('connected') === sourceId

const justConnected = (sourceId: string | null | undefined): boolean =>
  returnedConnected(sourceId) && returnParams().get('attached') === '1'

const signInFailed = (sourceId: string | null | undefined): boolean =>
  Boolean(sourceId) &&
  returnParams().get('connect_source') === sourceId &&
  returnParams().has('connect_error')

const openConnect = (href: string) => (sameOriginParent() ?? window).location.assign(href)

const viewerIsAdmin = (): boolean => {
  try {
    return readBootstrap().user.is_admin
  } catch {
    return false
  }
}

const adminModePaused = (): boolean => {
  try {
    return readBootstrap().nav?.user.admin_paused === true
  } catch {
    return false
  }
}

const cardRef = (card: ConnectionCard) => card.source_id ?? `service:${card.name}`

const rememberedCard = (card: ConnectionCard): ConnectionCard | null => {
  if (!card.source_id) return null
  const hint = cardHintFor(card.session_id, card.source_id)
  if (!hint || (hint.paused ?? false) !== adminModePaused()) return null
  return {
    ...card,
    kind: hint.kind,
    source_id: hint.source_id,
    href: hint.href,
    oauth_setup_href: hint.oauth_setup_href,
    admin: hint.admin,
    attach: hint.attach,
    owner: hint.owner,
    redirect: hint.redirect,
  } as ConnectionCard
}

const rememberLive = (card: ConnectionCard, live: ConnectionCard) => {
  if (!card.source_id) return
  rememberCardHint(card.session_id, card.source_id, {
    kind: live.kind,
    source_id: live.source_id ?? null,
    href: live.href ?? null,
    oauth_setup_href: live.oauth_setup_href ?? null,
    admin: live.admin ?? null,
    attach: live.attach ?? null,
    owner: live.owner ?? null,
    redirect: live.redirect ?? null,
    paused: adminModePaused(),
  })
}

const liveCardQuery = (card: ConnectionCard, client: ChatConnectionsClient) => ({
  queryKey: connectionCardKey(card.session_id, cardRef(card)),
  queryFn: () =>
    client
      .card(card.source_id ? { sourceId: card.source_id } : { service: card.name }, card.session_id)
      .then((live) => {
        rememberLive(card, live)
        return live
      }),
  initialData: rememberedCard(card) ?? card,
  initialDataUpdatedAt: 0,
  retry: retryWhileServerIsAway,
  refetchOnWindowFocus: 'always' as const,
})

export function useConnectionCardsLive(
  cards: readonly ConnectionCard[],
  client: ChatConnectionsClient,
): boolean {
  const states = useQueries({ queries: cards.map((card) => liveCardQuery(card, client)) })
  return states.every(
    (state, index) =>
      state.dataUpdatedAt > 0 ||
      state.isError ||
      state.failureCount > 0 ||
      rememberedCard(cards[index]!) !== null,
  )
}

export const ConnectionOfferCard = ({
  card,
  client,
  offerId,
}: {
  card: ConnectionCard
  client: ChatConnectionsClient
  offerId?: string
}) => {
  const queryClient = useQueryClient()
  const host = useAgentConversationHost()
  const query = liveCardQuery(card, client)
  const key = query.queryKey
  const live = useQuery(query)
  const current = live.data
  const known = live.dataUpdatedAt > 0 || rememberedCard(card) !== null
  const browserDecides =
    !known &&
    !live.isError &&
    live.failureCount === 0 &&
    ((card.kind === 'request_access' && !card.admin && viewerIsAdmin()) ||
      (card.kind === 'setup_needed' && adminModePaused()))
  const sourceId = current.source_id ?? ''
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(() => (signInFailed(card.source_id) ? SIGN_IN_FAILED : ''))
  const [undoable, setUndoable] = useState(() => justConnected(card.source_id))
  const [dismissedKind, setDismissedKind] = useState<string | null>(() =>
    offerId ? dismissedKindOf(card.session_id, offerId) : null,
  )
  const [justDismissed, setJustDismissed] = useState(false)

  const liveHref = useRef(card.href ?? '')
  liveHref.current = current.href ?? liveHref.current
  const liveSourceId = useRef(card.source_id)
  liveSourceId.current = current.source_id ?? liveSourceId.current
  const startSignIn = () => {
    if (offerId) forgetCardDismissed(card.session_id, offerId)
    markSignInStarted(card.session_id, liveSourceId.current)
    openConnect(liveHref.current)
  }
  const retry = useRef<() => void>(startSignIn)
  const liveSource = current.source_id
  const refetch = live.refetch
  const agentId = card.agent_id ?? null
  const reread = useRef('')
  const settled = live.dataUpdatedAt > 0 && !live.isFetching
  useEffect(() => {
    if (!settled || !liveSource || reread.current === liveSource) return
    if (!returnedConnected(liveSource)) return
    reread.current = liveSource
    void refetch()
    host?.onConnectionsChanged(agentId)
  }, [settled, liveSource, refetch, host, agentId])
  useEffect(() => {
    if (!liveSource || liveSource === card.source_id) return
    if (justConnected(liveSource)) setUndoable(true)
    if (signInFailed(liveSource)) setError(SIGN_IN_FAILED)
  }, [liveSource, card.source_id])
  const liveKind = live.dataUpdatedAt > 0 ? current.kind : null
  useEffect(() => {
    if (!offerId || dismissedKind === null || liveKind === null || liveKind === dismissedKind)
      return
    forgetCardDismissed(card.session_id, offerId)
    setDismissedKind(null)
  }, [offerId, dismissedKind, liveKind, card.session_id])

  const run = (
    work: () => Promise<ConnectionCard | null>,
    afterwards?: (next: ConnectionCard) => void,
  ) => {
    retry.current = () => run(work, afterwards)
    setBusy(true)
    setError('')
    work().then(
      (next) => {
        setBusy(false)
        if (next) {
          rememberLive(card, next)
          queryClient.setQueryData(key, next)
          afterwards?.(next)
        } else void live.refetch()
      },
      () => {
        setBusy(false)
        setError(FAILED)
      },
    )
  }

  const attach = () =>
    run(
      () => client.attach(sourceId, card.session_id),
      () => {
        setUndoable(true)
        host?.onConnectionsChanged(card.agent_id ?? null)
      },
    )
  const undo = () =>
    run(async () => {
      await client.detach(sourceId, card.session_id)
      setUndoable(false)
      host?.onConnectionsChanged(card.agent_id ?? null)
      return null
    })
  const ask = () =>
    run(async () => {
      await client.requestAccess(sourceId, card.session_id)
      return null
    })
  const allowSelf = () =>
    run(async () => {
      const request = await client.requestAccess(sourceId, card.session_id)
      await client.approveAccess(request.id)
      return null
    })

  const action =
    current.kind === 'connect' && current.href && current.redirect ? (
      <Button variant="primary" size="small" disabled={busy} onClick={startSignIn}>
        Connect {current.name}
      </Button>
    ) : current.kind === 'connect' && current.href ? (
      <AppLink href={current.href} external className="tw:text-sm">
        Add your token
      </AppLink>
    ) : current.kind === 'attach' ? (
      <Button variant="secondary" size="small" disabled={busy} onClick={attach}>
        Use in {current.agent_name ?? 'this agent'}
      </Button>
    ) : current.kind === 'ready' && undoable ? (
      <ButtonInline color="link" disabled={busy} onClick={undo}>
        Undo
      </ButtonInline>
    ) : current.kind === 'setup_needed' && current.href ? (
      <AppLink href={current.href} external className="tw:text-sm">
        {current.admin ? `Open ${current.name} in MCP sources` : 'Resume admin mode'}
      </AppLink>
    ) : current.kind === 'request_access' && current.admin ? (
      <Button variant="secondary" size="small" disabled={busy} onClick={allowSelf}>
        Give me access
      </Button>
    ) : current.kind === 'request_access' ? (
      <Button variant="secondary" size="small" disabled={busy} onClick={ask}>
        Ask an admin for access
      </Button>
    ) : current.kind === 'not_registered' && current.admin && current.href ? (
      <AppLink href={current.href} external className="tw:text-sm">
        Open MCP sources
      </AppLink>
    ) : null

  const logo = (
    <LogoOrMonogram
      name={current.name}
      src={current.logo}
      seed={current.source_id ?? current.name}
      size={28}
    />
  )
  if (browserDecides)
    return (
      <ChatCard label={`Connection: ${current.name}`}>
        <SkeletonBlock label={`Checking ${current.name}`} lines={3} />
      </ChatCard>
    )
  const dismissed = dismissedKind === current.kind
  const dismiss = () => {
    if (!offerId) return
    setError('')
    rememberCardDismissed(card.session_id, offerId, current.kind)
    setDismissedKind(current.kind)
    setJustDismissed(true)
  }
  const folded = current.kind === 'ready' ? known : dismissed
  const onDismiss = !offerId || current.kind === 'ready' || folded ? undefined : dismiss
  const cardView = (
    <ChatCard label={`Connection: ${current.name}`}>
      {current.agent_id ? (
        <>
          <ChatCardHead
            title={
              current.kind === 'connect'
                ? `${current.agent_name ?? 'This agent'} needs ${current.name}`
                : cardTitle(current)
            }
            onDismiss={onDismiss}
            dismissLabel={`Dismiss ${current.name}`}
          />
          <PairStage
            left={
              <PairNode
                mark={<AgentAvatar seed={current.agent_id} size={28} />}
                title={current.agent_name ?? 'This agent'}
              />
            }
            link={<Link2Icon />}
            right={<PairNode end mark={logo} title={current.name} sub={cardState(current)} />}
          />
        </>
      ) : (
        <ChatCardHead
          mark={logo}
          title={cardTitle(current)}
          sub={cardState(current)}
          onDismiss={onDismiss}
          dismissLabel={`Dismiss ${current.name}`}
        />
      )}
      <ChatCardActions note={cardDetail(current)}>{action}</ChatCardActions>
      {current.kind === 'connect' && current.oauth_setup_href && known && (
        <Note
          tone="neutral"
          actions={[{ label: 'Set up sign-in', href: current.oauth_setup_href, external: true }]}
        >
          {oauthHint(current)}
        </Note>
      )}
      {error && (
        <Note
          tone="neutral"
          icon="danger"
          actions={[{ label: 'Retry', onClick: () => retry.current() }]}
        >
          {error}
        </Note>
      )}
    </ChatCard>
  )
  if (!folded) return cardView
  return (
    <ChatFold
      focusOnMount={justDismissed}
      summary={
        <>
          <LogoOrMonogram
            name={current.name}
            src={current.logo}
            seed={current.source_id ?? current.name}
            size={18}
          />
          <span>
            {current.kind !== 'ready'
              ? `${current.name}: ${dismissedState(current)}`
              : current.agent_id
                ? `${current.agent_name ?? 'This agent'}: ${cardTitle(current)}`
                : cardTitle(current)}
          </span>
        </>
      }
    >
      {cardView}
    </ChatFold>
  )
}
