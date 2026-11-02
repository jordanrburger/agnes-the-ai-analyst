import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type PluginDetail = Schemas['PluginDetailResponse']
export type InnerDetail = Schemas['InnerDetailResponse']
export type FleaViewer = Schemas['FleaViewerResponse']
export type FleaViewerVersion = Schemas['FleaViewerVersion']
export type FleaViewerSubmission = Schemas['FleaViewerSubmission']
export type InnerItemSummary = Schemas['InnerItemSummary']
export type UseCase = Schemas['UseCase']
export type SampleInteraction = Schemas['SampleInteraction']
export type DocEntry = Schemas['DocEntry']
export type FileEntry = Schemas['FileEntry']
export type ContentSystemEntry = Schemas['ContentSystemEntry']
export type CommandEntry = Schemas['CommandEntry']
export type HookEntry = Schemas['HookEntry']
export type McpEntry = Schemas['McpEntry']

export type ItemKind = 'plugin' | 'skill' | 'agent'

export type MarketplaceTarget =
  | { source: 'curated'; marketplaceId: string; pluginName: string; inner?: InnerRef }
  | { source: 'flea'; entityId: string; inner?: InnerRef }

export interface InnerRef {
  kind: 'skill' | 'agent'
  name: string
}

export interface Telemetry {
  activeUsers: number
  calls: number
  trend: number | null
  installed: number
  installedHint: string
  activeDays: number
  seriesDays: number
  lastUsed: string | null
}

export interface InstallState {
  installed: boolean
  installable: boolean
  isRequired: boolean
  visibility: string | null
  prefixedName: string | null
}

export interface Invocation {
  shown: string
  copy: string
}

export interface MarketplaceView {
  kind: ItemKind
  target: MarketplaceTarget
  title: string
  tagline: string | null
  category: string | null
  versionLabel: string | null
  version: string | null
  updatedAt: string | null
  releasedAt: string | null
  coverUrl: string | null
  videoUrl: string | null
  descriptionHtml: string | null
  description: string | null
  useCases: UseCase[]
  sample: SampleInteraction | null
  whenToUseHtml: string | null
  docs: DocEntry[]
  files: FileEntry[]
  contentSystems: ContentSystemEntry[]
  skills: InnerItemSummary[]
  agents: InnerItemSummary[]
  commands: CommandEntry[]
  hooks: HookEntry[]
  mcps: McpEntry[]
  telemetry: Telemetry
  bundleSize: number | null
  author: { label: 'Curator' | 'Owner'; name: string | null } | null
  parent: { href: string; label: string } | null
  invocation: Invocation | null
  install: InstallState | null
  trustLevel: 'org' | 'verified' | 'community' | null
}

export interface MarketplaceDetail {
  view: MarketplaceView
  viewer: FleaViewer | null
}
