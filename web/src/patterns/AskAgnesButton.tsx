import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import { AgnesSparkle } from './AgnesSparkle'
import { AppLink } from './AppLink'
import { IconButton } from './IconButton'
import { askAgnes } from './askHandoff'
import { useBrand } from '../brand'

export type AskAgnesButtonProps = (
  | { prompt: string; href?: never; onClick?: never; label?: string }
  | { href: string; prompt?: never; onClick?: never; label: string }
  | { onClick: () => void; prompt?: never; href?: never; label: string }
) & { look?: 'quiet' | 'icon' | 'pill'; tooltip?: string }

export function AskAgnesButton({
  prompt,
  href,
  onClick,
  label: givenLabel,
  look = 'quiet',
  tooltip,
}: AskAgnesButtonProps) {
  const brand = useBrand()
  const label = givenLabel ?? `Ask ${brand.full} to make one`
  const ask = () => {
    if (onClick) onClick()
    else if (prompt !== undefined) askAgnes(prompt)
  }
  if (look === 'pill' && href)
    return (
      <Button variant="invisible" size="small" className="agnes-ai-pill" asChild>
        <AppLink href={href} aria-label={label}>
          <AgnesSparkle size={14} />
          <span className="record-bar__label">{label}</span>
        </AppLink>
      </Button>
    )
  if (look === 'pill') {
    const pill = (
      <Button
        type="button"
        variant="invisible"
        size="small"
        className="agnes-ai-pill"
        aria-label={tooltip ? `${label}. ${tooltip}` : label}
        onClick={ask}
      >
        <AgnesSparkle size={14} />
        <span className="record-bar__label">{label}</span>
      </Button>
    )
    return tooltip ? (
      <TooltipProvider>
        <Tooltip tooltip={tooltip} placement="bottom" triggerAsChild>
          {pill}
        </Tooltip>
      </TooltipProvider>
    ) : (
      pill
    )
  }
  if (look === 'icon' && href)
    return (
      <IconButton
        label={label}
        variant="invisible"
        size="icon-sm"
        className="agnes-ai-button"
        asChild
      >
        <AppLink href={href}>
          <AgnesSparkle />
        </AppLink>
      </IconButton>
    )
  if (look === 'icon')
    return (
      <IconButton
        label={label}
        variant="invisible"
        size="icon-sm"
        className="agnes-ai-button"
        onClick={ask}
      >
        <AgnesSparkle />
      </IconButton>
    )
  if (href)
    return (
      <Button variant="invisible" size="small" asChild>
        <AppLink href={href}>
          <AgnesSparkle size={14} />
          {label}
        </AppLink>
      </Button>
    )
  return (
    <Button type="button" variant="invisible" size="small" onClick={ask}>
      <AgnesSparkle size={14} />
      {label}
    </Button>
  )
}
