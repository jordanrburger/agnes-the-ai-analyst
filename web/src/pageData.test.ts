import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { pageBootstrap } from './pageData'

const BOOT: Bootstrap = {
  user: { id: '1', email: 'u@example.com', name: 'U', is_admin: false },
  csrf_token: 'tok',
  instance: { name: 'Agnes', brand: 'Agnes' },
  route: '/',
  routes: [{ path: '/settings/profile', spa: true }],
}

const SETTINGS = {
  memory: true,
  watches: false,
  personal_agent: false,
  personal_agent_href: '/me/artifact-updates',
  inbox: true,
}

function answer(body: unknown, status = 200) {
  const fetch = vi.fn(async () => new Response(JSON.stringify(body), { status }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

const load = (loaded: Map<string, Partial<Bootstrap>>, pathname: string, search = '') =>
  pageBootstrap(BOOT, createApiClient('tok', 'http://localhost'), loaded, pathname, search)

afterEach(() => vi.unstubAllGlobals())

describe('pageBootstrap', () => {
  it('asks the API for what the page needs, once per visit to its section', async () => {
    const fetch = answer(SETTINGS)
    const loaded = new Map()
    expect((await load(loaded, '/settings/profile')).settings).toEqual(SETTINGS)
    await load(loaded, '/settings/notifications')
    expect(fetch).toHaveBeenCalledTimes(1)
    expect((await load(loaded, '/library')).settings).toBeUndefined()
    await load(loaded, '/settings/profile')
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it('leaves out an answer that is not the shape the page reads', async () => {
    answer({ items: [] })
    expect((await load(new Map(), '/settings/profile')).settings).toBeUndefined()
  })

  it('keeps an Artifact answer whose host and assistant limit are unset', async () => {
    const artifacts = {
      web_editor: false,
      editor_assistant: { enabled: false, configured: false, max_document_chars: null },
      edit_prompt: 'p',
      static_previews: false,
      public_links: true,
      default_visibility: 'instance',
      host: null,
      origin: null,
      apps: false,
      metric_governance: false,
    }
    answer(artifacts)
    const loaded = await pageBootstrap(
      { ...BOOT, routes: [{ path: '/artifacts', spa: true, guard: 'artifacts' }] },
      createApiClient('tok', 'http://localhost'),
      new Map(),
      '/artifacts',
      '',
    )
    expect(loaded.artifacts).toEqual(artifacts)
  })

  it('turns a from_chat session into the way back to the conversation', async () => {
    answer({})
    expect((await load(new Map(), '/library', '?from_chat=chat_abc-1')).chat_return).toEqual({
      href: '/chat?session=chat_abc-1',
      label: 'Conversation',
    })
    expect(
      (await load(new Map(), '/library', '?from_chat=https://evil.example')).chat_return,
    ).toBeUndefined()
  })
})
