import { Button } from '@keboola/design'
import { AgnesSparkle } from './AgnesSparkle'
import { AppLink } from './AppLink'
import { IconButton } from './IconButton'
import { askAgnes } from './askHandoff'

export type AskAgnesButtonProps = (
  | { prompt: string; href?: never; label?: string }
  | { href: string; prompt?: never; label: string }
) & { compact?: boolean }

export function AskAgnesButton({
  prompt,
  href,
  label = 'Ask Agnes to make one',
  compact = false,
}: AskAgnesButtonProps) {
  if (compact && href)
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
  if (compact)
    return (
      <IconButton
        label={label}
        variant="invisible"
        size="icon-sm"
        className="agnes-ai-button"
        onClick={() => prompt !== undefined && askAgnes(prompt)}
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
    <Button
      type="button"
      variant="invisible"
      size="small"
      onClick={() => prompt !== undefined && askAgnes(prompt)}
    >
      <AgnesSparkle size={14} />
      {label}
    </Button>
  )
}
