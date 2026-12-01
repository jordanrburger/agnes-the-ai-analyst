import type { ApiClient } from '../../../api/client'
import type { NotificationItem } from '../api'
import { AgentFlagPanel } from './AgentFlagPanel'
import { AgentSharedPanel } from './AgentSharedPanel'
import { AppSignalPanel } from './AppSignalPanel'
import { CapabilityEvidencePanel } from './CapabilityEvidencePanel'
import { CapabilityProposalPanel } from './CapabilityProposalPanel'
import { CorrectionConfirmPanel } from './CorrectionConfirmPanel'
import { DeclinesPanel } from './DeclinesPanel'
import { HelpRecordPanel } from './HelpRecordPanel'
import { MentionPanel } from './MentionPanel'
import { OwnershipOfferPanel } from './OwnershipOfferPanel'
import { OwnerDigestPanel } from './OwnerDigestPanel'
import { QuestionAskPanel } from './QuestionAskPanel'
import { ReviewQueuePanel } from './ReviewQueuePanel'
import type { PanelSpec } from './panelFor'
import { SharePanel } from './SharePanel'
import { ShareRequestPanel } from './ShareRequestPanel'
import { SharingDecisionPanel } from './SharingDecisionPanel'

export interface KindPanelProps {
  api: ApiClient
  item: NotificationItem
  panel: PanelSpec
  agentProfiles: boolean
  now: Date
  find?: string
  onMarkRead: (item: NotificationItem) => void
  onRemove: (item: NotificationItem) => void
  onViewDetails: (artifactId: string) => void
  onOpenPage: (item: NotificationItem, href: string) => void
  onLeave: (href: string) => void
}

export function KindPanel({
  api,
  item,
  panel,
  agentProfiles,
  now,
  find,
  onMarkRead,
  onRemove,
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
  if (panel.name === 'review_queue') {
    return (
      <ReviewQueuePanel
        key={item.id}
        api={api}
        item={item}
        onOpenPage={onOpenPage}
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
  if (panel.name === 'ownership_offer') {
    return (
      <OwnershipOfferPanel
        key={item.id}
        api={api}
        item={item}
        transferId={panel.transferId}
        now={now}
      />
    )
  }
  if (panel.name === 'question_ask') {
    return <QuestionAskPanel key={item.id} api={api} item={item} askId={panel.askId} now={now} />
  }
  if (panel.name === 'app_signal') {
    return (
      <AppSignalPanel
        key={item.id}
        api={api}
        item={item}
        slug={panel.slug}
        signalId={panel.signalId}
        now={now}
        onOpenPage={onOpenPage}
        onMarkRead={onMarkRead}
      />
    )
  }
  if (panel.name === 'agent_flag') {
    return (
      <AgentFlagPanel
        key={item.id}
        api={api}
        item={item}
        flagId={panel.flagId}
        now={now}
        onOpenPage={onOpenPage}
        onMarkRead={onMarkRead}
      />
    )
  }
  if (panel.name === 'owner_digest') {
    return (
      <OwnerDigestPanel
        key={item.id}
        api={api}
        item={item}
        now={now}
        query={find}
        onOpenPage={onOpenPage}
      />
    )
  }
  if (panel.name === 'agent_shared') {
    return (
      <AgentSharedPanel
        key={item.id}
        api={api}
        item={item}
        agentId={panel.agentId}
        agentProfiles={agentProfiles}
        now={now}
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
  if (panel.name === 'help_record') {
    return <HelpRecordPanel key={item.id} item={item} recordId={panel.recordId} now={now} />
  }
  if (panel.name === 'capability_evidence') {
    return (
      <CapabilityEvidencePanel
        key={item.id}
        item={item}
        evidenceKey={panel.key}
        now={now}
        onHide={onRemove}
      />
    )
  }
  if (panel.name === 'correction_confirm') {
    return (
      <CorrectionConfirmPanel
        key={item.id}
        item={item}
        correctionId={panel.correctionId}
        onOpenPage={onOpenPage}
      />
    )
  }
  if (panel.name === 'capability_proposal') {
    return (
      <CapabilityProposalPanel
        key={item.id}
        item={item}
        capabilityId={panel.capabilityId}
        onOpenPage={onOpenPage}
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
        now={now}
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
