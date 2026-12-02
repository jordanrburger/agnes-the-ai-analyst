import { ToggleGroup } from '@keboola/design'
import { Note } from '../../patterns'
import type { TemplateSchedule } from '../agent-settings/schedules'

export function TemplateSuggestion({
  suggestion,
  keep,
  onKeep,
}: {
  suggestion: TemplateSchedule
  keep: boolean
  onKeep: (keep: boolean) => void
}) {
  return (
    <Note tone="neutral">
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span>
          Suggested: <strong>{suggestion.words}</strong>
        </span>
        <ToggleGroup
          type="single"
          aria-label="Keep the suggested schedule"
          value={keep ? 'keep' : 'remove'}
          onValueChange={(value: string) => value && onKeep(value === 'keep')}
        >
          <ToggleGroup.Item value="keep">Keep</ToggleGroup.Item>
          <ToggleGroup.Item value="remove">Remove</ToggleGroup.Item>
        </ToggleGroup>
      </span>
      <span className="tw:block tw:text-sm">
        {keep
          ? 'It’s added when you save the draft.'
          : 'It won’t be added. You can add schedules after you save.'}
      </span>
    </Note>
  )
}
