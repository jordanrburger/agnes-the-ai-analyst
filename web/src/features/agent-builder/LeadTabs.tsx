import type { ReactNode } from 'react'
import { Segmented } from '../../patterns/Segmented'

export type LeadTab = 'build' | 'preview'

const isLeadTab = (value: string): value is LeadTab => value === 'build' || value === 'preview'

const paneClass = (shown: boolean) =>
  shown ? 'tw:flex tw:min-h-0 tw:flex-1 tw:flex-col' : 'tw:hidden'

export interface LeadTabsProps {
  tab: LeadTab
  onTab: (tab: LeadTab) => void
  build: ReactNode
  preview: ReactNode
}

export function LeadTabs({ tab, onTab, build, preview }: LeadTabsProps) {
  return (
    <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col">
      <div className="tw:flex tw:justify-center tw:px-4 tw:pt-3">
        <Segmented
          type="single"
          size="small"
          aria-label="Conversation"
          value={tab}
          onValueChange={(value: string) => {
            if (isLeadTab(value)) onTab(value)
          }}
        >
          <Segmented.Item value="build">Build</Segmented.Item>
          <Segmented.Item value="preview">Preview</Segmented.Item>
        </Segmented>
      </div>
      <div className={paneClass(tab === 'build')}>{build}</div>
      <div className={paneClass(tab === 'preview')}>{preview}</div>
    </div>
  )
}
