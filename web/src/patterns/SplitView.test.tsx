import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SplitView } from './SplitView'

function setWidth(narrow: boolean) {
  vi.stubGlobal(
    'matchMedia',
    (query: string) =>
      ({
        matches: narrow,
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }) as unknown as MediaQueryList,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('SplitView', () => {
  it('shows the list beside the open record on a wide screen', () => {
    setWidth(false)
    render(<SplitView list={<p>The list</p>} pane={<p>The record</p>} />)
    expect(screen.getByText('The list')).toBeInTheDocument()
    expect(screen.getByText('The record')).toBeInTheDocument()
  })

  it('docks an aside beside the open record on a wide screen', () => {
    setWidth(false)
    render(<SplitView list={<p>The list</p>} pane={<p>The record</p>} aside={<p>The aside</p>} />)
    expect(screen.getByText('The aside')).toBeInTheDocument()
  })

  it('keeps the aside in place and only marks it closed, so the record is not rebuilt', () => {
    setWidth(false)
    const { rerender } = render(
      <SplitView list={<p>The list</p>} pane={<p>The record</p>} aside={<p>The aside</p>} />,
    )
    const record = screen.getByText('The record')
    rerender(
      <SplitView
        list={<p>The list</p>}
        pane={<p>The record</p>}
        aside={<p>The aside</p>}
        asideOpen={false}
      />,
    )
    expect(screen.getByText('The record')).toBe(record)
    expect(screen.getByText('The aside').closest('[aria-hidden="true"]')).not.toBeNull()
  })

  it('shows the empty message beside the list while nothing is open', () => {
    setWidth(false)
    render(<SplitView list={<p>The list</p>} pane={null} empty={<p>Pick one</p>} />)
    expect(screen.getByText('Pick one')).toBeInTheDocument()
  })

  it('leaves the record side blank when there is no empty message', () => {
    setWidth(false)
    const { container } = render(<SplitView list={<p>The list</p>} pane={null} />)
    expect(container.querySelector('.split-view__column--pane')).toBeEmptyDOMElement()
  })

  it('takes turns on a narrow screen: the record replaces the list', () => {
    setWidth(true)
    const { rerender } = render(
      <SplitView list={<p>The list</p>} pane={null} empty={<p>Pick one</p>} />,
    )
    expect(screen.getByText('The list')).toBeInTheDocument()
    expect(screen.queryByText('Pick one')).toBeNull()
    rerender(<SplitView list={<p>The list</p>} pane={<p>The record</p>} />)
    expect(screen.getByText('The record')).toBeInTheDocument()
    expect(screen.queryByText('The list')).toBeNull()
  })
})
