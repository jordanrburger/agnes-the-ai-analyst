import type { components } from '../../api/schema'

export interface IssueQueueRow {
  id: string
  number: number
  title: string
  status: string
  created_by: string
  created_by_email?: string | null
  created_by_name?: string | null
  created_by_deleted?: boolean | null
  source_surface?: string
  external_key?: string | null
  external_category?: string | null
  external_error?: string | null
  last_activity_at: string
  created_at: string
  via?: components['schemas']['IssueVia'] | null
  external_reporter?: components['schemas']['IssueExternalReporter'] | null
  responder?: components['schemas']['IssueResponderRef'] | null
}

export type IssueQueueStatus = 'active' | 'resolved' | 'all'

export type IssueDetail = components['schemas']['IssueDetail']
export type IssueComment = components['schemas']['IssueComment']
export type IssueCommentUpload = components['schemas']['IssueCommentUpload']
export type IssueReassignResult = components['schemas']['IssueReassignResult']
export type IssueDuplicateResult = components['schemas']['IssueDuplicateResult']
export type IssueParticipants = components['schemas']['IssueParticipantsView']
export type IssueParticipant = components['schemas']['IssueParticipantView']
export type IssueParticipantEvent = components['schemas']['IssueParticipantEventView']
export type IssueParticipantAdded = components['schemas']['IssueParticipantAdded']
