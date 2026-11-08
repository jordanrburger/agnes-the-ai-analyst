import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { AgentSettings, CompactPanelApi, SettingsPatch } from './api'
import { settingsKey, useSettingsSave } from './useSettingsSave'

const undoActions: Array<() => void> = []

vi.mock('../../patterns/toast', () => ({
  toast: (_text: string, _kind: string, options?: { action?: { onClick: () => void } }) => {
    if (options?.action) undoActions.push(options.action.onClick)
    return () => undefined
  },
}))

const settingsWithCap = (tokenCap: number | null): AgentSettings => ({
  instructions: 'x',
  tokenCap,
  boundPath: null,
})

describe('useSettingsSave undo baseline', () => {
  it('restores the value in place when the queued save actually ran, not when it was queued', async () => {
    const pending: Array<{ patch: SettingsPatch; resolve: () => void }> = []
    const writes: SettingsPatch[] = []
    const api = {
      saveSettings: (_id: string, patch: SettingsPatch) =>
        new Promise<AgentSettings>((resolve) => {
          pending.push({
            patch,
            resolve: () => {
              writes.push(patch)
              resolve(
                settingsWithCap('token_budget_monthly' in patch ? patch.token_budget_monthly : null),
              )
            },
          })
        }),
    } as unknown as CompactPanelApi
    const client = new QueryClient()
    client.setQueryData(settingsKey('a'), settingsWithCap(10))
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const { result } = renderHook(() => useSettingsSave(api, 'a', () => undefined), { wrapper })
    const current = settingsWithCap(10)

    let first: Promise<unknown> = Promise.resolve()
    act(() => {
      first = result.current('tokenCap', { ...current, tokenCap: 20 })
    })
    await waitFor(() => expect(pending).toHaveLength(1))
    act(() => pending[0]?.resolve())
    await act(() => first)
    expect(undoActions).toHaveLength(1)

    act(() => undoActions[0]?.())
    await waitFor(() => expect(pending).toHaveLength(2))
    let second: Promise<unknown> = Promise.resolve()
    act(() => {
      second = result.current('tokenCap', { ...current, tokenCap: 30 })
    })
    act(() => pending[1]?.resolve())
    await waitFor(() => expect(pending).toHaveLength(3))
    act(() => pending[2]?.resolve())
    await act(() => second)

    expect(writes.map((p) => ('token_budget_monthly' in p ? p.token_budget_monthly : null))).toEqual([
      20, 10, 30,
    ])
    act(() => undoActions[1]?.())
    await waitFor(() => expect(pending).toHaveLength(4))
    expect(pending[3]?.patch).toEqual({ token_budget_monthly: 10 })
  })
})
