import { QueryClient } from '@tanstack/react-query'
import { waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { IDENTITY_CHANNEL, watchIdentity } from './identityChange'

const cached = (client: QueryClient, id: string) => {
  client.setQueryData(['chat', 'history', id], { items: [`${id} transcript`] })
}

describe('an identity change in another tab', () => {
  it('drops the previous identity’s cached transcripts', async () => {
    const client = new QueryClient()
    cached(client, 'Y')
    const stop = watchIdentity(client, () => 'agnes_ident=alice')
    const other = new BroadcastChannel(IDENTITY_CHANNEL)
    other.postMessage({ type: 'changed' })
    await waitFor(() => expect(client.getQueryData(['chat', 'history', 'Y'])).toBeUndefined())
    other.close()
    stop()
  })

  it('drops them when the identity cookie changed while the tab was away', () => {
    const client = new QueryClient()
    let cookie = 'agnes_ident=alice'
    const stop = watchIdentity(client, () => cookie)
    cached(client, 'Y')
    cookie = 'agnes_ident=bob'
    window.dispatchEvent(new Event('focus'))
    expect(client.getQueryData(['chat', 'history', 'Y'])).toBeUndefined()
    stop()
  })
})
