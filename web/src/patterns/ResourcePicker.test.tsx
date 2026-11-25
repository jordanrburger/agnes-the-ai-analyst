import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ResourcePicker, type PickerKind } from './ResourcePicker'

const KINDS: PickerKind[] = [
  {
    key: 'table',
    label: 'Tables',
    glyph: 'table',
    items: [
      { id: 'orders', kind: 'table', name: 'Orders' },
      { id: 'leads', kind: 'table', name: 'Leads' },
    ],
  },
  {
    key: 'skill',
    label: 'Skills',
    glyph: 'skill',
    items: [{ id: 'sql', kind: 'skill', name: 'SQL helper' }],
  },
  {
    key: 'corpus_file',
    label: 'Files',
    glyph: 'doc',
    search: async (term) =>
      term.includes('plan') ? [{ id: 'f1', kind: 'corpus_file', name: 'Plan.pdf' }] : [],
  },
]

function picker(props: Partial<Parameters<typeof ResourcePicker>[0]> = {}) {
  const onSubmit = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ResourcePicker
        open
        title="Grant access"
        kinds={KINDS}
        submitLabel={(n) => `Grant ${n}`}
        onSubmit={onSubmit}
        onDismiss={() => {}}
        {...props}
      />
    </QueryClientProvider>,
  )
  return { onSubmit }
}

describe('ResourcePicker', () => {
  it('collects items across kinds and submits them together', async () => {
    const user = userEvent.setup()
    const { onSubmit } = picker()
    await user.click(screen.getByRole('checkbox', { name: /Orders/ }))
    await user.type(screen.getByRole('searchbox'), 'SQL')
    await user.click(screen.getByRole('checkbox', { name: /SQL helper/ }))
    const nav = within(screen.getByRole('navigation', { name: 'Kind' }))
    await user.click(nav.getByRole('button', { name: /Selected/ }))
    expect(screen.getAllByRole('checkbox')).toHaveLength(2)
    await user.click(screen.getByRole('button', { name: 'Grant 2' }))
    expect(onSubmit).toHaveBeenCalledWith([
      expect.objectContaining({ id: 'orders' }),
      expect.objectContaining({ id: 'sql' }),
    ])
  })

  it('refuses an unavailable item and names why', () => {
    picker({ unavailable: (item) => (item.id === 'leads' ? 'Already granted' : null) })
    expect(screen.queryByRole('checkbox', { name: /Leads/ })).not.toBeInTheDocument()
    expect(screen.getByText(/Already granted/)).toBeInTheDocument()
  })

  it('searches a server-only kind once two letters are typed and keeps the dialog on a failed save', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockRejectedValue(new Error('Grant refused'))
    picker({ onSubmit })
    await user.click(screen.getByRole('combobox', { name: 'Kind' }))
    await user.click(await screen.findByRole('option', { name: /Files/ }))
    await user.type(screen.getByRole('searchbox'), 'plan')
    await user.click(await screen.findByRole('checkbox', { name: /Plan\.pdf/ }))
    await user.click(screen.getByRole('button', { name: 'Grant 1' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Grant 1' })).toBeEnabled()
  })

  it('finds a server-only kind from All once two letters are typed', async () => {
    const user = userEvent.setup()
    picker()
    await user.type(screen.getByRole('searchbox'), 'plan')
    expect(await screen.findByRole('checkbox', { name: /Plan\.pdf/ })).toBeInTheDocument()
  })
  it('loads later search results without losing selections from an earlier page', async () => {
    const user = userEvent.setup()
    const first = Array.from({ length: 25 }, (_, index) => ({
      id: `policy-${index}`,
      kind: 'artifact',
      name: `Policy ${index}`,
    }))
    const later = { id: 'late-policy', kind: 'artifact', name: 'Policy after the first page' }
    const { onSubmit } = picker({
      kinds: [
        {
          key: 'artifact',
          label: 'Artifacts',
          glyph: 'doc',
          search: async (_term, offset = 0) => ({
            items: offset === 0 ? first : [later],
            nextOffset: offset === 0 ? 25 : null,
            total: 26,
          }),
        },
      ],
    })
    await user.type(screen.getByRole('searchbox'), 'policy')
    await user.click(await screen.findByRole('checkbox', { name: 'Policy 0' }))
    await user.click(screen.getByRole('button', { name: 'Load more results (25 of 26)' }))
    await user.click(await screen.findByRole('checkbox', { name: later.name }))
    expect(screen.getByRole('checkbox', { name: 'Policy 0' })).toBeChecked()
    expect(screen.queryByRole('button', { name: /Load more results/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Grant 2' }))
    expect(onSubmit).toHaveBeenCalledWith([first[0], later])
  })
  it('retains only unfinished selections after a partial save updates availability', async () => {
    const user = userEvent.setup()
    const submitted = vi.fn()
    function BatchPicker() {
      const [partiallySaved, setPartiallySaved] = useState(false)
      return (
        <ResourcePicker
          open
          title="Add documents"
          kinds={[KINDS[0]!]}
          submitLabel={(count) => `Add ${count}`}
          unavailable={(item) => (partiallySaved && item.id === 'orders' ? 'Already added' : null)}
          onSubmit={async (chosen) => {
            submitted(chosen)
            if (!partiallySaved) {
              setPartiallySaved(true)
              throw new Error('1 of 2 documents were added. Retry the remaining 1.')
            }
          }}
          onDismiss={() => {}}
        />
      )
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <BatchPicker />
      </QueryClientProvider>,
    )
    await user.click(screen.getByRole('checkbox', { name: /Orders/ }))
    await user.click(screen.getByRole('checkbox', { name: /Leads/ }))
    await user.click(screen.getByRole('button', { name: 'Add 2' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('1 of 2 documents were added.')
    await user.click(await screen.findByRole('button', { name: 'Add 1' }))
    expect(
      submitted.mock.calls.map(([items]) => items.map((item: { id: string }) => item.id)),
    ).toEqual([['orders', 'leads'], ['leads']])
  })
})
