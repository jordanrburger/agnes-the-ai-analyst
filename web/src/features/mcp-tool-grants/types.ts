import type { components } from '../../api/schema'

export type MCPToolDetail = components['schemas']['MCPToolDetail']
export type ToolGrantRow = components['schemas']['ToolGrantRow']
export type MCPToolGrantResult = components['schemas']['MCPToolGrantResult']
export type AddGrantRequest = components['schemas']['AddGrantRequest']
export type UserGroup = components['schemas']['GroupResponse']

export interface GroupGrantRow {
  group: UserGroup
  granted: boolean
  allowMutating: boolean
}
