import type { components } from '../../api/schema'

export type FilePage = components['schemas']['CollectionFilePageResponse']
export type FileGraph = components['schemas']['FileGraphResponse']
export type FileGraphCard = components['schemas']['FileGraphCard']
export type FileGraphNode = components['schemas']['FileGraphNode']
export type FileGraphQuote = components['schemas']['FileGraphQuote']
export type PublishBody = components['schemas']['PublishFileBody']

export interface DesignSystemChoice {
  value: string
  label: string
}
