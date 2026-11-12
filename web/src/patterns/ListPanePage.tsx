import type { ReactNode } from 'react'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { SplitView } from './SplitView'
import { SPLIT_QUERY, useNarrow } from './useNarrow'

export interface ListPanePageProps {
  header: PageHeaderProps
  tabs?: ReactNode
  list: ReactNode
  pane: ReactNode | null
  empty?: ReactNode
  paneKey?: string
  recordOpen: boolean
  children?: ReactNode
}

export function ListPanePage({
  header,
  tabs,
  list,
  pane,
  empty,
  paneKey,
  recordOpen,
  children,
}: ListPanePageProps) {
  const narrow = useNarrow(SPLIT_QUERY)
  const paneOnly = narrow && recordOpen
  return (
    <div className="index-page">
      {paneOnly ? null : (
        <>
          <PageHeader {...header} />
          {tabs}
        </>
      )}
      <SplitView
        framed={!narrow}
        paneKey={paneKey}
        list={list}
        pane={recordOpen || !narrow ? pane : null}
        empty={empty}
      />
      {children}
    </div>
  )
}
