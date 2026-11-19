import type { components } from '../../api/schema'

export type MCPSource = components['schemas']['MCPSourceSummary']
export type UpdateMCPSourceRequest = components['schemas']['UpdateMCPSourceRequest']
export type CreateMCPSourceRequest = components['schemas']['CreateMCPSourceRequest']
export interface EndpointParam {
  key: string
  label: string
  placeholder?: string | null
  help?: string | null
}
export type CatalogEntry = components['schemas']['MCPCatalogEntryResponse'] & {
  endpoint_params?: EndpointParam[] | null
}
export type MemberAccessResult = components['schemas']['MemberAccessResult']
export type OAuthClientConfigRequest = components['schemas']['OAuthClientConfigRequest']
export type MCPOAuthClient = components['schemas']['MCPOAuthClient']
export type Group = components['schemas']['GroupResponse']
export type MCPSourceIntrospection = components['schemas']['MCPSourceIntrospection']
export type MCPSourceGrantResult = components['schemas']['MCPSourceGrantResult']

export interface DiscoveredTool {
  name: string
  description: string | null
  inputSchema: Record<string, unknown> | null
  readOnly: boolean
}

export interface GrantOutcome {
  granted: number
  alreadyGranted: number
  total: number
  adminOnly: number
}

export interface OAuthDiscoveryDetail {
  message: string
  authorizationEndpoint: string
  tokenEndpoint: string
  issuer: string
  redirectUri: string
  scopes: string
}
