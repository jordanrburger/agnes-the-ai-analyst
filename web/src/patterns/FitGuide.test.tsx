import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FitGuide } from './FitGuide'

describe('FitGuide', () => {
  it('lists what the record is and is not a fit for, under their own labels', () => {
    render(<FitGuide fits={['Pipeline questions']} misfits={['Invoices. Use Billing.']} />)
    const fit = screen.getByRole('region', { name: 'Good fit for' })
    const misfit = screen.getByRole('region', { name: 'Not a fit for' })
    expect(within(fit).getByText('Pipeline questions')).toBeInTheDocument()
    expect(within(misfit).getByText('Invoices. Use Billing.')).toBeInTheDocument()
  })

  it('leaves out an empty side and renders nothing when both are empty', () => {
    const { rerender, container } = render(<FitGuide fits={['A']} misfits={[]} />)
    expect(screen.queryByRole('region', { name: 'Not a fit for' })).not.toBeInTheDocument()
    rerender(<FitGuide fits={[]} misfits={[]} />)
    expect(container).toBeEmptyDOMElement()
  })
})
