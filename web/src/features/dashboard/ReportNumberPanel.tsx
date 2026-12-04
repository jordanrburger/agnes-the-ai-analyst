import { Button } from '@keboola/design'
import { Sparkles } from '@keboola/design/icons'
import { AppLink, Timestamp } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { askInChat } from '../../patterns/askHandoff'
import { DeltaChip } from '../../patterns/DeltaChip'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import type { SuggestedNumber } from './model'
import { currentBrand } from '../../brand'

const SUMMARY_MAX = 700

export function reportExcerpt(summary: string | undefined, headline: string): string | undefined {
  const lead = headline.replace(/\s+/g, ' ').trim()
  const whole = (summary ?? '').replace(/\s+/g, ' ').trim()
  const text = whole.startsWith(lead) ? whole.slice(lead.length).trim() : whole
  if (!text) return undefined
  if (text.length <= SUMMARY_MAX) return text
  const cut = text.slice(0, SUMMARY_MAX)
  const end = Math.max(cut.lastIndexOf('. '), cut.lastIndexOf('! '), cut.lastIndexOf('? '))
  return end > SUMMARY_MAX / 2 ? cut.slice(0, end + 1) : `${cut.trimEnd()}…`
}

export function reportQuestion(number: SuggestedNumber, agentName: string): string {
  return `${agentName}’s latest report says: “${number.headline}” What is behind ${number.label} at ${number.value}?`
}

export function ReportNumberPanel({
  number,
  agentName,
  onClose,
  brand = currentBrand().full,
  canChat = true,
}: {
  number: SuggestedNumber | null
  agentName: string
  onClose: () => void
  brand?: string
  canChat?: boolean
}) {
  const excerpt = number ? reportExcerpt(number.summary, number.headline) : undefined
  return (
    <SidePanel
      open={!!number}
      onOpenChange={(open) => !open && onClose()}
      title={number?.label ?? ''}
      lead={number ? <AgentAvatar seed={number.agentId} size={32} /> : undefined}
      subtitle={number ? `From ${agentName}’s latest report` : undefined}
      footer={
        number && (
          <div className="tw:flex tw:flex-wrap tw:gap-2">
            <Button asChild variant="secondary" size="small">
              <AppLink href={number.href}>Read the full report</AppLink>
            </Button>
            {canChat && (
              <Button
                variant="invisible"
                size="small"
                onClick={() => askInChat(reportQuestion(number, agentName))}
              >
                <Sparkles size={14} aria-hidden />
                Ask {brand} about it
              </Button>
            )}
          </div>
        )
      }
    >
      {number && (
        <div className="tw:flex tw:flex-col tw:gap-6 tw:pt-4">
          <div className="tw:flex tw:flex-wrap tw:items-baseline tw:gap-3">
            <p className="tw:m-0 tw:text-3xl tw:font-semibold tw:tabular-nums">{number.value}</p>
            {number.change && <DeltaChip {...number.change} tone="neutral" />}
          </div>
          <SidePanelSection
            title="What the report found"
            description={
              <>
                <Timestamp value={number.at} focusable={false} />
                {number.stale &&
                  (number.staleWhy === 'running'
                    ? ' · the latest run hasn’t finished yet, so this is the last report that did'
                    : ' · the latest run failed, so this is the last report that finished')}
              </>
            }
          >
            <p className="tw:m-0">{number.headline}</p>
            {excerpt && <p className="tw:m-0 tw:mt-2 tw:text-muted-foreground">{excerpt}</p>}
          </SidePanelSection>
          {number.before && (
            <SidePanelSection title="The report before">
              <p className="tw:m-0 tw:text-muted-foreground">{number.before}</p>
            </SidePanelSection>
          )}
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            This number changes each time {agentName} runs and reports again.
          </p>
        </div>
      )}
    </SidePanel>
  )
}
