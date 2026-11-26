import type { components } from '../../api/schema'

export type DataSourcesOverview = components['schemas']['DataSourcesOverview']
export type DocumentReaderRoster = components['schemas']['DocumentReaderRoster']
export type DocumentReaderStatus = components['schemas']['DocumentReaderStatus']
export type DataSource = components['schemas']['DataSourceCard']
export type SourceConnection = components['schemas']['SourceConnection']
export type ConnectionTest = components['schemas']['SourceConnectionTestResult']
export type ConnectionTables = components['schemas']['ConnectionTablesListing']
export type RegisterTableBody = components['schemas']['RegisterTableRequest']
export type RegisteredTable = components['schemas']['RegisteredTable']
export type RegistryRow = components['schemas']['TableRegistryRow']
export type Group = components['schemas']['GroupResponse']
export type Requirement = 'available' | 'required'
export interface PackageOption {
  id: string
  name: string
}
export type SecretsStatus = components['schemas']['DatasourceSecretsResponse']
export type SourceTablesListing = components['schemas']['SourceTablesListing']
export type SpTreeLevel = components['schemas']['SharePointTreeLevel']
export type SpTreeItem = components['schemas']['SharePointTreeItem']
export type SpTreeSearch = components['schemas']['SharePointTreeSearch']
export type SpScope = components['schemas']['SharePointScope']
export type SpScopes = components['schemas']['SharePointScopes']
export type SpScopeBody = components['schemas']['ConfirmScopeBody']
export type SpScopeRemoval = components['schemas']['ScopeRemovalOut']
export type ImportedConnection = SourceConnection & { token_seeded?: boolean }
export type ChatToolsGrant = components['schemas']['MCPSourceGrantResult']
export type SemanticCoverage = components['schemas']['SemanticCoverage']
export type CollectionRow = components['schemas']['CollectionOut']
export type DriveCell = components['schemas']['SourceDriveCell']
export type CollectionSyncCell = components['schemas']['SourceConfluenceCell'] | DriveCell
export interface CreatedCollection {
  id: string
  slug: string
  name: string
  visibility?: string
}
