import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { useBuilderVoice } from './useBuilderVoice'

function Harness({ enabled }: { enabled: boolean }) {
  return <>{useBuilderVoice(createApiClient('', 'http://localhost'), enabled)}</>
}

describe('builder voice presence', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('restores a phone call in progress as a presence bar when the page opens', async () => {
    vi.stubGlobal(
      'WebSocket',
      vi.fn(() => ({ close: vi.fn(), addEventListener: vi.fn() })),
    )
    vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
      const path = new URL(new Request(input).url).pathname
      const body =
        path === '/api/v1/voice/calls/current'
          ? { call_id: 'c1', channel: 'phone', state: 'connected', agent_name: 'Support line' }
          : {}
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })
    render(<Harness enabled />)
    expect(await screen.findByText('Support line')).toBeInTheDocument()
  })

  it('stays silent when calls are off on the instance', () => {
    const fetchSpy = vi.fn()
    vi.stubGlobal('fetch', fetchSpy)
    render(<Harness enabled={false} />)
    expect(fetchSpy).not.toHaveBeenCalled()
  })
})
