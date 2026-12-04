import { Button, ButtonInline } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { AppLink } from '../../patterns'
import { SidePanel } from '../../patterns/SidePanel'
import { TellSomeone } from '../dashboard/TellSomeone'
import { chaseMessage, ownerOf, useAppProgress } from '../dashboard/useAppProgress'
import { DismissForm } from '../notifications/panels/AgentFlagPanel'
import { FlagAgentMark } from '../notifications/panels/FlagAgentMark'
import { FlagTag } from '../notifications/panels/FlagTag'
import {
  askHref,
  firstSentence,
  flagPageOn,
  flagSeverity,
  type AgentFlag,
} from '../notifications/panels/agentFlagModel'
import {
  AGENT_FLAG_QUERY_KEY,
  OPEN_AGENT_FLAGS_QUERY_KEY,
  useAgentFlag,
} from '../notifications/panels/useAgentFlag'

/**
 * Why you're on this app page when a flag brought you here, and what you can do about it right
 * here: the agent's reason, Ask about this, Chase the owner of a blocker, or Dismiss a finding
 * with a reason (Undo after). A decision on a whole report is made on the page itself, which is
 * where you are, so the bar only explains it.
 */
export function FlagBar({
  api,
  flagId,
  slug,
  tab,
  defaultTab = null,
  onClose,
  onDismissed,
}: {
  api: ApiClient
  flagId: string
  /** The app and page on screen: the bar shows only where the flag points. */
  slug: string
  tab: string | null
  /** The page an app link without a tab opens. */
  defaultTab?: string | null
  onClose: () => void
  /** Once dismissed, the figure it points at is no longer flagged: the page drops its mark. */
  onDismissed?: () => void
}) {
  const queryClient = useQueryClient()
  // Decided in the app (which holds focus in its frame), the flag closes without a window focus
  // event, so look again every half minute while the bar is up.
  const flag = useAgentFlag(api, flagId, { refetchInterval: 30_000 }).data
  const page = flag ? flagPageOn(flag, slug, tab, defaultTab, tab === null) : null
  // Only a flag about a whole report (no statement line) has an owner in the app's progress.
  const progress = useAppProgress(
    api,
    page?.slug,
    flag && !flag.line ? flag.report : null,
    flag?.period,
  ).data
  const owner = ownerOf(progress, flag?.entity)
  const [mode, setMode] = useState<'idle' | 'dismissing' | 'chasing'>('idle')
  const [more, setMore] = useState(false)
  const [dismissed, setDismissed] = useState<string | null>(null)
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: AGENT_FLAG_QUERY_KEY(flagId) }),
      queryClient.invalidateQueries({ queryKey: OPEN_AGENT_FLAGS_QUERY_KEY }),
      queryClient.invalidateQueries({ queryKey: ['notifications'] }),
    ])
  const dismiss = useMutation({
    // The bar itself turns into the confirmation, with Undo.
    meta: { success: { inPlace: true } },
    mutationFn: (reason: string) =>
      unwrap(
        api.POST('/api/v1/agent-flags/{flag_id}/dismiss', {
          params: { path: { flag_id: flagId } },
          body: { reason },
        }),
      ),
    onSuccess: async (_done, reason) => {
      setMode('idle')
      setDismissed(reason)
      onDismissed?.()
      await refresh()
    },
  })
  const undo = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/agent-flags/{flag_id}/undo-dismiss', {
          params: { path: { flag_id: flagId } },
        }),
      ),
    onSuccess: async () => {
      setDismissed(null)
      await refresh()
    },
  })

  // Dismissed here just now, or by you earlier (opened from an old link): say so, and offer it back.
  const yours = flag?.state === 'resolved' && flag.dismissed_by_you ? (flag.resolution ?? '') : null
  const done = dismissed ?? yours
  if (done !== null && flag)
    return (
      <section className="flag-bar" data-tone="done" aria-label="Flag dismissed" role="status">
        <p className="flag-bar__why tw:flex-1">
          <strong>{flag.title}</strong>
          {` · Dismissed${done ? `: ${done}` : ''}. The agent sees your reason.`}
        </p>
        <span className="flag-bar__actions">
          <Button
            size="small"
            variant="secondary"
            onClick={() => undo.mutate()}
            disabled={undo.isPending}
          >
            {dismissed !== null ? 'Undo' : 'Reopen'}
          </Button>
          <Button size="icon-sm" variant="invisible" aria-label="Close" onClick={onClose}>
            <X aria-hidden size={16} />
          </Button>
        </span>
      </section>
    )
  if (
    !flag ||
    flag.state !== 'open' ||
    !page ||
    page.slug !== slug ||
    (tab !== null && (page.tab ?? defaultTab) !== tab)
  )
    return null
  const severity = flagSeverity(flag)
  const ask = askHref(flag, page.href)
  const company = flag.entity_label ?? flag.entity
  const canDismiss = !flag.blocks_close && severity !== 'decide'
  const chase = flag.blocks_close && owner ? owner : null
  const reason = flag.body ?? ''
  const short = firstSentence(reason, 400)
  return (
    <section
      className="flag-bar"
      data-tone={severity ?? 'finding'}
      aria-label={`Flag: ${flag.title}`}
    >
      <FlagAgentMark agent={flag.agent} />
      <div className="flag-bar__text">
        <p className="flag-bar__title">
          {severity ? <FlagTag severity={severity} /> : null}
          <span>{company ? `${company} · ${flag.title}` : flag.title}</span>
        </p>
        <p className="flag-bar__why">
          {more ? reason : short}
          {reason.length > short.length ? (
            <>
              {' '}
              <ButtonInline onClick={() => setMore(!more)}>{more ? 'Less' : 'More'}</ButtonInline>
            </>
          ) : null}
          <span className="flag-bar__by">{` · ${flag.agent.name}`}</span>
        </p>
        {severity === 'decide' ? (
          <p className="flag-bar__hint">
            Decide it on this page. The flag clears once the agent sees it decided.
          </p>
        ) : null}
        {mode === 'dismissing' ? (
          <div className="flag-bar__form">
            <DismissForm
              busy={dismiss.isPending}
              onDismiss={(text) => dismiss.mutate(text)}
              onCancel={() => setMode('idle')}
            />
          </div>
        ) : null}
      </div>
      <span className="flag-bar__actions">
        {chase ? (
          <Button size="small" variant="primary" onClick={() => setMode('chasing')}>
            {`Chase ${chase.name.split(' ')[0] ?? chase.name}`}
          </Button>
        ) : null}
        {ask ? (
          <Button asChild size="small" variant="secondary">
            <AppLink href={ask}>Ask about this</AppLink>
          </Button>
        ) : null}
        {canDismiss && mode !== 'dismissing' ? (
          <Button size="small" variant="invisible" onClick={() => setMode('dismissing')}>
            Dismiss…
          </Button>
        ) : null}
        <Button size="icon-sm" variant="invisible" aria-label="Close" onClick={onClose}>
          <X aria-hidden size={16} />
        </Button>
      </span>
      <ChasePanel
        flag={flag}
        owner={mode === 'chasing' ? chase : null}
        onClose={() => setMode('idle')}
      />
    </section>
  )
}

function ChasePanel({
  flag,
  owner,
  onClose,
}: {
  flag: AgentFlag
  owner: { name: string; email?: string | null } | null
  onClose: () => void
}) {
  return (
    <SidePanel
      open={!!owner}
      onOpenChange={(next) => !next && onClose()}
      title={owner ? `Chase ${owner.name}` : ''}
      subtitle={`${flag.entity_label ?? flag.entity ?? ''} · ${flag.title}`}
    >
      {owner ? (
        <div className="tw:pt-4">
          <TellSomeone
            name={flag.title}
            to={owner.email ?? owner.name}
            whoHint="Their email or Slack name"
            message={chaseMessage(
              { name: owner.name, email: owner.email ?? null },
              flag.entity_label ?? flag.entity ?? 'This company',
              flag.title,
              firstSentence(flag.body, 400),
            )}
            about={`agent flag ${flag.id}`}
            onCancel={onClose}
          />
        </div>
      ) : null}
    </SidePanel>
  )
}
