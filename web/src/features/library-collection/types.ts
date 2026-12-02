import type { components } from '../../api/schema'

export type CollectionPage = components['schemas']['CollectionPageResponse']
export type CollectionFile = components['schemas']['CollectionPageFile']
export type CollectionSubfolder = components['schemas']['CollectionSubfolder']
export type CollectionFacts = components['schemas']['CollectionFactsResponse']
export type CollectionFactsSection = components['schemas']['CollectionFactsSection']
export type FolderReindexPanel = components['schemas']['CollectionFolderReindex']
export type FolderReindexQueued = components['schemas']['FolderReindexQueued']
export type FolderReindexStatus = components['schemas']['FolderReindexStatus']
export type FileStatus = components['schemas']['CollectionStatusCount']['status']

export interface CollectionSearch {
  q?: string
  status?: string
  folder?: string
  files_page?: number
  facts_page?: number
}
