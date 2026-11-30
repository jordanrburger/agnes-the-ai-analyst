import type { ThinkingMoment } from '../../patterns/motion'
import type { Activity } from './model'
import { isSilentTool } from './segments'
import { plainToolName, stepLabels } from './stepLabels'

const DRAFTING: Readonly<Record<string, string>> = {
  workflow_edit_preview: 'Drafting the change',
  workflow_validate: 'Drafting the workflow',
  workflow_update: 'Drafting the new version',
}

export const activityLabel = (activity: Activity | null): string => {
  switch (activity?.kind) {
    case 'tool_input':
      return activity.tool &&
        plainToolName(activity.tool) !== 'Bash' &&
        !isSilentTool(activity.tool)
        ? `${DRAFTING[plainToolName(activity.tool)] ?? stepLabels(activity.tool, {}).present}…`
        : 'Thinking…'
    case 'reaction':
      return activity.emoji ? `Considering your ${activity.emoji}…` : 'Considering your reaction…'
    default:
      return 'Thinking…'
  }
}

export const activityMoment = (activity: Activity | null): ThinkingMoment => {
  switch (activity?.kind) {
    case 'starting':
      return 'connecting'
    case 'tool_input':
      return 'searching'
    default:
      return 'thinking'
  }
}
