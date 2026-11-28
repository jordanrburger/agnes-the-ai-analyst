import { ChatNotice, InlineStepLabel } from '@keboola/design'
import { isDocumentSearch } from './searchOutcome'
import { Hand, ListChecks } from '@keboola/design/icons'
import type { ToolPart } from './model'
import { failedCount, groupFooter, progressLine, runVariant, WAITING_FOR_OK } from './steps'
import { errorLine, notConnectedTarget, semanticWarnings } from './toolText'
import { useNow } from './useNow'

export const ProgressLine = ({
  parts,
  live,
  recovered,
  failed = false,
  quietDocumentErrors = false,
}: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
  failed?: boolean
  quietDocumentErrors?: boolean
}) => {
  const running = live && parts.some((p) => p.state === 'input-available')
  const now = useNow(running)
  const label = progressLine(parts, live, now, recovered)
  const waiting = running && label === WAITING_FOR_OK
  const footer = failed ? null : groupFooter(parts, live, recovered)
  const problem = !live && failedCount(parts) > 0
  const variant = waiting ? 'processing' : problem ? 'success' : runVariant(parts, live, recovered)
  const icon = waiting ? (
    <Hand aria-hidden />
  ) : problem ? (
    <ListChecks aria-hidden className={failed ? undefined : 'chat-process__problem'} />
  ) : undefined
  const warnings = live
    ? []
    : [...new Set(parts.map((p) => semanticWarnings(p.result)).filter(Boolean))]
  const reasons = live
    ? []
    : [
        ...new Set(
          parts
            .filter(
              (p) =>
                p.state === 'output-error' && !p.stopped && notConnectedTarget(p.result) === null,
            )
            .map((p) =>
              quietDocumentErrors && isDocumentSearch(p) ? '' : errorLine(p.result, false),
            )
            .filter(Boolean),
        ),
      ]
  return (
    <div
      className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1"
      role={running ? 'status' : undefined}
      aria-live={running ? 'polite' : undefined}
    >
      <InlineStepLabel variant={variant} icon={icon}>
        {label}
      </InlineStepLabel>
      {reasons.map((reason) => (
        <p key={reason} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {reason}
        </p>
      ))}
      {warnings.map((warning) => (
        <ChatNotice key={warning} tone="warn">
          {warning}
        </ChatNotice>
      ))}
      {footer && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{footer}</p>}
    </div>
  )
}
