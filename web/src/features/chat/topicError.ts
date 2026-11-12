import { validationMessage } from '../../api/errorMessages'
import { errorCode } from './api'

export const topicErrorMessage = (error: unknown, fallback: string) => {
  const code = errorCode(error)
  if (code === 'turn_running') {
    return 'The agent is still answering in this topic. Close it when the answer is done.'
  }
  if (code === 'topic_limit_reached') {
    return 'You already have the most open topics allowed with this agent. Close one to open another.'
  }
  return validationMessage(error) ?? fallback
}
