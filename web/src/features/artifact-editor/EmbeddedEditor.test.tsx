import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { EmbeddedEditor } from './EmbeddedEditor'
import type { EditorHandle } from './host'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useBlocker: () => ({ status: 'idle' }),
  useRouteContext: () => ({
    bootstrap: {
      instance: { brand: 'Agnes', brand_short: 'Agnes' },
      artifacts: {},
      switches: { artifact_agnes_panel: true },
    },
  }),
}))

function respond(extra: Record<string, unknown> = {}) {
  vi.stubGlobal('fetch', async () =>
    Response.json({
      id: 'wc1',
      title: 'Plan',
      markdown: 'Ship the pricing page\n',
      mode: 'document',
      revision: 3,
      artifact_id: 'a1',
      page_id: null,
      draft_pages: [],
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      ...extra,
    }),
  )
}

function mount() {
  const onHandle = vi.fn<(handle: EditorHandle | null) => void>()
  const onLeave = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EmbeddedEditor
        client={createApiClient('csrf', 'http://localhost')}
        workingCopyId="wc1"
        userId="u1"
        host={{ agnesHeld: false, onHandle, onLeave }}
      />
    </QueryClientProvider>,
  )
  return { onHandle, onLeave }
}

afterEach(() => vi.unstubAllGlobals())

describe('the editor inside the artifact page', () => {
  it('hands the page a working handle for the draft', async () => {
    respond()
    const { onHandle } = mount()
    await waitFor(() => expect(onHandle.mock.calls.at(-1)?.[0]).toBeTruthy())
    const handle = onHandle.mock.calls.at(-1)?.[0] as EditorHandle
    expect(handle.revision()).toBe(3)
    await waitFor(async () => expect(await handle.flush()).toBe(true))
  })

  it('sends a draft with unpublished pages back to the editor page', async () => {
    respond({ draft_pages: [{ id: 'p1', title: 'Next', position: 1, revision: 1 }] })
    const { onHandle, onLeave } = mount()
    await waitFor(() => expect(onLeave).toHaveBeenCalledWith('fallback'))
    expect(onHandle.mock.calls.some(([handle]) => handle !== null)).toBe(false)
  })
})
