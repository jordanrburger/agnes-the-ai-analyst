import { ClipboardButton, TooltipProvider } from '@keboola/design'
import { ArrowRightIcon, InfoIcon, SparklesIcon } from '@keboola/design/icons'

export interface PromptListProps {
  prompts: string[]
  canChat: boolean
}

export function chatHref(prompt: string): string {
  return `/chat?q=${encodeURIComponent(prompt)}`
}

export function PromptList({ prompts, canChat }: PromptListProps) {
  if (canChat) {
    return (
      <ul className="prompt-list">
        {prompts.map((prompt, i) => (
          <li key={i}>
            <a className="prompt-list__item" href={chatHref(prompt)}>
              <SparklesIcon className="prompt-list__icon" aria-hidden="true" />
              <span className="prompt-list__text">{prompt}</span>
              <ArrowRightIcon className="prompt-list__go" aria-hidden="true" />
            </a>
          </li>
        ))}
      </ul>
    )
  }
  return (
    <TooltipProvider>
      <p className="prompt-list__hint">
        <InfoIcon className="prompt-list__hint-icon" aria-hidden="true" />
        Chat isn't turned on for your account. Copy a question and ask it in Claude Code.
      </p>
      <ul className="prompt-list">
        {prompts.map((prompt, i) => (
          <li key={i} className="prompt-list__item prompt-list__item--copy">
            <span className="prompt-list__text">{prompt}</span>
            <ClipboardButton
              text={prompt}
              tooltip="Copy question"
              variant="invisible"
              size="small"
            />
          </li>
        ))}
      </ul>
    </TooltipProvider>
  )
}
