import { act, renderHook, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { ChatApi } from './api'
import { useLibrarySaves } from './useLibrarySaves'

vi.mock('../../patterns/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

it('reports a saved file whose name has a line break', async () => {
  const client = {
    saveFile: vi.fn(async () => ({ library_url: '/library/x' })),
  } as unknown as ChatApi
  const { result } = renderHook(() => useLibrarySaves(client, 'chat-1'))
  const file = { path: 'outputs/odd\nname.md', name: 'odd\nname.md', size_bytes: 4 }
  act(() => result.current.save(file, 'chip'))
  await waitFor(() =>
    expect(result.current.entries).toEqual([
      {
        path: 'outputs/odd\nname.md',
        stamp: 'size:4',
        state: { status: 'saved', url: '/library/x' },
      },
    ]),
  )
})
