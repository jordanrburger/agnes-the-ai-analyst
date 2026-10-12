import type { ApiClient } from '../../../api/client'
import type { NotificationItem } from '../api'
import { DeclinesPanel } from './DeclinesPanel'
import { MentionPanel } from './MentionPanel'
import type { PanelSpec } from './panelFor'
import { ScheduleAttentionPanel } from './ScheduleAttentionPanel'
import { SharePanel } from './SharePanel'
import { ShareRequestPanel } from './ShareRequestPanel'
import { SharingDecisionPanel } from './SharingDecisionPanel'

export interface KindPanelProps {
  api: ApiClient
  item: NotificationItem
  panel: PanelSpec
  now: Date
  onMarkRead: (item: NotificationItem) => void
  onViewDetails: (artifactId: string) => void
  onOpenPage: (item: NotificationItem, href: string) => void
  onLeave: (href: string) => void
}

export function KindPanel({
  api,
  item,
  panel,
  now,
  onMarkRead,
  onViewDetails,
  onOpenPage,
  onLeave,
}: KindPanelProps) {
  if (panel.name === 'mention') {
    return (
      <MentionPanel
        key={item.id}
        api={api}
        item={item}
        artifactId={panel.artifactId}
        threadId={panel.threadId}
        replyId={panel.replyId}
        openUrl={panel.openUrl}
        now={now}
        onMarkRead={onMarkRead}
      />
    )
  }
  if (panel.name === 'share_request') {
    return (
      <ShareRequestPanel
        key={item.id}
        api={api}
        item={item}
        requestId={panel.requestId}
        onLeave={onLeave}
      />
    )
  }
  if (panel.name === 'schedule') {
    return (
      <ScheduleAttentionPanel
        key={item.id}
        api={api}
        item={item}
        scheduleId={panel.scheduleId}
        onOpenPage={onOpenPage}
        onMarkRead={onMarkRead}
      />
    )
  }
  if (panel.name === 'declines') {
    return (
      <DeclinesPanel
        key={item.id}
        api={api}
        item={item}
        agentId={panel.agentId}
        now={now}
        onOpenPage={onOpenPage}
        onMarkRead={onMarkRead}
      />
    )
  }
  if (panel.name === 'sharing') {
    return (
      <SharingDecisionPanel
        key={item.id}
        api={api}
        item={item}
        agentId={panel.agentId}
        kind={panel.kind}
        onOpenPage={onOpenPage}
        onMarkRead={onMarkRead}
      />
    )
  }
  return (
    <SharePanel
      key={item.id}
      api={api}
      item={item}
      artifactId={panel.artifactId}
      openUrl={panel.openUrl}
      now={now}
      onMarkRead={onMarkRead}
      onViewDetails={() => onViewDetails(panel.artifactId)}
    />
  )
}
