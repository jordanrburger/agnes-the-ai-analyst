import { useFileDropTarget } from '@keboola/design'
import type { DragEvent, ReactNode } from 'react'

export function PaneDropTarget({
  enabled,
  onFiles,
  className,
  children,
}: {
  enabled: boolean
  onFiles: (files: File[]) => void
  className: string
  children: ReactNode
}) {
  const drop = useFileDropTarget({
    disabled: !enabled,
    noClick: true,
    noKeyboard: true,
    onFilesChange: onFiles,
  })
  const skipHandledDrop = (event: DragEvent<HTMLElement>) => {
    if (event.defaultPrevented) event.stopPropagation()
  }
  return (
    <div
      {...drop.getRootProps({ onDrop: skipHandledDrop })}
      className={`${className}${drop.isDragActive ? ' tw:rounded-xl tw:ring-2 tw:ring-inset tw:ring-primary' : ''}`}
    >
      {children}
    </div>
  )
}
