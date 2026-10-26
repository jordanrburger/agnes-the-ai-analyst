import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { askAgnes } from './askHandoff'

export interface AskAgnesButtonProps {
  prompt: string
  label?: string
}

export function AskAgnesButton({ prompt, label = 'Ask Agnes to make one' }: AskAgnesButtonProps) {
  return (
    <Button type="button" variant="invisible" size="small" onClick={() => askAgnes(prompt)}>
      <SparklesIcon aria-hidden size={14} />
      {label}
    </Button>
  )
}
