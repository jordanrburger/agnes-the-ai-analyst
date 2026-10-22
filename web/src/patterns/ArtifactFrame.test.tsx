import { act, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ArtifactFrame, EMBED_GATE_MESSAGE } from './ArtifactFrame'

describe('ArtifactFrame', () => {
  it('frames the URL that load resolves', async () => {
    const { container } = render(
      <ArtifactFrame
        title="Q3 review"
        seed="a"
        loadKey="1"
        load={() => Promise.resolve('https://reader.example/p/x/v/1/embed?c=k')}
      />,
    )
    await waitFor(() =>
      expect(container.querySelector('iframe')?.getAttribute('src')).toBe(
        'https://reader.example/p/x/v/1/embed?c=k',
      ),
    )
    expect(container.querySelector('iframe')?.getAttribute('sandbox')).toBe('allow-scripts')
  })

  it('says so and offers Open when nothing can be framed', async () => {
    render(
      <ArtifactFrame
        title="Q3 review"
        seed="a"
        loadKey="1"
        openHref="https://reader.example/p/x"
        load={() => Promise.resolve(null)}
      />,
    )
    expect(await screen.findByText('The preview couldn’t load here.')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Open' }).getAttribute('href')).toBe(
      'https://reader.example/p/x',
    )
  })

  it('turns the reader gate into a sign-in hint', async () => {
    const { container } = render(
      <ArtifactFrame
        title="Q3 review"
        seed="a"
        loadKey="1"
        load={() => Promise.resolve('https://reader.example/p/x/v/1/embed')}
      />,
    )
    await waitFor(() => expect(container.querySelector('iframe')).toBeTruthy())
    const frame = container.querySelector('iframe') as HTMLIFrameElement
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: EMBED_GATE_MESSAGE, reason: 'password' },
          source: frame.contentWindow,
        }),
      )
    })
    expect(await screen.findByText(/password-protected/)).toBeTruthy()
  })
})
