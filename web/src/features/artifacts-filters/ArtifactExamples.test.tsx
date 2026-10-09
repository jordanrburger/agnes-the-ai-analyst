import { TooltipProvider } from '@keboola/design'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FiltersApi } from './api'
import {
  ARTIFACT_EXAMPLES,
  ARTIFACTS_GUIDE_KEYWORD,
  ArtifactExamples,
  ArtifactExamplesButton,
  useArtifactsGuide,
} from './ArtifactExamples'

const TITLES = [
  'Research your agent presents to you',
  'Meeting prep that becomes the deck',
  'Product research across its lifecycle',
  'A shared space for a team and its agents',
  'A live app on Agnes data',
  'Watch a policy and let an agent react',
]

beforeEach(() => window.localStorage.clear())
afterEach(() => vi.restoreAllMocks())

describe('ArtifactExamples', () => {
  it('lists the six situations in the legacy order', () => {
    expect(ARTIFACT_EXAMPLES.map((e) => e.title)).toEqual(TITLES)
    render(<ArtifactExamples />)
    expect(screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual(TITLES)
  })

  it('renders the full landing with the hero, the empty-view note and the calls to action', () => {
    render(
      <ArtifactExamples
        note="You have not published any artifacts yet."
        host="agnes.example.com"
      />,
    )
    expect(screen.getByText('You have not published any artifacts yet.')).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2 }).textContent).toMatch(/^Turn what you/)
    expect(screen.getByRole('link', { name: /New artifact/ }).getAttribute('href')).toBe(
      '/artifacts?new=1',
    )
    expect(
      screen.getByRole('link', { name: 'Get the Artifacts skills' }).getAttribute('href'),
    ).toBe('/library')
    expect(screen.getByRole('link', { name: 'agnes.example.com/skill' }).getAttribute('href')).toBe(
      'https://agnes.example.com/skill',
    )
  })

  it('leaves the host sentence out when no host is known', () => {
    render(<ArtifactExamples />)
    expect(screen.queryByText(/Other agents can read/)).toBeNull()
  })

  it('opens the examples with the first selected and its prompt beside the list', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(
      <TooltipProvider>
        <ArtifactExamplesButton host="agnes.example.com" />
      </TooltipProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'What can artifacts do?' }))
    const dialog = await screen.findByRole('dialog', { name: 'What can artifacts do?' })
    const radios = within(dialog).getAllByRole('radio')
    expect(radios[0]).toHaveAttribute('aria-checked', 'true')
    expect(radios).toHaveLength(6)
    const [research, meeting] = ARTIFACT_EXAMPLES
    const promptOf = (title: string) => within(dialog).getByLabelText(`Prompt: ${title}`)
    expect(promptOf(research!.title).textContent).toBe(research!.prompt.replace(/[<>]/g, ''))
    expect(promptOf(research!.title).querySelector('mark')?.textContent).toBe('topic')
    expect(within(dialog).getByText(research!.story)).toBeTruthy()
    expect(within(dialog).queryByText(meeting!.story)).toBeNull()
    expect(within(dialog).getByRole('link', { name: 'agnes.example.com/skill' })).toBeTruthy()
    fireEvent.click(radios[1]!)
    expect(promptOf(meeting!.title).textContent).toBe(meeting!.prompt.replace(/[<>]/g, ''))
    expect(within(dialog).getByText(meeting!.story)).toBeTruthy()
    expect(within(dialog).queryByText(research!.story)).toBeNull()
    fireEvent.click(within(dialog).getByRole('button', { name: /Copy prompt/ }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(meeting!.prompt))
  })

  it('opens a Try it dialog with the prompt, the docs link and copies the prompt', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<ArtifactExamples guide={{ id: 'g1', title: 'Artifacts tour' }} />)
    fireEvent.click(
      screen.getByRole('button', { name: 'Try it: Research your agent presents to you' }),
    )
    const dialog = await screen.findByRole('dialog')
    const research = ARTIFACT_EXAMPLES[0]!
    expect(within(dialog).getByText(research.prompt)).toBeTruthy()
    expect(within(dialog).getByText(research.story)).toBeTruthy()
    expect(
      within(dialog)
        .getByRole('link', { name: 'Guide: Publishing artifacts (skill)' })
        .getAttribute('href'),
    ).toBe(research.docs)
    expect(within(dialog).queryByRole('link', { name: /Walkthrough/ })).toBeNull()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Copy prompt' }))
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Copied' })).toBeTruthy())
    expect(writeText).toHaveBeenCalledWith(research.prompt)
  })

  it('links the walkthrough only from the live-app and watch dialogs', async () => {
    render(<ArtifactExamples guide={{ id: 'g1', title: 'Artifacts tour' }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Try it: A live app on Agnes data' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog)
        .getByRole('link', { name: 'Walkthrough: Artifacts tour' })
        .getAttribute('href'),
    ).toBe('/artifacts/g1')
  })

  it('tells the person to copy by hand when the clipboard refuses', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) },
      configurable: true,
    })
    render(<ArtifactExamples />)
    fireEvent.click(
      screen.getByRole('button', { name: 'Try it: Meeting prep that becomes the deck' }),
    )
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Copy prompt' }))
    expect(
      await within(dialog).findByRole('button', { name: 'Select and copy the text' }),
    ).toBeTruthy()
  })
})

describe('useArtifactsGuide', () => {
  it('asks for the newest visible artifact keyworded artifacts-guide', async () => {
    const list = vi.fn().mockResolvedValue({ data: [{ id: 'g1', title: '' }] })
    const api = { list } as unknown as FiltersApi
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const { result } = renderHook(() => useArtifactsGuide(api), { wrapper })
    await waitFor(() => expect(result.current).toEqual({ id: 'g1', title: 'Walkthrough' }))
    expect(list).toHaveBeenCalledWith({ view: 'all', keyword: ARTIFACTS_GUIDE_KEYWORD, limit: 1 })
  })
})
