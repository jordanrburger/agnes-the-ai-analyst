import type { components } from '../../api/schema'

export type ChatRow = components['schemas']['ChatRow']
export type ChatsList = components['schemas']['ChatsList']
export type ChatFacetOption = components['schemas']['ChatFacetOption']

export type ChatStatus = 'active' | 'archived' | 'all'

export type ChatSort =
  'updated_desc' | 'updated_asc' | 'name_asc' | 'name_desc' | 'agent_asc' | 'agent_desc'
