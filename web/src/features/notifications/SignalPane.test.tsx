import { render, screen } from '@testing-library/react'
import { useEffect, useRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { SignalDay } from './SignalPane'
import { signalNeedItem } from '../dashboard/dayModel'

const mounts = vi.hoisted(() => ({ count: 0 }))

vi.mock('./NativePage', () => ({
  UNAVAILABLE_TEXT: 'You can’t open this page any more.',
  resetNativePreflight: () => {},
  NativePage: ({ onUnavailable }: { onUnavailable?: (unavailable: boolean) => void }) => {
    const report = useRef(onUnavailable)
    report.current = onUnavailable
    useEffect(() => {
      mounts.count += 1
      report.current?.(true)
      return () => report.current?.(false)
    }, [])
    return <p data-pane-unavailable>You can’t open this page any more.</p>
  },
}))

const { SignalPane, signalPaneContent } = await import('./SignalPane')

const day = (href: string, failed = false) =>
  signalNeedItem({
    key: 'artifact_viewer_held',
    title: 'Viewer data held by code review',
    zone: 'needs_fixing',
    severity: 'action',
    failed,
    count: 1,
    href,
    blurb: '1 version’s viewer data waits for an admin.',
  }) as SignalDay

const routes = [{ path: '/admin/artifacts', spa: true }]
const noop = () => {}

describe('SignalPane', () => {
  it('renders an Admin page the web app serves natively, and anything else as a summary', () => {
    expect(signalPaneContent('/admin/artifacts?section=live_data', routes, 'http://x').kind).toBe(
      'native',
    )
    expect(signalPaneContent('/admin/legacy', routes, 'http://x').kind).toBe('summary')
  })

  it('keeps a page it may not open mounted once instead of reloading it in a loop', async () => {
    mounts.count = 0
    render(
      <SignalPane
        day={day('/admin/artifacts?section=live_data')}
        loading={false}
        routes={routes}
        fullScreen={false}
        onClose={noop}
        onLeave={noop}
      />,
    )
    expect(await screen.findByText('You can’t open this page any more.')).toBeInTheDocument()
    await new Promise((done) => setTimeout(done, 50))
    expect(mounts.count).toBe(1)
    expect(screen.queryByRole('link', { name: 'Open in Admin' })).not.toBeInTheDocument()
  })

  it('offers Open in Admin in words when the check could not run', () => {
    render(
      <SignalPane
        day={day('/admin/artifacts?section=live_data', true)}
        loading={false}
        routes={routes}
        fullScreen={false}
        onClose={noop}
        onLeave={noop}
      />,
    )
    expect(screen.getByText(/Agnes couldn’t run this check/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open in Admin' })).toBeInTheDocument()
  })

  it('says admin checks failed to load rather than that the check is clear', async () => {
    const retry = vi.fn()
    render(
      <SignalPane
        day={undefined}
        loading={false}
        failed
        onRetry={retry}
        routes={routes}
        fullScreen={false}
        onClose={noop}
        onLeave={noop}
      />,
    )
    expect(screen.getByText(/Admin checks could not be loaded/)).toBeInTheDocument()
    expect(screen.queryByText('Nothing waits here any more')).not.toBeInTheDocument()
    screen.getByRole('button', { name: 'Try again' }).click()
    expect(retry).toHaveBeenCalledOnce()
  })
})
