import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/errors'
import { DetailPage, type DetailSection } from './DetailPage'
import { IndexBody } from './IndexBody'
import type { QueryLike } from './IndexPage'

interface Entity {
  id: string
  name: string
}

const ENTITY: Entity = { id: '1', name: 'Widgets' }

function baseProps(query: QueryLike<Entity>) {
  return {
    query,
    header: (e: Entity) => ({ title: e.name }),
    sections: (e: Entity): DetailSection[] => [
      { id: 'facts', title: 'Facts', body: <p>{e.id}</p> },
    ],
    loading: <p>Loading widget…</p>,
    failed: <p>Failed to load</p>,
    notFound: <p>Widget not found</p>,
  }
}

describe('DetailPage — state derivation', () => {
  it('renders only the loading node while the query is pending', () => {
    render(<DetailPage {...baseProps({ isPending: true, isError: false })} />)
    expect(screen.getByText('Loading widget…')).toBeInTheDocument()
    expect(screen.queryByText('Widgets')).not.toBeInTheDocument()
    expect(screen.queryByText('Failed to load')).not.toBeInTheDocument()
  })

  it('renders notFound when the query error is an ApiError with status 404', () => {
    render(
      <DetailPage
        {...baseProps({ isPending: false, isError: true, error: new ApiError('nope', 404) })}
      />,
    )
    expect(screen.getByText('Widget not found')).toBeInTheDocument()
    expect(screen.queryByText('Failed to load')).not.toBeInTheDocument()
  })

  it('renders failed for any other error', () => {
    render(
      <DetailPage
        {...baseProps({ isPending: false, isError: true, error: new ApiError('boom', 500) })}
      />,
    )
    expect(screen.getByText('Failed to load')).toBeInTheDocument()
    expect(screen.queryByText('Widget not found')).not.toBeInTheDocument()
  })

  it('renders failed for a non-ApiError error too', () => {
    render(
      <DetailPage {...baseProps({ isPending: false, isError: true, error: new Error('boom') })} />,
    )
    expect(screen.getByText('Failed to load')).toBeInTheDocument()
  })

  it('renders nothing extra for an error when failed is not supplied', () => {
    const { container } = render(
      <DetailPage
        query={{ isPending: false, isError: true, error: new Error('boom') }}
        header={(e: Entity) => ({ title: e.name })}
        sections={(e: Entity): DetailSection[] => [
          { id: 'facts', title: 'Facts', body: <p>{e.id}</p> },
        ]}
        loading={<p>Loading widget…</p>}
        notFound={<p>Widget not found</p>}
      />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})

describe('DetailPage — ready content', () => {
  it('renders the header, then the notes, then the sections in order', () => {
    render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        notes={(e) => <div data-testid="notes">notes for {e.name}</div>}
      />,
    )
    const heading = screen.getByRole('heading', { name: 'Widgets' })
    const notes = screen.getByTestId('notes')
    const facts = screen.getByText('Facts')
    expect(heading.compareDocumentPosition(notes) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(notes.compareDocumentPosition(facts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('renders each section title, meta, actions and footer', () => {
    render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        sections={() => [
          {
            id: 'facts',
            title: 'Facts',
            badges: <span>pass</span>,
            meta: '3 items',
            actions: <a href="/edit">Edit</a>,
            body: <p>the body</p>,
            footer: 'a footnote',
          },
        ]}
      />,
    )
    expect(screen.getByText('Facts')).toBeInTheDocument()
    expect(screen.getByText('3 items')).toBeInTheDocument()
    expect(screen.getByText('pass').closest('.pattern-section__title-row')).not.toBeNull()
    expect(screen.getByRole('link', { name: 'Edit' })).toBeInTheDocument()
    expect(screen.getByText('the body')).toBeInTheDocument()
    expect(screen.getByText('a footnote')).toBeInTheDocument()
  })

  it('renders the aside only when given', () => {
    const { rerender } = render(
      <DetailPage {...baseProps({ isPending: false, isError: false, data: ENTITY })} />,
    )
    expect(screen.queryByText('At a glance')).not.toBeInTheDocument()

    rerender(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        aside={() => [{ id: 'glance', title: 'At a glance', body: <p>facts</p> }]}
      />,
    )
    expect(screen.getByText('At a glance')).toBeInTheDocument()
  })

  it('moves the aside into a single full-width column when there are no main sections', () => {
    const { container } = render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        sections={() => []}
        aside={() => [{ id: 'glance', title: 'At a glance', body: <p>facts</p> }]}
      />,
    )
    const cols = container.querySelector('.detail-page__cols') as HTMLElement
    expect(cols).toHaveClass('detail-page__cols--single')
    expect(container.querySelector('.detail-page__aside')).toBeNull()
    const main = container.querySelector('.detail-page__main') as HTMLElement
    expect(main).toHaveTextContent('At a glance')
  })

  it('keeps two columns when both main and aside sections exist', () => {
    const { container } = render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        aside={() => [{ id: 'glance', title: 'At a glance', body: <p>facts</p> }]}
      />,
    )
    expect(container.querySelector('.detail-page__cols')).not.toHaveClass(
      'detail-page__cols--single',
    )
    expect(container.querySelector('.detail-page__aside')).toHaveTextContent('At a glance')
  })

  it('marks the header as a row only when it carries actions', () => {
    const { container, rerender } = render(
      <DetailPage {...baseProps({ isPending: false, isError: false, data: ENTITY })} />,
    )
    expect(container.querySelector('.page-header')).not.toHaveClass('page-header--with-actions')

    rerender(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        header={(e) => ({ title: e.name, actions: <a href="/edit">Edit</a> })}
      />,
    )
    expect(container.querySelector('.page-header')).toHaveClass('page-header--with-actions')
  })

  it('renders a section body that is an IndexBody', () => {
    render(
      <DetailPage
        {...baseProps({ isPending: false, isError: false, data: ENTITY })}
        sections={() => [
          {
            id: 'related',
            title: 'Related',
            body: (
              <IndexBody
                columns={[{ id: 'name', header: 'Name', cell: (r: Entity) => r.name }]}
                rows={[ENTITY]}
                rowKey={(r) => r.id}
                state="ready"
                messages={{ loading: 'Loading…', empty: 'None' }}
              />
            ),
          },
        ]}
      />,
    )
    expect(screen.getByRole('cell', { name: 'Widgets' })).toBeInTheDocument()
  })
})
