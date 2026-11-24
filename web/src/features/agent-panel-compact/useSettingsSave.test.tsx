import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentSettings, CompactPanelApi, SettingField } from './api'
import { settingsKey, useSettingsSave } from './useSettingsSave'

const undoActions: Array<() => void> = []

vi.mock('../../patterns/toast', () => ({
  toast: (_text: string, _kind: string, options?: { action?: { onClick: () => void } }) => {
    if (options?.action) undoActions.push(options.action.onClick)
    return () => undefined
  },
}))

const settings = (overrides: Partial<AgentSettings> = {}): AgentSettings => ({
  name: 'Scout',
  role: 'Finds leads',
  instructions: 'x',
  boundPath: null,
  asksBefore: { level: null, effective: 'ask', limit: 'except_critical' },
  ...overrides,
})

interface Pending {
  field: SettingField
  value: AgentSettings
  resolve: () => void
}

const deferredApi = () => {
  const pending: Pending[] = []
  const writes: Array<{ field: SettingField; value: AgentSettings }> = []
  const api = {
    saveSetting: (_id: string, field: SettingField, value: AgentSettings) =>
      new Promise<AgentSettings>((resolve) => {
        pending.push({
          field,
          value,
          resolve: () => {
            writes.push({ field, value })
            resolve(value)
          },
        })
      }),
  } as unknown as CompactPanelApi
  return { api, pending, writes }
}

const mount = (api: CompactPanelApi, start: AgentSettings) => {
  const client = new QueryClient()
  client.setQueryData(settingsKey('a'), start)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(() => useSettingsSave(api, 'a', () => undefined), { wrapper })
  return { client, save: result }
}

beforeEach(() => {
  undoActions.length = 0
})

describe('useSettingsSave', () => {
  it('restores the value in place when the queued save actually ran, not when it was queued', async () => {
    const { api, pending, writes } = deferredApi()
    const current = settings({ name: 'A' })
    const { save } = mount(api, current)

    let first: Promise<unknown> = Promise.resolve()
    act(() => {
      first = save.current('name', { ...current, name: 'B' })
    })
    await waitFor(() => expect(pending).toHaveLength(1))
    act(() => pending[0]?.resolve())
    await act(() => first)
    expect(undoActions).toHaveLength(1)

    act(() => undoActions[0]?.())
    await waitFor(() => expect(pending).toHaveLength(2))
    let second: Promise<unknown> = Promise.resolve()
    act(() => {
      second = save.current('name', { ...current, name: 'C' })
    })
    act(() => pending[1]?.resolve())
    await waitFor(() => expect(pending).toHaveLength(3))
    act(() => pending[2]?.resolve())
    await act(() => second)

    expect(writes.map((w) => w.value.name)).toEqual(['B', 'A', 'C'])
    act(() => undoActions[1]?.())
    await waitFor(() => expect(pending).toHaveLength(4))
    expect(pending[3]?.field).toBe('name')
    expect(pending[3]?.value.name).toBe('A')
  })

  it.each([
    ['the limit the save answered with still allows it', 'everything', 1],
    ['the limit the save answered with is lower', 'except_critical', 0],
  ] as const)('offers Undo of an override only when %s', async (_case, savedLimit, undoOffered) => {
    const requestLimit = savedLimit === 'everything' ? 'except_critical' : 'everything'
    const api = {
      saveSetting: async (_id: string, _field: SettingField, value: AgentSettings) =>
        settings({ ...value, asksBefore: { level: 'ask', effective: 'ask', limit: savedLimit } }),
    } as unknown as CompactPanelApi
    const start = settings({
      asksBefore: { level: 'everything', effective: 'everything', limit: requestLimit },
    })
    const { save } = mount(api, start)

    await act(() =>
      save.current(
        'asksBefore',
        settings({ asksBefore: { level: 'ask', effective: 'ask', limit: requestLimit } }),
      ),
    )

    expect(undoActions).toHaveLength(undoOffered)
  })

  it('saves a field on its own and Undo writes the earlier value back', async () => {
    const field = 'role'
    const changed = settings({ role: 'Writes reports' })
    const { api, pending } = deferredApi()
    const start = settings()
    const { client, save } = mount(api, start)

    let saving: Promise<unknown> = Promise.resolve()
    act(() => {
      saving = save.current(field, changed)
    })
    await waitFor(() => expect(pending).toHaveLength(1))
    expect(pending[0]?.field).toBe(field)
    act(() => pending[0]?.resolve())
    await act(() => saving)
    expect(client.getQueryData<AgentSettings>(settingsKey('a'))?.[field]).toEqual(changed[field])

    act(() => undoActions[0]?.())
    await waitFor(() => expect(pending).toHaveLength(2))
    expect(pending[1]?.field).toBe(field)
    expect(pending[1]?.value[field]).toEqual(start[field])
    act(() => pending[1]?.resolve())
    await waitFor(() =>
      expect(client.getQueryData<AgentSettings>(settingsKey('a'))?.[field]).toEqual(start[field]),
    )
  })
})
