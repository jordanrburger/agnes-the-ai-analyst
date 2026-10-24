import { SuggestedPrompt } from '@keboola/design'
import { ArrowRight } from '@keboola/design/icons'

export const SuggestedActions = ({
  actions,
  disabled,
  onPick,
}: {
  actions: readonly string[]
  disabled: boolean
  onPick: (text: string) => void
}) => (
  <div role="group" aria-label="Suggested actions" className="tw:flex tw:flex-col tw:gap-1.5">
    <p className="tw:m-0 tw:text-xs tw:font-medium tw:text-muted-foreground">Suggested actions</p>
    {actions.map((action) => (
      <SuggestedPrompt
        key={action}
        label={action}
        disabled={disabled}
        icon={<ArrowRight aria-hidden size={16} />}
        onClick={() => onPick(action)}
      />
    ))}
  </div>
)
