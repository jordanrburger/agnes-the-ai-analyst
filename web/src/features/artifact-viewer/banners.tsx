import { shortDate } from '../../patterns/moment'
import { Note, byUrgency, relativeAgo, type NoteAction, type NoteItem } from '../../patterns'
import { approveRefusal, requestWarning } from '../artifact-detail/requestOutcome'
import type { Changes } from '../artifact-reading/model'
import type { AccessRequest } from './api'

export interface BannerInput {
  trashed: boolean
  draftBar?: string | null
  showing: number | null
  head: number | null
  newest?: number | null
  onBackToCurrent: () => void
  versionShut?: boolean
  onDismissVersion?: () => void
  published?: { version: number; by?: string | null; onShow: () => void } | null
  changes: Changes | null
  highlight: boolean
  onHighlight: (on: boolean) => void
  onDismissChanges: () => void
  onOpenComments?: () => void
  onCompare: (from: number, to: number) => void
  onCompareOlder: (n: number) => void
  requests: AccessRequest[]
  onDecide: (id: string, decision: 'approve' | 'decline') => void
  draftSavedAt?: string | null
  onDiscardDraft?: () => void
  onContinueDraft?: () => void
  pageDraft?: { title: string; onContinue: () => void } | null
  checks?: { tone: string; text: string }[]
  validUntil?: { date: string; ended: boolean } | null
  onReviewData?: () => void
  onReviewValidity?: () => void
}

function requester(r: AccessRequest): string {
  return r.requester?.name || r.requester?.email || 'Someone'
}

export function bannerItems(input: BannerInput): NoteItem[] {
  if (input.trashed) {
    return [
      {
        id: 'trashed',
        tone: 'danger',
        title: 'In trash',
        detail: 'Readers can’t open it at its link until it’s restored.',
      },
    ]
  }
  const items: NoteItem[] = input.requests.map((r) => ({
    id: `request-${r.id}`,
    tone: requestWarning(r) ? 'warn' : 'neutral',
    title: `${requester(r)} asked to open this`,
    detail:
      [
        r.requester?.email && r.requester.email !== requester(r) ? r.requester.email : null,
        r.created_at ? relativeAgo(r.created_at) : null,
        r.message ? `“${r.message}”` : null,
        requestWarning(r),
      ]
        .filter(Boolean)
        .join(' · ') || undefined,
    action: approveRefusal(r)
      ? undefined
      : { label: 'Approve', onClick: () => input.onDecide(r.id, 'approve') },
    onDismiss: () => input.onDecide(r.id, 'decline'),
    dismissLabel: 'Decline',
  }))
  for (const [index, check] of (input.checks ?? []).entries()) {
    if (check.tone === 'ok') continue
    items.push({
      id: `check-${index}`,
      tone: check.tone === 'danger' ? 'danger' : 'warn',
      title: check.text,
      action: input.onReviewData
        ? { label: 'Review data', onClick: input.onReviewData }
        : undefined,
    })
  }
  if (input.validUntil) {
    const date = shortDate(new Date(`${input.validUntil.date}T12:00:00`))
    items.push({
      id: 'validity',
      tone: 'warn',
      title: input.onReviewValidity
        ? input.validUntil.ended
          ? 'Check this artifact before relying on it.'
          : 'This artifact’s validity ends soon.'
        : input.validUntil.ended
          ? `Expired on ${date}`
          : `Expires on ${date}`,
      detail: input.onReviewValidity
        ? `Valid until ${date}.`
        : input.validUntil.ended
          ? 'The content may be out of date. Check with its owner before relying on it.'
          : 'Check with its owner before relying on it after that date.',
      action: input.onReviewValidity
        ? { label: 'Review validity', onClick: input.onReviewValidity }
        : undefined,
    })
  }
  if (input.draftBar) items.push({ id: 'draft-bar', tone: 'neutral', title: input.draftBar })
  const version = versionItem(input)
  if (version) items.push(version)
  if (input.draftSavedAt) {
    items.push({
      id: 'draft',
      tone: 'neutral',
      title: 'You have unpublished changes',
      detail: input.onContinueDraft
        ? `Last saved ${relativeAgo(input.draftSavedAt)}. Only you see them until you publish them.`
        : `Last saved ${relativeAgo(input.draftSavedAt)}. Only you see them until you publish them from the editor.`,
      action: input.onContinueDraft
        ? { label: 'Continue editing', onClick: input.onContinueDraft }
        : input.onDiscardDraft
          ? { label: 'Discard…', onClick: input.onDiscardDraft }
          : undefined,
      secondary:
        input.onContinueDraft && input.onDiscardDraft
          ? { label: 'Discard…', onClick: input.onDiscardDraft }
          : undefined,
    })
  }
  if (input.pageDraft) {
    items.push({
      id: 'page-draft',
      tone: 'neutral',
      title: `You have unpublished changes on ${input.pageDraft.title}`,
      detail: 'Only you see them until you publish them from the editor.',
      action: { label: 'Continue editing', onClick: input.pageDraft.onContinue },
    })
  }
  return items
}

export function NoticeSlot({ items }: { items: NoteItem[] }) {
  if (items.length === 0) return null
  if (items.length === 1) {
    const only = items[0]!
    const request = only.id.startsWith('request-')
    const actions: NoteAction[] = [only.action, only.secondary].filter(
      (a): a is NoteAction => a !== undefined,
    )
    if (request && only.onDismiss) actions.push({ label: 'Decline', onClick: only.onDismiss })
    return (
      <Note
        tone={only.tone}
        heading={typeof only.title === 'string' ? only.title : undefined}
        actions={actions}
        onDismiss={request ? undefined : only.onDismiss}
        dismissLabel={request ? undefined : only.dismissLabel}
      >
        {only.detail ?? ''}
      </Note>
    )
  }
  return <Note items={byUrgency(items)} />
}

function versionItem(input: BannerInput): NoteItem | null {
  if (input.published && input.showing !== null) {
    return {
      id: 'published',
      tone: 'neutral',
      title: input.published.by
        ? `${input.published.by} published v${input.published.version}`
        : `v${input.published.version} has been published`,
      detail: `You’re reading v${input.showing}.`,
      action: { label: 'Show it', onClick: input.published.onShow },
    }
  }
  const viewingOld = input.showing !== null && input.head !== null && input.showing !== input.head
  if (viewingOld) {
    if (input.versionShut) return null
    const showing = input.showing!
    const head = input.head!
    const latest = showing < head && (input.newest ?? head) <= head
    return {
      id: 'older',
      tone: 'neutral',
      title: `You’re reading v${showing}`,
      detail: latest ? `The latest is v${head}.` : `Readers see v${head} at the artifact’s link.`,
      action: { label: latest ? 'Open latest' : `Open v${head}`, onClick: input.onBackToCurrent },
      secondary: {
        label: `Compare with v${head}`,
        onClick: () => input.onCompareOlder(showing),
      },
      onDismiss: input.onDismissVersion,
    }
  }
  const changes = input.changes
  if (!changes || changes.items.length === 0) return null
  const pair = changes.compare
  const openComments = input.onOpenComments
  return {
    id: 'changes',
    tone: 'neutral',
    title: changes.meta ?? changes.title,
    detail: changes.items.map((i) => i.text).join(' · '),
    action: pair
      ? {
          label: input.highlight ? 'Hide highlights' : 'Highlight changes',
          onClick: () => input.onHighlight(!input.highlight),
        }
      : openComments
        ? { label: 'Open comments', onClick: openComments }
        : undefined,
    secondary: pair
      ? {
          label: `Compare v${pair.from} → v${pair.to}`,
          onClick: () => input.onCompare(pair.from, pair.to),
        }
      : undefined,
    onDismiss: input.onDismissChanges,
    dismissLabel: 'Not now',
  }
}
