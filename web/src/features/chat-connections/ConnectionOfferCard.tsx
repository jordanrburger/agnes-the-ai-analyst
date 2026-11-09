import { Button, ButtonInline, Card } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { AppLink, LogoOrMonogram, Note } from '../../patterns'
import { sameOriginParent } from '../chat/railBridge'
import { connectionCardKey, type ChatConnectionsClient, type ConnectionCard } from './api'
import { cardDetail, cardTitle } from './copy'
import { tellConnectionsChanged } from './parentBridge'
import { returnParams } from './returnParams'

const FAILED = 'That didn’t work. Try again.'

const SIGN_IN_FAILED = 'Sign-in didn’t finish. Try again.'

const justConnected = (sourceId: string | null | undefined): boolean =>
  Boolean(sourceId) &&
  returnParams().get('connected') === sourceId &&
  returnParams().get('attached') === '1'

const signInFailed = (sourceId: string | null | undefined): boolean =>
  Boolean(sourceId) &&
  returnParams().get('connect_source') === sourceId &&
  returnParams().has('connect_error')

const openConnect = (href: string) => (sameOriginParent() ?? window).location.assign(href)

export const ConnectionOfferCard = ({
  card,
  client,
}: {
  card: ConnectionCard
  client: ChatConnectionsClient
}) => {
  const queryClient = useQueryClient()
  const target = card.source_id ? { sourceId: card.source_id } : { service: card.name }
  const key = connectionCardKey(card.session_id, card.source_id ?? `service:${card.name}`)
  const live = useQuery({
    queryKey: key,
    queryFn: () => client.card(target, card.session_id),
    initialData: card,
    initialDataUpdatedAt: 0,
    retry: false,
  })
  const current = live.data
  const sourceId = current.source_id ?? ''
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(() => (signInFailed(card.source_id) ? SIGN_IN_FAILED : ''))
  const [undoable, setUndoable] = useState(() => justConnected(card.source_id))

  const liveHref = useRef(card.href ?? '')
  liveHref.current = current.href ?? liveHref.current
  const retry = useRef<() => void>(() => openConnect(liveHref.current))
  const liveSource = current.source_id
  useEffect(() => {
    if (!liveSource || liveSource === card.source_id) return
    if (justConnected(liveSource)) setUndoable(true)
    if (signInFailed(liveSource)) setError(SIGN_IN_FAILED)
  }, [liveSource, card.source_id])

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
        tellConnectionsChanged(card.agent_id)
      },
    )
  const undo = () =>
    run(async () => {
      await client.detach(sourceId, card.session_id)
      setUndoable(false)
      tellConnectionsChanged(card.agent_id)
      return null
    })
  const ask = () =>
    run(async () => {
      await client.requestAccess(sourceId, card.session_id)
      return null
    })

  const action =
    current.kind === 'connect' && current.href && current.redirect ? (
      <Button size="small" disabled={busy} onClick={() => openConnect(current.href ?? '')}>
        Connect {current.name}
      </Button>
    ) : current.kind === 'connect' && current.href ? (
      <AppLink href={current.href} external className="tw:text-sm">
        Add your token
      </AppLink>
    ) : current.kind === 'attach' ? (
      <Button size="small" disabled={busy} onClick={attach}>
        Use in {current.agent_name ?? 'this agent'}
      </Button>
    ) : current.kind === 'ready' && undoable ? (
      <ButtonInline color="link" disabled={busy} onClick={undo}>
        Undo
      </ButtonInline>
    ) : current.kind === 'request_access' ? (
      <Button size="small" disabled={busy} onClick={ask}>
        Ask an admin for access
      </Button>
    ) : current.kind === 'not_registered' && current.admin && current.href ? (
      <AppLink href={current.href} external className="tw:text-sm">
        Open MCP sources
      </AppLink>
    ) : null

  return (
    <section aria-label={`Connection: ${current.name}`} className="tw:flex tw:flex-col tw:gap-2">
      <Card
        bordered
        padding="small"
        className="tw:flex-row tw:flex-wrap tw:items-center tw:justify-between tw:gap-3"
      >
        <div className="tw:flex tw:min-w-0 tw:items-center tw:gap-3">
          <LogoOrMonogram
            name={current.name}
            src={current.logo}
            seed={current.source_id ?? current.name}
            size={28}
          />
          <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
            <span className="tw:text-sm tw:font-medium tw:wrap-anywhere">{cardTitle(current)}</span>
            <span className="tw:text-sm tw:text-muted-foreground">{cardDetail(current)}</span>
          </div>
        </div>
        {action && <div className="tw:flex tw:items-center tw:gap-3">{action}</div>}
      </Card>
      {error && (
        <Note
          tone="neutral"
          icon="danger"
          actions={[{ label: 'Retry', onClick: () => retry.current() }]}
        >
          {error}
        </Note>
      )}
    </section>
  )
}
