import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DEFINITION_V2, LIST, SHOW, WF_ID } from '../../features/workflows/testing/fixtures'
import { json, renderAt, requestsTo, stubFetch } from '../../features/workflows/testing/harness'

stubFetch()

function rowOf(title: string) {
  const row = screen.getByText(title).closest('tr')
  if (!row) throw new Error(`no row for ${title}`)
  return within(row)
}

describe('Workflows list', () => {
  it('shows cards by default and narrows them to the viewer’s own in Mine', async () => {
    renderAt('/workflows')
    const card = (await screen.findByText('Support watch')).closest('article')
    if (!card) throw new Error('no card for Support watch')
    expect(within(card).getByText('Last run')).toBeInTheDocument()
    expect(within(card).getByText('When someone runs it')).toBeInTheDocument()
    expect(screen.getByText('Weekly digest')).toBeInTheDocument()
    expect(screen.queryByRole('table')).toBeNull()
    screen.getByRole('link', { name: /^Mine/ }).click()
    await screen.findByText('Nightly sync')
    expect(screen.queryByText('Weekly digest')).toBeNull()
  })

  it('shows the description as Markdown in the quick look and not at all on the card', async () => {
    const description = 'Watches the **desk**:\n\n- reads comments\n- posts alerts'
    renderAt('/workflows', {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({
          ...SHOW,
          version: { ...SHOW.version!, definition: { ...DEFINITION_V2, description } },
        }),
    })
    const card = (await screen.findByText('Support watch')).closest('article')
    if (!card) throw new Error('no card for Support watch')
    expect(within(card).queryByText(/Watches the/)).toBeNull()
    fireEvent.click(within(card).getByRole('button', { name: 'Quick look at Support watch' }))
    expect(await screen.findByText('reads comments')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText(/\*\*desk\*\*/)).toBeNull()
  })

  it('puts a running workflow first and opens it on its live run on the Diagram tab', async () => {
    const rows = [
      { ...LIST[0]!, latest_run_activity_at: '2026-10-25T08:00:00Z' },
      {
        ...LIST[1]!,
        open_live_run: { id: 'r-9', state: 'running', created_at: '2026-10-20T08:00:00Z' },
      },
    ]
    renderAt('/workflows', { 'GET /api/workflows': () => json({ data: rows }) })
    await screen.findByText('Support watch')
    const cards = screen.getAllByRole('article')
    expect(within(cards[0]!).getByText('Weekly digest')).toBeInTheDocument()
    expect(within(cards[0]!).getAllByRole('link')[0]).toHaveAttribute(
      'href',
      expect.stringContaining('?tab=diagram&run=r-9'),
    )
    expect(within(cards[1]!).getAllByRole('link')[0]).not.toHaveAttribute(
      'href',
      expect.stringContaining('run='),
    )
  })

  it('shows how each workflow ran and when it runs next, without state or version columns', async () => {
    const failedAt = '2026-10-21T08:00:00Z'
    const rows = [
      {
        ...LIST[0]!,
        trigger_kind: 'schedule' as const,
        next_run_at: '2099-01-05T08:00:00Z',
        last_run: { id: 'r-1', status: 'failed', started_at: failedAt, finished_at: failedAt },
      },
      LIST[1]!,
      { ...LIST[2]!, trigger_kind: 'manual' as const },
    ]
    renderAt('/workflows?layout=list', { 'GET /api/workflows': () => json({ data: rows }) })
    await screen.findByText('Support watch')
    expect(screen.queryByRole('columnheader', { name: 'State' })).toBeNull()
    expect(screen.queryByRole('columnheader', { name: 'Version' })).toBeNull()
    const active = rowOf('Support watch')
    expect(active.getByText('Failed')).toBeInTheDocument()
    expect(active.getByText(/Jan/)).toBeInTheDocument()
    const draft = rowOf('Weekly digest')
    expect(draft.queryByText('Draft')).toBeNull()
    expect(draft.getAllByText('—')).toHaveLength(2)
    const paused = rowOf('Nightly sync')
    expect(paused.getByText('Paused')).toBeInTheDocument()
    expect(paused.getByText("Hasn't run yet")).toBeInTheDocument()
  })

  it('names the owner only when some workflow belongs to someone else', async () => {
    renderAt('/workflows?layout=list')
    await screen.findByText('Support watch')
    expect(screen.getByRole('columnheader', { name: 'Owner' })).toBeInTheDocument()
    expect(rowOf('Weekly digest').getByText('Omar Other')).toBeInTheDocument()
  })

  it('puts workflows with an active version first', async () => {
    renderAt('/workflows?layout=list')
    await screen.findByText('Support watch')
    const titles = screen.getAllByRole('row').map((r) => r.textContent ?? '')
    expect(titles.findIndex((t) => t.includes('Support watch'))).toBeLessThan(
      titles.findIndex((t) => t.includes('Weekly digest')),
    )
  })

  it('loads the list in one request and flags it only when it was cut', async () => {
    const cut = renderAt('/workflows?layout=list', {
      'GET /api/workflows': () => json({ data: LIST, truncated: true }),
    })
    await screen.findByText('Weekly digest')
    expect(screen.getByRole('status')).toBeInTheDocument()
    expect(requestsTo('GET', '/api/workflows')).toHaveLength(1)
    cut.unmount()
    renderAt('/workflows?layout=list', {
      'GET /api/workflows': () => json({ data: LIST, truncated: false }),
    })
    await screen.findByText('Weekly digest')
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('lists the spaces that hold workflows as folders and narrows the list on click', async () => {
    const rows = [
      { ...LIST[0]!, spaces: [{ id: 's-1', title: 'Support ops' }] },
      { ...LIST[1]!, spaces: [{ id: 's-1', title: 'Support ops' }] },
      LIST[2]!,
    ]
    renderAt('/workflows', {
      'GET /api/workflows': () => json({ data: rows, spaces_enabled: true }),
    })
    const folders = await screen.findByRole('list', { name: 'Spaces' })
    expect(within(folders).getByText('2 workflows')).toBeInTheDocument()
    expect(screen.getByText('Nightly sync')).toBeInTheDocument()
    within(folders).getAllByRole('link', { name: 'Support ops' })[0]!.click()
    await waitFor(() => expect(screen.queryByText('Nightly sync')).toBeNull())
    expect(screen.getByText('Support watch')).toBeInTheDocument()
    expect(screen.getByText('Weekly digest')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Spaces' })).toBeNull()
    expect(screen.getAllByText('Support ops').length).toBeGreaterThan(0)
  })

  it('offers no folders or Add to space while spaces are off', async () => {
    renderAt('/workflows?layout=list', {
      'GET /api/workflows': () =>
        json({ data: [{ ...LIST[0]!, spaces: [{ id: 's-1', title: 'Support ops' }] }] }),
    })
    await screen.findByText('Support watch')
    expect(screen.queryByRole('list', { name: 'Spaces' })).toBeNull()
  })
})
