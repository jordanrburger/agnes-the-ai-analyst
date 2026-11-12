import type { components } from '../../api/schema'

export type ChatRow = components['schemas']['ChatRow']
export type ChatsList = components['schemas']['ChatsList']
export type ChatFacetOption = components['schemas']['ChatFacetOption']

export type ChatView = 'active' | 'pinned' | 'shared' | 'archived' | 'all'
