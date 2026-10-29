import type { Activity } from './model'
import { toolLabel } from './stepLabels'

export const activityLabel = (activity: Activity | null): string => {
  switch (activity?.kind) {
    case 'starting':
      return 'Getting the agent ready…'
    case 'compacting':
      return 'Compacting the conversation…'
    case 'tool_input':
      return activity.tool ? `${toolLabel(activity.tool, {})}…` : 'Thinking…'
    default:
      return 'Thinking…'
  }
}
