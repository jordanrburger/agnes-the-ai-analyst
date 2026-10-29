import { Note, byUrgency, relativeAgo, type NoteAction, type NoteItem } from '../../patterns'
import type { Changes } from '../artifact-reading/model'
import type { AccessRequest } from './api'

export interface BannerInput {
  trashed: boolean
  showing: number | null
  head: number | null
  showingNote?: string | null
  onBackToCurrent: () => void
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
}

function requester(r: AccessRequest): string {
  return r.requester?.name || r.requester?.email || 'Someone'
}

export function Banners(input: BannerInput) {
  if (input.trashed) {
    return (
      <Note tone="danger" heading="In trash">
        Readers can’t open it at its link until it’s restored.
      </Note>
    )
  }
  const items: NoteItem[] = input.requests.map((r) => ({
    id: `request-${r.id}`,
    tone: 'warn',
    title: `${requester(r)} asked to open this`,
    detail: r.message ? `“${r.message}”` : undefined,
    action: { label: 'Approve as Reader', onClick: () => input.onDecide(r.id, 'approve') },
    onDismiss: () => input.onDecide(r.id, 'decline'),
    dismissLabel: 'Decline',
  }))
  if (input.draftSavedAt) {
    items.push({
      id: 'draft',
      tone: 'neutral',
      title: 'You have unpublished changes',
      detail: `Last saved ${relativeAgo(input.draftSavedAt)}. Only you see them until you publish them from the editor.`,
    })
  }
  const extra: { older?: NoteAction; compare?: NoteAction } = {}
  const viewingOld = input.showing !== null && input.head !== null && input.showing !== input.head
  if (viewingOld) {
    items.push({
      id: 'older',
      tone: 'neutral',
      title: `Viewing v${input.showing}${input.showingNote ? `: ${input.showingNote}` : ''}`,
      action: { label: `Back to v${input.head}`, onClick: input.onBackToCurrent },
    })
    extra.older = {
      label: `Compare with v${input.head}`,
      onClick: () => input.showing !== null && input.onCompareOlder(input.showing),
    }
  } else if (input.changes && input.changes.items.length > 0) {
    const lines = input.changes.items.map((i) => i.text).join(' · ')
    const openComments = input.onOpenComments
    const action: NoteAction | undefined = input.changes.compare
      ? {
          label: input.highlight ? 'Hide highlights' : 'Highlight changes',
          onClick: () => input.onHighlight(!input.highlight),
        }
      : openComments
        ? { label: 'Open comments', onClick: openComments }
        : undefined
    const pair = input.changes.compare
    if (pair)
      extra.compare = {
        label: `Compare v${pair.from} → v${pair.to}`,
        onClick: () => input.onCompare(pair.from, pair.to),
      }
    items.push({
      id: 'changes',
      tone: 'neutral',
      title: input.changes.meta ?? input.changes.title,
      detail: lines,
      action,
      onDismiss: input.onDismissChanges,
      dismissLabel: 'Not now',
    })
  }
  if (items.length === 0) return null
  if (items.length === 1) {
    const only = items[0]!
    const actions: NoteAction[] = only.action ? [only.action] : []
    const request = only.id.startsWith('request-') && only.onDismiss
    if (request) actions.push({ label: 'Decline', onClick: only.onDismiss! })
    if (only.id === 'older' && extra.older) actions.push(extra.older)
    if (only.id === 'changes' && extra.compare) actions.push(extra.compare)
    if (
      only.id === 'changes' &&
      input.onOpenComments &&
      input.changes?.compare &&
      input.changes.items.some((i) => i.href.includes('comments'))
    )
      actions.push({ label: 'Open comments', onClick: input.onOpenComments })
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
