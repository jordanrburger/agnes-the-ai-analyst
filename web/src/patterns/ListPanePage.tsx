import type { ReactNode } from 'react'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { PageTitledContext } from './PaneHost'
import { withSideNav } from './SideNavPage'
import { SplitView } from './SplitView'
import { SPLIT_QUERY, SPLIT_WITH_NAV_QUERY, useNarrow } from './useNarrow'

export interface ListPanePageProps {
  header: PageHeaderProps
  tabs?: ReactNode
  list: ReactNode
  pane: ReactNode | null
  empty?: ReactNode
  paneKey?: string
  recordOpen: boolean
  nav?: ReactNode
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
  nav,
  children,
}: ListPanePageProps) {
  const narrowQuery = nav ? SPLIT_WITH_NAV_QUERY : SPLIT_QUERY
  const narrow = useNarrow(narrowQuery)
  const paneOnly = narrow && recordOpen
  return withSideNav(
    nav,
    <div className="index-page">
      {paneOnly ? null : (
        <>
          <PageHeader {...header} />
          {tabs}
        </>
      )}
      <PageTitledContext.Provider value={!paneOnly}>
        <SplitView
          framed={!narrow}
          narrowQuery={narrowQuery}
          paneKey={paneKey}
          list={list}
          pane={recordOpen || !narrow ? pane : null}
          empty={empty}
        />
      </PageTitledContext.Provider>
      {children}
    </div>,
  )
}
