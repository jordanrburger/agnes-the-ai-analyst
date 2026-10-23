import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from '@keboola/design'
import type { ReactNode } from 'react'
import { useNarrow } from '../../patterns/useNarrow'

export const ChatLayout = ({
  side,
  sideOpen,
  children,
}: {
  side: ReactNode
  sideOpen: boolean
  children: ReactNode
}) => {
  const phone = useNarrow()
  if (phone) {
    return (
      <>
        <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden">
          {children}
        </div>
        {side}
      </>
    )
  }
  return (
    <ResizablePanelGroup orientation="horizontal" className="tw:min-h-0 tw:flex-1">
      <ResizablePanel id="chat-main" minSize="35">
        <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col tw:overflow-hidden">
          {children}
        </div>
      </ResizablePanel>
      {sideOpen && (
        <>
          <ResizableHandle />
          <ResizablePanel id="chat-side" defaultSize="42" minSize="26">
            <div className="tw:h-full tw:overflow-hidden tw:px-4 tw:py-4">{side}</div>
          </ResizablePanel>
        </>
      )}
    </ResizablePanelGroup>
  )
}
