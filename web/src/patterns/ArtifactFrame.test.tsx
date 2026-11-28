import { act, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ArtifactFrame } from './ArtifactFrame'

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

  it('keeps the shown page until the next one loads when it swaps', async () => {
    const view = (key: string) => (
      <ArtifactFrame
        title="Q3 review"
        seed="a"
        swap
        loadKey={key}
        load={() => Promise.resolve(`https://reader.example/p/x/w/${key}`)}
      />
    )
    const { container, rerender } = render(view('1'))
    await waitFor(() => expect(container.querySelector('iframe')).toBeTruthy())
    act(() => {
      container.querySelector('iframe')!.dispatchEvent(new Event('load'))
    })
    await waitFor(() =>
      expect(container.querySelector('iframe')?.hasAttribute('data-shown')).toBe(true),
    )
    rerender(view('2'))
    await waitFor(() => expect(container.querySelectorAll('iframe')).toHaveLength(2))
    const [old, fresh] = Array.from(container.querySelectorAll('iframe')) as [
      HTMLIFrameElement,
      HTMLIFrameElement,
    ]
    expect(old.hasAttribute('data-shown')).toBe(true)
    expect(old.hasAttribute('data-leaving')).toBe(true)
    expect(fresh.hasAttribute('data-shown')).toBe(false)
    act(() => {
      fresh.dispatchEvent(new Event('load'))
    })
    await waitFor(() => expect(container.querySelectorAll('iframe')).toHaveLength(1))
    expect(container.querySelector('iframe')?.getAttribute('src')).toBe(
      'https://reader.example/p/x/w/2',
    )
    expect(container.querySelector('iframe')?.hasAttribute('data-shown')).toBe(true)
  })

  it('reloads the plain way when a swap fails, and says so only if that fails too', async () => {
    const answers: Array<() => Promise<string | null>> = [
      () => Promise.resolve('https://reader.example/p/x/w/1'),
      () => Promise.reject(new Error('offline')),
      () => Promise.resolve('https://reader.example/p/x/w/2'),
      () => Promise.resolve(null),
      () => Promise.resolve(null),
    ]
    const view = (key: string) => (
      <ArtifactFrame
        title="Q3 review"
        seed="a"
        swap
        loadKey={key}
        load={() => answers.shift()!()}
      />
    )
    const { container, rerender } = render(view('1'))
    await waitFor(() => expect(container.querySelector('iframe')).toBeTruthy())
    act(() => {
      container.querySelector('iframe')!.dispatchEvent(new Event('load'))
    })
    await waitFor(() =>
      expect(container.querySelector('iframe')?.hasAttribute('data-shown')).toBe(true),
    )
    rerender(view('2'))
    await waitFor(() =>
      expect(container.querySelector('iframe')?.getAttribute('src')).toBe(
        'https://reader.example/p/x/w/2',
      ),
    )
    expect(container.querySelectorAll('iframe')).toHaveLength(1)
    act(() => {
      container.querySelector('iframe')!.dispatchEvent(new Event('load'))
    })
    await waitFor(() =>
      expect(container.querySelector('iframe')?.hasAttribute('data-shown')).toBe(true),
    )
    rerender(view('3'))
    expect(await screen.findByText('The preview couldn’t load here.')).toBeTruthy()
    expect(container.querySelector('iframe')).toBeNull()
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
    await waitFor(() => {
      const frame = container.querySelector('iframe')
      if (frame)
        act(() => {
          window.dispatchEvent(
            new MessageEvent('message', {
              data: { type: 'agnes-artifact-embed-gate', reason: 'password' },
              source: frame.contentWindow,
            }),
          )
        })
      expect(screen.getByText(/password-protected/)).toBeTruthy()
    })
  })

  it('offers Request access instead of Open when the reader gives no access', async () => {
    const { container } = render(
      <ArtifactFrame
        title="Q3 review"
        seed="a"
        loadKey="1"
        openHref="https://reader.example/p/x"
        accessHref="/artifacts-access?share=x"
        load={() => Promise.resolve('https://reader.example/p/x/v/1/embed')}
      />,
    )
    await waitFor(() => expect(container.querySelector('iframe')).toBeTruthy())
    const frame = container.querySelector('iframe')
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes-artifact-embed-gate', reason: 'no_access' },
          source: frame?.contentWindow,
        }),
      )
    })
    const links = await screen.findAllByRole('link')
    expect(links.map((link) => link.getAttribute('href'))).toEqual(['/artifacts-access?share=x'])
  })
})
