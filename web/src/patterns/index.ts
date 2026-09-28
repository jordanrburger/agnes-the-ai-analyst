import './patterns.css'

export const ARCHETYPES = ['IndexPage', 'DetailPage', 'FormPage'] as const

export { ConfirmAction, type ConfirmActionProps } from './ConfirmAction'
export { DetailPage, type DetailPageProps, type DetailSection } from './DetailPage'
export { IndexBody, type Column, type IndexBodyProps } from './IndexBody'
export {
  IndexPage,
  type IndexPageProps,
  type IndexSearch,
  type PrimaryAction,
  type QueryLike,
} from './IndexPage'
export { KindGlyph, type KindGlyphProps } from './KindGlyph'
export { Note, type NoteProps } from './Note'
export { PageHeader, type PageHeaderProps } from './PageHeader'
export { StateView, type StateViewProps, type ViewState } from './StateView'
