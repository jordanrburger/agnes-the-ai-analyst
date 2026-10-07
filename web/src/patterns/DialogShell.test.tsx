import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DialogHost, DialogShell } from './DialogShell'

function Shell() {
  return <DialogShell open title="Make it public?" actions={null} onDismiss={() => {}} />
}

describe('DialogShell', () => {
  it('renders in place without a host', () => {
    const { container } = render(
      <div data-testid="place">
        <Shell />
      </div>,
    )
    expect(container.querySelector('[data-testid="place"] .modal-backdrop')).not.toBeNull()
  })

  it('renders into the host it is given, out of the scrolling body it was opened from', () => {
    const host = document.createElement('div')
    document.body.append(host)
    render(
      <div data-testid="body">
        <DialogHost host={host}>
          <Shell />
        </DialogHost>
      </div>,
    )
    expect(host.querySelector('.modal-backdrop')).not.toBeNull()
    expect(screen.getByTestId('body').querySelector('.modal-backdrop')).toBeNull()
    host.remove()
  })
})
