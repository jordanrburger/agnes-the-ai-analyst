import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CheckActionsProvider, CheckFix } from './ReadinessFix'
import { fixHref } from './readiness'
import type { WorkflowCheck } from './types'

const check = (code: string, fix_link: string | null) =>
  ({
    code,
    status: 'red',
    path: '',
    message: 'Paused',
    fix_text: 'Resume it',
    fix_link,
  }) as WorkflowCheck

describe('fix links', () => {
  afterEach(() => window.history.pushState({}, '', '/'))

  it('never links a workflow page to itself', () => {
    const here = '/workflows/wf1'
    expect(fixHref('/workflows/wf1', here)).toBeNull()
    expect(fixHref('/workflows/wf1?designer=1', here)).toBeNull()
    expect(fixHref('/workflows/wf1', '/admin/service-workflows/wf1')).toBeNull()
    expect(fixHref('/workflows/wf1?tab=settings', '/admin/service-workflows/wf1')).toBe(
      '/admin/service-workflows/wf1?tab=settings',
    )
    expect(fixHref('/workflows/wf2', here)).toBe('/workflows/wf2')
    expect(fixHref('/admin/server-config', here)).toBe('/admin/server-config')
    expect(fixHref('/workflows/wf1', '/inbox')).toBe('/workflows/wf1')
  })

  it('shows the page’s own action instead of a link to the page it is on', async () => {
    window.history.pushState({}, '', '/workflows/wf1')
    const { unmount } = render(<CheckFix check={check('workflow_paused', '/workflows/wf1')} />)
    expect(screen.queryByRole('link')).toBeNull()
    unmount()

    const resume = vi.fn()
    render(
      <CheckActionsProvider value={() => [{ label: 'Resume', onClick: resume }]}>
        <CheckFix check={check('workflow_paused', '/workflows/wf1')} />
      </CheckActionsProvider>,
    )
    expect(screen.queryByRole('link')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Resume' }))
    expect(resume).toHaveBeenCalledOnce()
  })
})
