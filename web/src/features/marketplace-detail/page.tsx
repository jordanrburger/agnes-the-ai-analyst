import { NativeSkillDistribution } from './NativeSkillDistribution'
import { NATIVE_SKILLS_QUERY } from './nativeSkills'
import { Button, FormGroup, Label, TooltipProvider } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError, rawDetail } from '../../api/errors'
import { detailBackFor, type Bootstrap } from '../../bootstrap'
import {
  AppLink,
  ConfirmAction,
  FactList,
  ListRow,
  LoadFailed,
  Note,
  StatusMark,
  Timestamp,
  type DetailPageProps,
  type DetailSection,
  type OverflowMenuItem,
} from '../../patterns'
import { AuthorTrust } from '../../patterns/ResourceMarks'
import { StateView } from '../../patterns/StateView'
import { flashToast, toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import { detailQueryKey, marketplaceDetailApi } from './api'
import { coverWidth, installBlockedReason, kindLabel } from './model'
import { quarantineNote, reviewPending } from './quarantine'
import { detailFacts, mainSections, telemetryFacts } from './sections'
import type { FleaViewer, MarketplaceDetail, MarketplaceTarget, MarketplaceView } from './types'
import { formatBytes } from '../../patterns/numberFormat'

const HINT_DISMISS_KEY = 'mp.stack-hint.dismissed.v1'
const UPDATE_COMMAND = '/update-agnes-plugins'

type Confirm =
  | { kind: 'archive' }
  | { kind: 'hard-delete' }
  | { kind: 'restore'; version: number }
  | { kind: 'request-changes' }

const FROM_BACK: Record<string, { href: string; label: string }> = {
  'admin-moderation': { href: '/admin/store', label: 'Moderation & Trust' },
  skills: { href: '/skills', label: 'Skill builder' },
}

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(HINT_DISMISS_KEY) === '1'
  } catch {
    return false
  }
}

function writeDismissed() {
  try {
    window.localStorage.setItem(HINT_DISMISS_KEY, '1')
  } catch {
    return
  }
}

function restoreError(error: unknown, versionNo: number): string {
  const detail = rawDetail(error)
  if (!detail || typeof detail !== 'object') return humanError(error)
  const d = detail as { code?: string; source_status?: string }
  switch (d.code) {
    case 'validation_failed':
      return `Restore blocked: today's validation rules reject the v${versionNo} bundle.`
    case 'security_blocked':
      return `Restore blocked: the security review found risky patterns in the v${versionNo} bundle.`
    case 'prior_version_pending':
      return 'A previous edit is still under review. Wait for the verdict before restoring.'
    case 'version_not_approved':
      return `Restore blocked: v${versionNo} was never approved (status: ${d.source_status ?? 'not approved'}). Pick a version that passed review.`
    case 'version_not_found':
      return 'That version is no longer on disk.'
    case 'already_current':
      return 'Already on that version.'
    default:
      return humanError(error)
  }
}

function ownerMenu(viewer: FleaViewer, onConfirm: (c: Confirm) => void): OverflowMenuItem[] {
  const id = encodeURIComponent(viewer.entity_id)
  const items: OverflowMenuItem[] = []
  if (viewer.edit_in_flight) items.push({ label: 'Edit (review in flight)', disabled: true })
  else if (viewer.type === 'skill' || viewer.type === 'agent') {
    items.push({ label: 'Edit', href: `/skills?edit=${id}` })
    items.push({ label: 'Edit listing', href: `/marketplace/flea/${id}/edit` })
  } else items.push({ label: 'Edit', href: `/marketplace/flea/${id}/edit` })
  items.push({ label: '', separator: true })
  const vis = viewer.visibility_status
  if (vis === 'approved' || viewer.own_private || viewer.owner_may_withdraw)
    items.push({ label: 'Archive', danger: true, onSelect: () => onConfirm({ kind: 'archive' }) })
  else if (vis === 'archived') items.push({ label: 'Archived', danger: true, disabled: true })
  else if (viewer.is_admin)
    items.push({ label: `Archive (not available while ${vis})`, danger: true, disabled: true })
  else if (vis === 'pending')
    items.push({ label: 'Delete (locked — under review)', danger: true, disabled: true })
  else items.push({ label: 'Delete (locked — quarantined)', danger: true, disabled: true })
  if (viewer.is_admin)
    items.push({
      label: 'Hard delete (admin only)',
      danger: true,
      onSelect: () => onConfirm({ kind: 'hard-delete' }),
    })
  return items
}

function versionsSection(viewer: FleaViewer, onRestore: (n: number) => void): DetailSection | null {
  if (!(viewer.is_owner || viewer.is_admin) || viewer.versions.length === 0) return null
  return {
    id: 'versions',
    title: 'Versions',
    frame: false,
    body: (
      <>
        {viewer.versions.map((v) => {
          const current = v.n === viewer.version_no
          const action = current ? undefined : v.restorable ? (
            <Button variant="secondary" size="small" onClick={() => onRestore(v.n)}>
              Restore
            </Button>
          ) : v.review_state === 'in_review' ? (
            <StatusMark tone="running" label="In review" />
          ) : v.review_state ? (
            <StatusMark
              tone="failed"
              label={v.review_state === 'blocked' ? 'Blocked' : 'Review errored'}
            />
          ) : undefined
          return (
            <ListRow
              key={v.n}
              interactive={false}
              title={`v${v.n}${current ? ' · current' : ''}`}
              sub={
                [v.hash?.slice(0, 12), v.size ? formatBytes(v.size) : null]
                  .filter(Boolean)
                  .join(' · ') || undefined
              }
              meta={v.created_at ? <Timestamp value={v.created_at} dateOnly /> : undefined}
              action={action}
            />
          )
        })}
      </>
    ),
  }
}

function publisherSection(
  viewer: FleaViewer,
  busy: boolean,
  onVerify: (state: 'verified' | 'none') => void,
  onRequestChanges: () => void,
  onRequestVerification: () => void,
): DetailSection {
  const org = viewer.publisher_kind === 'organization'
  const canVerify = !org && viewer.store_verification_enabled
  const note =
    canVerify && (viewer.is_owner || viewer.is_admin)
      ? viewer.verification_state === 'requested'
        ? 'Verification requested — an admin will take a look.'
        : viewer.verification_state === 'changes_requested'
          ? `Changes requested${viewer.verification_note ? `: ${viewer.verification_note}` : ''}`
          : null
      : null
  const actions: ReactNode[] = []
  if (canVerify && viewer.is_admin) {
    actions.push(
      viewer.verification_state !== 'verified' ? (
        <Button
          key="verify"
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => onVerify('verified')}
        >
          Verify
        </Button>
      ) : (
        <Button
          key="unverify"
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => onVerify('none')}
        >
          Remove verification
        </Button>
      ),
      <Button
        key="changes"
        variant="secondary"
        size="small"
        disabled={busy}
        onClick={onRequestChanges}
      >
        Request changes
      </Button>,
    )
  } else if (
    canVerify &&
    viewer.is_owner &&
    (viewer.verification_state === 'none' || viewer.verification_state === 'changes_requested')
  ) {
    actions.push(
      <Button
        key="request"
        variant="secondary"
        size="small"
        disabled={busy}
        onClick={onRequestVerification}
      >
        Request verification
      </Button>,
    )
  }
  return {
    id: 'publisher',
    title: 'Publisher',
    frame: false,
    actions: actions.length > 0 ? <>{actions}</> : undefined,
    description: note ?? undefined,
    body: (
      <FactList
        facts={[
          {
            label: org ? 'Organization' : 'Published by',
            value: org ? 'Your organization' : viewer.owner_label,
          },
        ]}
      />
    ),
  }
}

function availabilitySection(view: MarketplaceView): DetailSection | null {
  const install = view.install
  if (!install) return null
  const blocked = installBlockedReason(install, view.target.source)
  const status = install.isRequired ? (
    <StatusMark tone="ready" label="Automatic — set by your org" />
  ) : install.installed ? (
    <StatusMark tone="ready" label="Agents can use this" />
  ) : (
    <StatusMark tone="draft" label="Not added yet" />
  )
  return {
    id: 'availability',
    title: 'Availability',
    frame: false,
    description: install.isRequired
      ? 'Your organization adds this for everyone; an admin manages it.'
      : install.installed
        ? `Run ${UPDATE_COMMAND} in Claude Code to pick up the latest version.`
        : (blocked ?? 'Add it to your agents to use it in Claude Code.'),
    body: status,
  }
}

export interface MarketplaceDetailPage {
  page: DetailPageProps<MarketplaceDetail>
  dialogs: ReactNode
}

export function useMarketplaceDetailPage({
  api,
  bootstrap,
  target,
  path,
  from,
}: {
  api: ApiClient
  bootstrap: Bootstrap
  target: MarketplaceTarget
  path: string
  from?: string
}): MarketplaceDetailPage {
  const client = useMemo(() => marketplaceDetailApi(api), [api])
  const queryClient = useQueryClient()
  const queryKey = detailQueryKey(target)
  const query = useQuery({
    queryKey,
    queryFn: () => client.get(target),
    refetchInterval: (q) => (reviewPending(q.state.data?.viewer) ? 3000 : false),
  })
  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [changesNote, setChangesNote] = useState('')
  const [hint, setHint] = useState<'added' | 'removed' | null>(null)

  const title = query.data?.view.title
  useEffect(() => {
    if (title) document.title = `${title} — Marketplace — ${bootstrap.instance.name}`
  }, [title, bootstrap.instance.name])

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey }),
      queryClient.invalidateQueries({ queryKey: NATIVE_SKILLS_QUERY }),
    ])

  const install = useMutation({
    mutationFn: (add: boolean) => client.install(target, add),
    onSuccess: (_data, add) => {
      if (!readDismissed()) setHint(add ? 'added' : 'removed')
      toast(add ? 'Added to your agents' : 'Removed from your agents', 'success')
      return refresh()
    },
    onError: (e: unknown) => toast.error(humanError(e)),
  })

  const viewer = query.data?.viewer ?? null
  const back = (from ? FROM_BACK[from] : undefined) ??
    (target.inner ? undefined : viewer?.back) ??
    detailBackFor(bootstrap, path) ?? { href: '/marketplace', label: 'Marketplace' }

  const remove = useMutation({
    mutationFn: (hard: boolean) => client.remove(viewer!.entity_id, hard),
    onSuccess: (_d, hard) => {
      setConfirm(null)
      flashToast(hard ? 'Deleted' : 'Archived')
      window.location.assign(back.href)
    },
    onError: (e: unknown, hard) =>
      toast.error(`${hard ? 'Hard delete' : 'Archive'} failed: ${humanError(e)}`),
  })

  const restore = useMutation({
    mutationFn: (versionNo: number) => client.restore(viewer!.entity_id, versionNo),
    onSuccess: (_d, versionNo) => {
      setConfirm(null)
      toast(`Restoring v${versionNo}: a new version is under review`, 'success')
      return refresh()
    },
    onError: (e: unknown, versionNo) => {
      setConfirm(null)
      if (
        e instanceof ApiError &&
        (rawDetail(e) as { code?: string } | undefined)?.code === 'submission_blocked'
      )
        return refresh()
      toast.error(restoreError(e, versionNo))
    },
  })

  const verification = useMutation({
    mutationFn: (
      args:
        | { kind: 'set'; state: 'verified' | 'changes_requested' | 'none'; note: string | null }
        | { kind: 'request' },
    ) =>
      args.kind === 'request'
        ? client.requestVerification(viewer!.entity_id)
        : client.setVerification(viewer!.entity_id, args.state, args.note),
    onSuccess: () => {
      setConfirm(null)
      setChangesNote('')
      toast('Verification updated', 'success')
      return refresh()
    },
    onError: (e: unknown) => toast.error(`Could not update verification: ${humanError(e)}`),
  })

  const header: DetailPageProps<MarketplaceDetail>['header'] = ({ view, viewer: v }) => {
    const blocked = installBlockedReason(view.install, view.target.source)
    const menu: OverflowMenuItem[] = []
    if (view.kind === 'plugin' && view.install?.prefixedName)
      menu.push({
        label: 'Download for Cowork',
        href: `/marketplace/cowork/${encodeURIComponent(view.install.prefixedName)}.zip`,
        external: true,
      })
    if (v && (v.is_owner || v.is_admin)) {
      if (menu.length > 0) menu.push({ label: '', separator: true })
      menu.push(...ownerMenu(v, setConfirm))
    }
    let primaryAction: ReactNode
    let secondaryAction: ReactNode
    if (view.parent) {
      primaryAction = (
        <Button asChild>
          <AppLink href={view.parent.href}>Open parent plugin</AppLink>
        </Button>
      )
    } else if (view.install && !view.install.isRequired) {
      if (view.install.installed)
        secondaryAction = (
          <Button
            variant="secondary"
            disabled={install.isPending}
            onClick={() => install.mutate(false)}
          >
            Remove from my agents
          </Button>
        )
      else
        primaryAction = (
          <Button
            disabled={install.isPending}
            disabledReason={blocked ?? undefined}
            title={blocked ?? undefined}
            onClick={() => install.mutate(true)}
          >
            Add to my agents
          </Button>
        )
    }
    return {
      eyebrow: kindLabel(view.kind),
      kind: view.kind === 'plugin' ? 'plugins' : view.kind === 'agent' ? 'agent_template' : 'skill',
      title: view.title,
      subtitle: view.tagline ?? undefined,
      back,
      media: view.coverUrl
        ? { name: view.title, src: coverWidth(view.coverUrl, 480), shape: 'cover' }
        : undefined,
      badges: view.trustLevel ? (
        <TooltipProvider>
          <AuthorTrust level={view.trustLevel} />
        </TooltipProvider>
      ) : undefined,
      facts: telemetryFacts(view.telemetry),
      primaryAction,
      secondaryAction,
      menu: menu.length > 0 ? menu : undefined,
    }
  }

  const notes: DetailPageProps<MarketplaceDetail>['notes'] = ({ view, viewer: v }) => (
    <>
      {quarantineNote(v)}
      {view.parent && (
        <Note tone="neutral">
          {`This ${view.kind} is part of ${view.parent.label}. Add the plugin to your agents to use it.`}
        </Note>
      )}
      {hint && (
        <Note
          tone="neutral"
          heading={hint === 'added' ? 'Added to your agents' : 'Removed from your agents'}
          actions={[
            {
              label: 'Copy command',
              onClick: () =>
                void copyText(UPDATE_COMMAND, {
                  failed: 'Could not copy: select the command and copy it by hand.',
                }),
            },
          ]}
          onDismiss={() => {
            writeDismissed()
            setHint(null)
          }}
          dismissLabel="Don’t show again"
        >
          {`Run ${UPDATE_COMMAND} in Claude Code to pick up the change.`}
        </Note>
      )}
    </>
  )

  const aside: DetailPageProps<MarketplaceDetail>['aside'] = ({ view, viewer: v }) => {
    const sections: DetailSection[] = []
    const facts = detailFacts(view)
    if (facts.length > 0)
      sections.push({
        id: 'details',
        title: 'Details',
        frame: false,
        body: <FactList facts={facts} />,
      })
    if (v)
      sections.push(
        publisherSection(
          v,
          verification.isPending,
          (state) => verification.mutate({ kind: 'set', state, note: null }),
          () => setConfirm({ kind: 'request-changes' }),
          () => verification.mutate({ kind: 'request' }),
        ),
      )
    const availability = availabilitySection(view)
    if (availability) sections.push(availability)
    if (view.kind === 'skill') {
      const identity =
        target.source === 'curated'
          ? target.inner && {
              marketplace: target.marketplaceId,
              plugin: target.pluginName,
              name: target.inner.name,
            }
          : { marketplace: 'store', plugin: target.entityId, name: target.inner?.name }
      if (identity)
        sections.push({
          id: 'mcp-availability',
          title: 'External clients',
          frame: false,
          body: (
            <NativeSkillDistribution
              api={api}
              identity={identity}
              packageRevision={v?.version_no ?? view.updatedAt}
            />
          ),
        })
    }
    const versions = v
      ? versionsSection(v, (n) => setConfirm({ kind: 'restore', version: n }))
      : null
    if (versions) sections.push(versions)
    return sections
  }

  const noun = target.inner ? 'item' : 'plugin'
  const page: DetailPageProps<MarketplaceDetail> = {
    query,
    header,
    notes,
    sections: ({ view }) => mainSections(view),
    aside,
    loading: `Loading ${noun}…`,
    failed:
      query.error instanceof ApiError && query.error.status === 403 ? (
        <StateView
          state="blocked"
          message="You do not have access to this plugin. Ask your admin to grant your group access."
        />
      ) : (
        <LoadFailed what={`this ${noun}`} query={query} />
      ),
    notFound: (
      <StateView state="not_found" message="This item no longer exists in the marketplace." />
    ),
  }

  const currentVersion = viewer?.version_no ?? 0
  const dialogs = (
    <>
      <ConfirmAction
        open={confirm?.kind === 'archive'}
        title="Archive this item?"
        body="It disappears from browse and nobody can add it. Existing installs keep working."
        confirmLabel="Archive"
        busyLabel="Archiving…"
        busy={remove.isPending}
        tone="danger"
        onCancel={() => setConfirm(null)}
        onConfirm={() => remove.mutate(false)}
      />
      <ConfirmAction
        open={confirm?.kind === 'hard-delete'}
        title="Hard delete this item?"
        body="This drops the bundle and removes all existing installs. People who already added it lose it on their next sync. Use it only for legal or privacy removals."
        confirmLabel="Hard delete"
        busyLabel="Deleting…"
        busy={remove.isPending}
        tone="danger"
        onCancel={() => setConfirm(null)}
        onConfirm={() => remove.mutate(true)}
      />
      <ConfirmAction
        open={confirm?.kind === 'restore'}
        title={`Restore version ${confirm?.kind === 'restore' ? confirm.version : ''}?`}
        body={
          confirm?.kind === 'restore'
            ? `This creates a new version (v${currentVersion + 1}) with v${confirm.version}'s bundle and re-runs the security checks. The current version stays in history.`
            : undefined
        }
        confirmLabel="Restore"
        busyLabel="Restoring…"
        busy={restore.isPending}
        tone="primary"
        onCancel={() => setConfirm(null)}
        onConfirm={() => confirm?.kind === 'restore' && restore.mutate(confirm.version)}
      />
      <ConfirmAction
        open={confirm?.kind === 'request-changes'}
        title="Request changes"
        body="Send the author a note. The item stays published."
        confirmLabel="Send"
        busyLabel="Sending…"
        busy={verification.isPending}
        confirmDisabled={changesNote.trim().length === 0}
        tone="primary"
        onCancel={() => {
          setConfirm(null)
          setChangesNote('')
        }}
        onConfirm={() =>
          verification.mutate({ kind: 'set', state: 'changes_requested', note: changesNote.trim() })
        }
      >
        <FormGroup>
          <Label htmlFor="mp-request-changes">What should the author change?</Label>
          <FormGroup.Textarea
            id="mp-request-changes"
            value={changesNote}
            onValueChange={setChangesNote}
            minRows={3}
          />
        </FormGroup>
      </ConfirmAction>
    </>
  )

  return { page, dialogs }
}
