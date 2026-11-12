import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type PageContext = Schemas['SemanticLayerPageContext']
export type SyncSummary = Schemas['SemanticLayerSyncSummary']
export type CoverageSource = Schemas['CoverageSourceRow']
export type CoverageCell = Schemas['CoverageDomainCell']
export type HealthReport = Schemas['SemanticHealthResponse']
export type Mute = Schemas['SemanticHealthMute']
export type FeedbackItem = Schemas['SemanticFeedbackItem']
export type UnreadableTable = Schemas['UnreadableTable']

export type Lens = 'coverage' | 'health' | 'mute' | 'feedback'

export interface Finding {
  id: string
  check: string
  subject: string
  detail: string
  href: string | null
  muted: boolean
}
