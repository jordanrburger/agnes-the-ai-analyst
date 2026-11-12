import { AppLink } from '../../../patterns/AppLink'
import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'

export function chatHref(prompt: string): string {
  return `/chat?q=${encodeURIComponent(prompt)}`
}

export interface AskAgentLinkProps {
  prompt: string | null
  label: string
  canChat: boolean
  variant?: 'primary' | 'secondary'
  size?: 'small'
}

export function AskAgentLink({
  prompt,
  label,
  canChat,
  variant = 'secondary',
  size,
}: AskAgentLinkProps) {
  if (!canChat || !prompt) return null
  return (
    <Button asChild variant={variant} size={size}>
      <AppLink href={chatHref(prompt)}>
        <SparklesIcon className="tw:size-4" aria-hidden="true" />
        {label}
      </AppLink>
    </Button>
  )
}
