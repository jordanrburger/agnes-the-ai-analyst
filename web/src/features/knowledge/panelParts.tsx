import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  Note,
  ReadMore,
  type OverflowMenuItem,
  type SidePanelBar,
  type StatusTone,
} from '../../patterns'
import { KnowledgeStatus } from './KnowledgeStatus'
import { toast } from '../../patterns/toast'
import type { ReportTarget } from './report'

export const ASK_LABEL = 'Ask Agnes about it'
export const REPORT_LABEL = 'Report or ask'

export type ReportOpener = (target: ReportTarget) => void

export interface PanelStatus {
  tone: StatusTone
  label: string
  hint?: string
}

export function PanelBody({ children }: { children: ReactNode }) {
  return <div className="tw:flex tw:flex-col tw:gap-6 tw:py-2">{children}</div>
}

function MetaStatus({ status }: { status: PanelStatus }) {
  const mark = <KnowledgeStatus tone={status.tone} label={status.label} />
  if (!status.hint) return mark
  return (
    <TooltipProvider>
      <Tooltip tooltip={status.hint} placement="bottom">
        <span tabIndex={0}>{mark}</span>
      </Tooltip>
    </TooltipProvider>
  )
}

export function PanelMeta({ meta, status }: { meta: string; status?: PanelStatus | null }) {
  return (
    <span className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <span>{meta}</span>
      {status ? <MetaStatus status={status} /> : null}
    </span>
  )
}

export function WaitingOnYou({ children }: { children: ReactNode }) {
  return (
    <Note tone="warn" heading="Waiting on you">
      {children}
    </Note>
  )
}

export function stripTitlePrefix(text: string, title: string): string {
  const trimmed = text.trim()
  const name = title.trim()
  if (name === '' || trimmed.slice(0, name.length).toLowerCase() !== name.toLowerCase()) {
    return trimmed
  }
  const rest = trimmed.slice(name.length).replace(/^\s*(?:[—–:]|-(?=\s))\s*/, '')
  if (rest === trimmed.slice(name.length) || rest === '') return trimmed
  return rest.charAt(0).toUpperCase() + rest.slice(1)
}

export function KindMeta({ kind, text, title }: { kind: string; text?: string; title: string }) {
  const rest = text ? stripTitlePrefix(text, title) : ''
  return (
    <>
      <span style={{ fontWeight: 500, color: 'var(--ds-text-secondary)' }}>{kind}</span>
      {rest ? ` · ${rest}` : ''}
    </>
  )
}

export function Lead({ text, title, lines = 6 }: { text: string; title: string; lines?: number }) {
  const body = stripTitlePrefix(text, title)
  if (body === '') return null
  return (
    <ReadMore lines={lines}>
      <p className="tw:m-0">{body}</p>
    </ReadMore>
  )
}

export function ReportFooter({
  report,
  target,
}: {
  report: ReportOpener | undefined
  target: ReportTarget
}) {
  if (!report) return null
  return (
    <p
      className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:text-sm tw:text-muted-foreground"
      style={{ columnGap: 4 }}
    >
      <span>Something wrong or missing?</span>
      <Button type="button" variant="invisible" size="small" onClick={() => report(target)}>
        {REPORT_LABEL}
      </Button>
    </p>
  )
}

export function AskButton({ onAsk }: { onAsk: () => void }) {
  return (
    <Button type="button" variant="secondary" size="small" onClick={onAsk}>
      {ASK_LABEL}
    </Button>
  )
}

function copyLink(href: string) {
  const clipboard = navigator.clipboard
  if (!clipboard) {
    toast.error('Copying isn’t available in this browser.')
    return
  }
  clipboard
    .writeText(new URL(href, window.location.origin).href)
    .then(() => toast.success('Link copied'))
    .catch(() => toast.error('The link could not be copied.'))
}

interface BarInput {
  primary?: ReactNode
  menu?: readonly OverflowMenuItem[]
  onAsk: () => void
  report?: ReportOpener
  target: ReportTarget
  fullPage?: string
  link?: string
}

function menuFor({ primary, menu = [], onAsk, report, target, fullPage, link }: BarInput) {
  const calm = menu.filter((item) => !item.danger)
  const danger = menu.filter((item) => item.danger)
  const items: OverflowMenuItem[] = [
    ...(fullPage ? [{ label: 'Open full page', href: fullPage }] : []),
    ...(link ? [{ label: 'Copy link', onSelect: () => copyLink(link) }] : []),
    ...calm,
    ...(primary ? [{ label: ASK_LABEL, onSelect: onAsk }] : []),
    ...(report ? [{ label: REPORT_LABEL, onSelect: () => report(target) }] : []),
  ]
  if (danger.length > 0) {
    items.push(...danger.map((item, index) => (index === 0 ? { ...item, separator: true } : item)))
  }
  return items.length > 0 ? items : undefined
}

export function composeBar(input: BarInput): Pick<SidePanelBar, 'buttons' | 'menu'> {
  return {
    buttons: input.primary ?? <AskButton onAsk={input.onAsk} />,
    menu: menuFor(input),
  }
}

export function pageActions(input: BarInput): {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  menu?: OverflowMenuItem[]
} {
  const menu = menuFor(input)
  return input.primary
    ? { primaryAction: input.primary, menu }
    : { secondaryAction: <AskButton onAsk={input.onAsk} />, menu }
}
