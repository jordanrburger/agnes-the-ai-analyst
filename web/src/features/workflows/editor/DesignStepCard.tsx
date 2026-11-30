import type { ReactNode } from 'react'
import { OverflowMenu, type OverflowMenuItem } from '../../../patterns'
import type { FlowLane } from '../../../patterns/flowLayout'
import { PartyMark } from '../PartyMark'

export function DesignStepCard({
  kindLabel,
  title,
  lane,
  menu,
  children,
}: {
  kindLabel: ReactNode
  title: string
  lane?: FlowLane
  menu?: OverflowMenuItem[]
  children: ReactNode
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-left">
      <div className="tw:flex tw:items-start tw:gap-2">
        <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-1">
          <span className="tw:text-xs tw:text-muted-foreground">{kindLabel}</span>
          <span className="tw:text-sm tw:font-semibold tw:wrap-anywhere">{title}</span>
          {lane && (
            <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-2 tw:text-xs">
              <PartyMark lane={lane} />
              <span className="tw:truncate tw:font-medium" title={lane.label}>
                {lane.label}
              </span>
              {lane.subtitle && (
                <span className="tw:truncate tw:text-muted-foreground">{lane.subtitle}</span>
              )}
            </span>
          )}
        </div>
        {menu && menu.length > 0 && (
          <OverflowMenu label={`More for ${title}`} items={menu} variant="invisible" />
        )}
      </div>
      {children}
    </div>
  )
}
