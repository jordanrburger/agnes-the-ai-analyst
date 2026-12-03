import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ApprovalLevelPicker } from './ApprovalLevelPicker'
import type { ChatApprovalLevel } from './useChatApprovalLevel'

const level: ChatApprovalLevel = {
  scope: 'default',
  effective: 'except_critical',
  override: null,
  limit: 'everything',
  options: [
    { value: 'ask', label: 'Always ask' },
    { value: 'except_critical', label: 'Everything except critical' },
    { value: 'everything', label: 'Everything' },
  ],
  saving: false,
  pick: () => {},
  refresh: () => {},
}

const wrap = (node: React.ReactNode) => render(<TooltipProvider>{node}</TooltipProvider>)

describe('ApprovalLevelPicker', () => {
  it('is an icon that names the current level', () => {
    wrap(<ApprovalLevelPicker level={level} failed={false} />)
    const button = screen.getByRole('button', {
      name: 'Agent approvals: Everything except critical',
    })
    expect(button).not.toHaveTextContent('Everything except critical')
  })

  it('stays an icon when the level could not be loaded', () => {
    wrap(<ApprovalLevelPicker level={null} failed />)
    expect(screen.getByRole('button', { name: 'Agent approvals' })).toHaveTextContent('')
  })
})
