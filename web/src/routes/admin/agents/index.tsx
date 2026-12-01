import { AppLink } from '../../../patterns/AppLink'
import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { sectionTabsFor } from '../../../bootstrap'
import { toast } from '../../../patterns/toast'
import {
  ConfirmAction,
  IndexPage,
  IndexSection,
  Note,
  SectionTabs,
  StateView,
  type FacetSelection,
} from '../../../patterns'
import { adminAgentsApi } from '../../../features/admin-agents/api'
import { withRequestCount } from '../../../features/agent-sharing/api'
import { useWaitingRequestCount } from '../../../features/agent-sharing/TemplateShareRequests'
import { AgentPanel } from '../../../features/admin-agents/AgentPanel'
import { TransferDialog } from '../../../features/admin-agents/TransferDialog'
import type { OwnerChoice } from '../../../features/owner-picker/OwnerPicker'
import {
  agentColumns,
  AGENT_FACETS,
  AGENT_ACTIONS_COLUMN,
  agentRowActions,
  agentName,
  agentRowClassName,
  headCount,
  LEAVER_FACET_KEY,
  LEAVER_FACET_VALUE,
  leaverText,
  agentSearchText,
  PENDING_UNREADABLE_TEXT,
  WAITING_FACET_KEY,
  WAITING_FACET_VALUE,
} from '../../../features/admin-agents/columns'
import type { AdminAgentRow } from '../../../features/admin-agents/types'
import { pluralWord, pluralize } from '../../../patterns/pluralize'
import { humanError } from '../../../api/errorMessages'
import { useUrlSearchTerm } from '../../../patterns/listState'
import { searchFlag } from '../../../searchParams'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

const SUBTITLE =
  "Every agent on this instance: what people built, then the platform's own. An agent works within its owner's access, plus anything an admin granted it directly, so this is where to see what a person's agents reach, who can use them, and what to do when that person leaves."

const QUERY_KEY = ['admin-agents'] as const
const LEAVERS_ONLY: FacetSelection = { [LEAVER_FACET_KEY]: [LEAVER_FACET_VALUE] }
const WAITING_ONLY: FacetSelection = { [WAITING_FACET_KEY]: [WAITING_FACET_VALUE] }

function validateSearch(raw: Record<string, unknown>): { owner?: 'left'; pending?: 1 } {
  const search: { owner?: 'left'; pending?: 1 } = {}
  if (raw.owner === 'left') search.owner = 'left'
  if (searchFlag(raw.pending)) search.pending = 1
  return search
}

// One URL flag drives one facet: set it and the facet is applied, drop it and
// the facet goes, every other choice stays.
function withFlag(
  current: FacetSelection,
  key: string,
  only: FacetSelection,
  on: boolean,
): FacetSelection {
  const value = only[key] ?? []
  const selected = value.every((v) => current[key]?.includes(v))
  if (on === selected) return current
  if (on) return { ...current, ...only }
  return Object.fromEntries(Object.entries(current).filter(([k]) => k !== key))
}

export const Route = createFileRoute('/admin/agents/')({
  validateSearch,
  component: AdminAgentsRoute,
})

type Pending = { kind: 'revoke' | 'delete'; row: AdminAgentRow }

function tokenPhrase(n: number): string {
  return `${n} live agent ${pluralWord(n, 'token')}`
}

function confirmCopy(p: Pending) {
  const live = p.row.live_tokens
  if (p.kind === 'revoke') {
    return {
      title: `Revoke the tokens of “${p.row.name}”?`,
      body: `${tokenPhrase(live)} will stop working immediately. The agent itself stays, and its owner can mint new ones.`,
      confirmLabel: 'Revoke tokens',
    }
  }
  const tokens = live
    ? `, its ${live} live ${pluralWord(live, 'token')} ${pluralWord(live, 'stops', 'stop')} working`
    : ''
  return {
    title: `Delete “${p.row.name}”?`,
    body: `The agent is removed from its owner's list${tokens}, and every group that could use it loses it. Its chats stay in the archive.`,
    confirmLabel: 'Delete agent',
  }
}

function AdminAgentsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminAgentsApi(api), [api])
  const queryClient = useQueryClient()
  const brand = brandNames(bootstrap.instance).short
  const { owner, pending: pendingOnly } = useValidatedSearch(Route)
  const { hash } = useLocation()
  const targetId = hash.startsWith('agent-') ? hash.slice('agent-'.length) : ''
  const { term, setTerm } = useUrlSearchTerm()
  const [selection, setSelection] = useState<FacetSelection>({
    ...(owner === 'left' ? LEAVERS_ONLY : {}),
    ...(pendingOnly ? WAITING_ONLY : {}),
  })
  const [openId, setOpenId] = useState<string | null>(null)
  const [pending, setPending] = useState<Pending | null>(null)
  const [transferring, setTransferring] = useState<AdminAgentRow | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = (id: string) => setWriting((current) => [...current, id])
  const endWrite = (id: string) => setWriting((current) => current.filter((x) => x !== id))

  const q = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })
  const requestCount = useWaitingRequestCount(client, api)
  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  useEffect(() => {
    setSelection((current) => withFlag(current, LEAVER_FACET_KEY, LEAVERS_ONLY, owner === 'left'))
  }, [owner])

  useEffect(() => {
    setSelection((current) => withFlag(current, WAITING_FACET_KEY, WAITING_ONLY, !!pendingOnly))
  }, [pendingOnly])

  const openRow = openId ? (q.data?.rows.find((r) => r.id === openId) ?? null) : null
  const history = useQuery({
    queryKey: [...QUERY_KEY, 'history', openId],
    queryFn: () => client.history(openId ?? ''),
    enabled: openRow !== null,
  })

  useEffect(() => {
    if (!targetId || !q.data) return
    document.querySelector('.is-target')?.scrollIntoView?.({ block: 'center' })
  }, [targetId, q.data])

  // The deep link (#agent-<id>) opens that agent's drawer, once, when the row exists.
  const [deepLinked, setDeepLinked] = useState('')
  useEffect(() => {
    if (!targetId || deepLinked === targetId || !q.data) return
    setDeepLinked(targetId)
    if (q.data.rows.some((r) => r.id === targetId)) setOpenId(targetId)
    else toast("We couldn't open that agent. It may have been deleted.", 'warning')
  }, [targetId, deepLinked, q.data])

  const settle = (row: AdminAgentRow) => {
    endWrite(row.id)
    setPending((current) => (current?.row.id === row.id ? null : current))
  }

  const revoke = useMutation({
    onMutate: (row: AdminAgentRow) => beginWrite(row.id),
    onSettled: (_result, _error, row: AdminAgentRow) => settle(row),
    mutationFn: (row: AdminAgentRow) => client.revokeTokens(row.id),
    onSuccess: (result, row: AdminAgentRow) => {
      toast(`Revoked ${pluralize(result.revoked, 'token')} of “${row.name}”.`, 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Could not revoke the tokens: ' + humanError(e), 'error'),
  })

  const transfer = useMutation({
    onMutate: ({ row }: { row: AdminAgentRow; owner: OwnerChoice }) => beginWrite(row.id),
    onSettled: (_result, _error, { row }) => {
      endWrite(row.id)
      setTransferring((current) => (current?.id === row.id ? null : current))
    },
    mutationFn: ({ row, owner }: { row: AdminAgentRow; owner: OwnerChoice }) =>
      client.transfer(row.id, owner.id),
    onSuccess: (result, { row, owner }) => {
      const moved = result.slug !== row.slug ? ` Its address is now ${result.slug}.` : ''
      toast(`“${agentName(row, brand)}” now belongs to ${owner.label}.${moved}`, 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Could not transfer the agent: ' + humanError(e), 'error'),
  })

  const remove = useMutation({
    onMutate: (row: AdminAgentRow) => beginWrite(row.id),
    onSettled: (_result, _error, row: AdminAgentRow) => settle(row),
    mutationFn: (row: AdminAgentRow) => client.remove(row.id),
    onSuccess: (_result, row: AdminAgentRow) => {
      toast(`Deleted “${row.name}”.`, 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Could not delete the agent: ' + humanError(e), 'error'),
  })

  const inventory = q.data
  const copy = pending ? confirmCopy(pending) : null
  const confirm = () => {
    if (!pending) return
    if (pending.kind === 'revoke') revoke.mutate(pending.row)
    else remove.mutate(pending.row)
  }

  return (
    <IndexPage
      header={{ eyebrow: 'Content', title: 'Agents', subtitle: SUBTITLE }}
      tabs={
        <SectionTabs
          items={withRequestCount(sectionTabsFor(bootstrap, '/admin/agents'), requestCount)}
        />
      }
      notice={
        inventory && (
          <>
            {inventory.pending_total === null && (
              <Note tone="warn" id="adm-ag-pending-unreadable">
                {PENDING_UNREADABLE_TEXT}
              </Note>
            )}
            {inventory.leaver_count > 0 && (
              <Note
                tone="warn"
                id="adm-ag-leavers"
                action={{
                  label: 'Show only these',
                  href: '/admin/agents?owner=left',
                }}
              >
                {leaverText(inventory.leaver_count, inventory.leaver_tokens)}
              </Note>
            )}
          </>
        )
      }
      intro={
        <p className="apg-sec-desc">
          An agent reaches what its owner can, narrowed to what the owner attached, plus anything an
          admin granted it directly. Someone it's shared with gets answers with their own access,
          limited to the agent's. Change who can use an agent on{' '}
          <AppLink href="/admin/access">Access</AppLink>; the agent itself is edited by its owner on
          their own Agents page.
        </p>
      }
      sections={
        <IndexSection
          title="On this instance"
          meta={headCount(inventory?.total ?? 0, inventory?.owners ?? 0)}
          query={{
            data: inventory?.rows,
            isPending: q.isPending,
            isError: q.isError,
            error: q.error,
          }}
          toolbarLabel="Search and filter agents"
          search={{
            label: 'Search agents',
            placeholder: 'Search agents, owners…',
            value: term,
            onChange: setTerm,
            searchText: (row) => agentSearchText(row, brand),
          }}
          facets={{
            label: 'Filter agents',
            list: AGENT_FACETS,
            selection,
            onChange: setSelection,
          }}
          count={{ noun: 'agent' }}
          empty={
            <StateView
              state="empty"
              message={
                <>
                  <strong>No agents yet</strong> — nobody has built one. Each person's first web
                  chat seeds their default agent, which will appear here.
                </>
              }
            />
          }
          nothingFound="No agents match these filters."
          body={{
            columns: agentColumns({
              onOpen: (row) => setOpenId(row.id),
              brand,
            }),
            rowKey: (r) => r.id,
            rowClassName: (r) => agentRowClassName(r, targetId),
            rowActions: (r) =>
              agentRowActions(r, {
                onRevoke: (row) => setPending({ kind: 'revoke', row }),
                onTransfer: (row) => setTransferring(row),
                onDelete: (row) => setPending({ kind: 'delete', row }),
                busy: (row) => writing.includes(row.id),
                brand,
              }),
            pinnedActions: true,
            actionsColumn: AGENT_ACTIONS_COLUMN,
            messages: {
              loading: 'Loading agents…',
              empty: '',
              failed: q.error ? 'Failed to load: ' + q.error.message : undefined,
            },
          }}
        />
      }
    >
      <ConfirmAction
        open={pending !== null}
        title={copy?.title ?? ''}
        body={copy?.body}
        confirmLabel={copy?.confirmLabel ?? ''}
        busy={pending !== null && writing.includes(pending.row.id)}
        onCancel={() => setPending(null)}
        onConfirm={confirm}
      />
      <TransferDialog
        api={api}
        row={transferring}
        agentName={transferring ? agentName(transferring, brand) : ''}
        busy={transferring !== null && writing.includes(transferring.id)}
        onCancel={() => setTransferring(null)}
        onConfirm={(row, owner) => transfer.mutate({ row, owner })}
      />
      <AgentPanel
        row={openRow}
        brand={brand}
        history={history}
        viewerId={bootstrap.user.id}
        onClose={() => setOpenId(null)}
      />
    </IndexPage>
  )
}
