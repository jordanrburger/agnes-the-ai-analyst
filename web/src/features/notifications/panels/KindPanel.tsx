import type { ApiClient } from '../../../api/client'
import type { NotificationItem } from '../api'
import { MentionPanel } from './MentionPanel'
import type { PanelSpec } from './panelFor'
import { SharePanel } from './SharePanel'

export interface KindPanelProps {
  api: ApiClient
  item: NotificationItem
  panel: PanelSpec
  now: Date
  onMarkRead: (item: NotificationItem) => void
  onViewDetails: (artifactId: string) => void
}

export function KindPanel({ api, item, panel, now, onMarkRead, onViewDetails }: KindPanelProps) {
  if (panel.name === 'mention') {
    return (
      <MentionPanel
        key={item.id}
        api={api}
        item={item}
        artifactId={panel.artifactId}
        threadId={panel.threadId}
        openUrl={panel.openUrl}
        now={now}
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
