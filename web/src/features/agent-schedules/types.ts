import type { components } from '../../api/schema'

export type ScheduleRow = components['schemas']['ScheduleRowOut']
export type Schedule = components['schemas']['ScheduleOut']
export type OwnerSchedules = components['schemas']['OwnerSchedulesOut']
export type ScheduleRun = components['schemas']['ScheduleRunOut']
export type ConnectionIssue = components['schemas']['ConnectionIssueOut']
export type AttentionSummary = components['schemas']['AttentionSummaryOut']
export type RunFix = components['schemas']['RunFixOut']
export type AgentRun = components['schemas']['AgentRunOut']
export type AgentRunDetail = components['schemas']['AgentRunDetailOut']
export type AgentRunList = components['schemas']['AgentRunListOut']
export type RunNow = components['schemas']['RunNowOut']
export type AttentionAcknowledge = components['schemas']['AttentionAcknowledgeOut']
export type UpdateScheduleRequest = components['schemas']['UpdateScheduleRequest']

export type ScheduleShowFilter =
  | 'all'
  | 'attention'
  | 'failed'
  | 'running'
  | 'succeeded'
  | 'paused'
  | 'draft'
  | 'never'
  | 'connection'

export type ScheduleSort = 'next_asc' | 'last_desc' | 'name_asc' | 'agent_asc'
