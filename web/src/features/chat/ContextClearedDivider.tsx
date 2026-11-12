import { ButtonInline, Separator } from '@keboola/design'

export const ContextClearedDivider = ({
  expanded,
  onToggle,
}: {
  expanded: boolean
  onToggle: (() => void) | null
}) => (
  <div className="tw:flex tw:flex-col tw:items-center tw:gap-1 tw:text-center tw:text-sm tw:text-muted-foreground">
    <Separator label="Context cleared" />
    <span>The agent no longer sees the earlier messages. They are kept in the conversation.</span>
    {onToggle && (
      <ButtonInline color="link" aria-expanded={expanded} onClick={onToggle}>
        {expanded ? 'Hide earlier messages' : 'Show earlier messages'}
      </ButtonInline>
    )}
  </div>
)
