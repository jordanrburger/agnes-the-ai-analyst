import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi, type PageContext } from './api'
import { useSettingsSections } from './useSettingsSections'

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

const artifactAt = (updated: string, over: Partial<ArtifactDetail> = {}) =>
  ({
    id: 'a1',
    title: 'Doc',
    status: 'draft',
    updated_at: updated,
    presentation: 'available',
    reader_menu: true,
    chat_enabled: false,
    chat_agent_id: null,
    chat_suggested_questions: [],
    ...over,
  }) as unknown as ArtifactDetail

const CONTEXT = {
  level: 'owner',
  chat_switch: true,
  chat_agent_options: [
    { value: '', label: 'None' },
    { value: 'agent-1', label: 'Helper (helper)' },
  ],
  reader_menu_items: [],
  remind_agent_ref: '',
} as unknown as PageContext

function SettingsHarness({
  client,
  load,
}: {
  client: ArtifactDetailApi
  load: () => Promise<ArtifactDetail>
}) {
  const settings = useSettingsSections(client, 'a1')
  const page = useQuery({
    queryKey: KEYS.detail('a1'),
    queryFn: async () => ({ artifact: await load(), context: CONTEXT }),
  })
  if (!page.data) return null
  return (
    <>
      {settings.sections(page.data.artifact, page.data.context, 'FAI').map((section) => (
        <section key={section.id}>{section.body}</section>
      ))}
    </>
  )
}

function askSection() {
  const form = screen.getByRole('form', { name: 'Ask FAI' })
  return {
    form,
    toggle: within(form).getByRole('switch', { name: /Ask FAI on this document/ }),
    agent: within(form).getByRole('combobox', { name: /Agent/ }),
  }
}

describe('artifact settings save', () => {
  it('keeps the saved Ask FAI values between the save and the page refetch', async () => {
    const user = userEvent.setup()
    const patch = deferred<unknown>()
    const refetch = deferred<ArtifactDetail>()
    let loads = 0
    const load = () => {
      loads += 1
      return loads === 1 ? Promise.resolve(artifactAt('2026-11-01T00:00:00Z')) : refetch.promise
    }
    const client = { updateSettings: () => patch.promise } as unknown as ArtifactDetailApi
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <SettingsHarness client={client} load={load} />
      </QueryClientProvider>,
    )
    await screen.findByRole('form', { name: 'Ask FAI' })
    await user.click(askSection().toggle)
    await user.click(askSection().agent)
    await user.click(await screen.findByRole('option', { name: 'Helper (helper)' }))
    await user.click(within(askSection().form).getByRole('button', { name: 'Save' }))

    await act(async () => {
      patch.resolve({})
      await patch.promise
    })
    await waitFor(() => expect(loads).toBe(2))
    expect(askSection().toggle).toBeChecked()
    expect(askSection().agent).toHaveTextContent('Helper (helper)')

    await act(async () => {
      refetch.resolve(
        artifactAt('2026-11-01T00:00:05Z', { chat_enabled: true, chat_agent_id: 'agent-1' }),
      )
      await refetch.promise
    })
    expect(askSection().toggle).toBeChecked()
    expect(askSection().agent).toHaveTextContent('Helper (helper)')
  })
})
