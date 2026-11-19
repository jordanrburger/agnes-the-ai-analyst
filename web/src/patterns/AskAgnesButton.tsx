import { Button } from '@keboola/design'
import { AgnesSparkle } from './AgnesSparkle'
import { AppLink } from './AppLink'
import { IconButton } from './IconButton'
import { askAgnes } from './askHandoff'

export type AskAgnesButtonProps = (
  | { prompt: string; href?: never; onClick?: never; label?: string }
  | { href: string; prompt?: never; onClick?: never; label: string }
  | { onClick: () => void; prompt?: never; href?: never; label: string }
) & { look?: 'quiet' | 'icon' | 'pill' }

export function AskAgnesButton({
  prompt,
  href,
  onClick,
  label = 'Ask Agnes to make one',
  look = 'quiet',
}: AskAgnesButtonProps) {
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
  if (look === 'pill')
    return (
      <Button
        type="button"
        variant="invisible"
        size="small"
        className="agnes-ai-pill"
        aria-label={label}
        onClick={ask}
      >
        <AgnesSparkle size={14} />
        <span className="record-bar__label">{label}</span>
      </Button>
    )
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
