import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { DetailPage, type DetailSection } from './DetailPage'
import type { QueryLike } from './IndexPage'

interface Entity {
  id: string
  name: string
}

const ENTITY: Entity = { id: '1', name: 'Widgets' }

function baseProps(query: QueryLike<Entity>) {
  return {
    query,
    header: (e: Entity) => ({ eyebrow: 'Data package', title: e.name }),
    sections: (e: Entity): DetailSection[] => [
      { id: 'facts', title: 'Facts', body: <p>{e.id}</p> },
    ],
    loading: <p>Loading widget…</p>,
    failed: <p>Failed to load</p>,
    notFound: <p>Widget not found</p>,
  }
}

describe('DetailPage — open sections', () => {
  it('renders a frame: false section as a headed region without a card', () => {
    render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        sections={() => [
          { id: 'about', title: 'About', frame: false, body: <p>Plain prose.</p> },
          { id: 'facts', title: 'Facts', body: <p>Boxed.</p> },
        ]}
      />,
    )
    const open = screen.getByRole('region', { name: 'About' })
    expect(open).toHaveClass('detail-page__open')
    expect(open.closest('.pattern-section')).toBeNull()
    expect(screen.getByText('Boxed.').closest('.pattern-section')).not.toBeNull()
  })
})

describe('DetailPage — width', () => {
  it('keeps two columns when a page has a rail', () => {
    const { container } = render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        aside={() => [{ id: 'rail', title: 'Rail', body: <p>Rail</p> }]}
      />,
    )
    expect(container.querySelector('.detail-page__cols--single')).toBeNull()
  })

  it('spans the full width when the page says it has no rail', () => {
    const { container } = render(
      <DetailPage {...baseProps({ isPending: false, isError: false, data: ENTITY })} wide />,
    )
    expect(container.querySelector('.detail-page__cols--single')).not.toBeNull()
  })

  it('does not widen a page whose rail is merely empty', () => {
    const { container } = render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        aside={() => []}
      />,
    )
    expect(container.querySelector('.detail-page__cols--single')).toBeNull()
  })
})

describe('DetailPage — expand and collapse all', () => {
  it('opens and closes every collapsible section at once', async () => {
    const user = userEvent.setup()
    function ControlledDetail() {
      const [open, setOpen] = useState(false)
      return (
        <DetailPage
          {...baseProps({ isPending: false, isError: false, data: ENTITY })}
          sectionsBar
          sections={() => [
            { id: 'a', title: 'Alpha', collapsible: 'closed', body: <p>Alpha body</p> },
            {
              id: 'b',
              title: 'Beta',
              collapsible: 'closed',
              open,
              onOpenChange: setOpen,
              body: <p>Beta body</p>,
            },
          ]}
        />
      )
    }
    render(<ControlledDetail />)
    expect(screen.getByText('Alpha body')).not.toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Expand all' }))
    expect(screen.getByText('Alpha body')).toBeVisible()
    expect(screen.getByText('Beta body')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Collapse all' }))
    expect(screen.getByText('Beta body')).not.toBeVisible()
  })
})

describe('DetailPage — retained sections', () => {
  it('keeps a draft across views and excludes hidden sections from expand all', async () => {
    const user = userEvent.setup()
    function RetainedDetail() {
      const [show, setShow] = useState(true)
      return (
        <DetailPage
          {...baseProps({ isPending: false, isError: false, data: ENTITY })}
          notes={() => <button onClick={() => setShow((current) => !current)}>Switch view</button>}
          sectionsBar
          sections={() => [
            {
              id: 'draft',
              title: 'Draft',
              hidden: !show,
              collapsible: 'open',
              body: <input aria-label="Draft title" defaultValue="Original" />,
            },
            {
              id: 'visible-one',
              title: 'Visible one',
              hidden: show,
              collapsible: 'closed',
              body: <p>First visible section</p>,
            },
            {
              id: 'visible-two',
              title: 'Visible two',
              hidden: show,
              collapsible: 'closed',
              body: <p>Second visible section</p>,
            },
          ]}
        />
      )
    }
    render(<RetainedDetail />)
    await user.type(screen.getByRole('textbox', { name: 'Draft title' }), ' changed')
    await user.click(screen.getByRole('button', { name: 'Switch view' }))
    expect(screen.queryByRole('textbox', { name: 'Draft title' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Collapse all' }))
    await user.click(screen.getByRole('button', { name: 'Expand all' }))
    expect(screen.getByText('First visible section')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Switch view' }))
    expect(screen.getByRole('textbox', { name: 'Draft title' })).toHaveValue('Original changed')
  })
})

describe('DetailPage — remembered sections', () => {
  beforeEach(() => window.localStorage.clear())

  const props = {
    ...baseProps({ isPending: false, isError: false, data: ENTITY }),
    rememberSections: true,
    sections: (): DetailSection[] => [
      { id: 'notes', title: 'Notes', collapsible: 'open', body: <p>Note body</p> },
    ],
  }

  it("keeps a reader's open or closed choice for the next visit", async () => {
    const first = render(<DetailPage {...props} />)
    expect(screen.getByText('Note body')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: /Notes/ }))
    expect(window.localStorage.getItem('agnes.section.notes')).toBe('closed')
    first.unmount()
    render(<DetailPage {...props} />)
    expect(screen.queryByText('Note body')).not.toBeVisible()
  })
})

describe('DetailPage — choices the Jinja page remembered', () => {
  beforeEach(() => window.localStorage.clear())

  it('reads a closed section under its old collapse key', () => {
    window.localStorage.setItem('agnes.section.artifact-tags', 'closed')
    render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        rememberSections
        sectionMemoryKey={(id) => (id === 'pd-tags' ? 'artifact-tags' : id)}
        sections={() => [
          { id: 'pd-tags', title: 'My labels', collapsible: 'open', body: <p>Labels body</p> },
        ]}
      />,
    )
    expect(screen.queryByText('Labels body')).not.toBeVisible()
  })
})
