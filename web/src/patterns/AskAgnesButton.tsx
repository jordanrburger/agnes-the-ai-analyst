import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { AppLink } from './AppLink'
import { askAgnes } from './askHandoff'

export type AskAgnesButtonProps =
  | { prompt: string; href?: never; label?: string }
  | { href: string; prompt?: never; label: string }

export function AskAgnesButton({
  prompt,
  href,
  label = 'Ask Agnes to make one',
}: AskAgnesButtonProps) {
  if (href)
    return (
      <Button variant="invisible" size="small" asChild>
        <AppLink href={href}>
          <SparklesIcon aria-hidden size={14} />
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
      <SparklesIcon aria-hidden size={14} />
      {label}
    </Button>
  )
}
