import { render, screen, within } from '@testing-library/react'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { IndexPage, type IndexAside, type QueryLike } from '.'

interface Row {
  id: string
  name: string
}

const ROWS: Row[] = [{ id: '1', name: 'alpha' }]
const DATA: QueryLike<Row[]> = { data: ROWS, isPending: false, isError: false }
const COLUMNS = [{ id: 'name', header: 'Name', cell: (r: Row) => r.name }]
const MESSAGES = { loading: 'Loading', empty: 'Nothing yet', failed: 'Failed' }

let mounts = 0

function Probe() {
  useEffect(() => {
    mounts += 1
  }, [])
  return <p>Details body</p>
}

const aside: IndexAside = {
  open: true,
  label: 'Row details',
  onClose: () => undefined,
  title: 'alpha',
  content: <Probe />,
}

function phone(matches: boolean) {
  vi.stubGlobal(
    'matchMedia',
    (query: string) =>
      ({
        matches,
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }) as unknown as MediaQueryList,
  )
}

describe('IndexPage — aside opened on first render', () => {
  beforeEach(() => {
    mounts = 0
    phone(true)
  })
  afterEach(() => vi.unstubAllGlobals())

  it('renders the panel content at phone width', async () => {
    render(
      <IndexPage<Row>
        header={{ title: 'Rows' }}
        query={DATA}
        aside={aside}
        body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
      />,
    )
    const panel = await screen.findByRole('dialog', { name: 'alpha' })
    expect(within(panel).getByText('Details body')).toBeVisible()
    expect(mounts).toBe(1)
  })
})
