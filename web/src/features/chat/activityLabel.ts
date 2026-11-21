import type { ThinkingMoment } from '../../patterns/motion'
import type { Activity } from './model'
import { isSilentTool } from './segments'
import { plainToolName, stepLabels } from './stepLabels'

export const activityLabel = (activity: Activity | null): string => {
  switch (activity?.kind) {
    case 'tool_input':
      return activity.tool &&
        plainToolName(activity.tool) !== 'Bash' &&
        !isSilentTool(activity.tool)
        ? `${stepLabels(activity.tool, {}).present}…`
        : 'Thinking…'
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
