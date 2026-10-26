import { TooltipProvider } from '@keboola/design'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FiltersApi } from './api'
import {
  ARTIFACT_EXAMPLES,
  ARTIFACTS_GUIDE_KEYWORD,
  ArtifactExamplesButton,
  examplesFor,
  useArtifactsGuide,
} from './ArtifactExamples'

beforeEach(() => {
  document.documentElement.dataset.look = 'next'
})

afterEach(() => {
  vi.restoreAllMocks()
  delete document.documentElement.dataset.look
})

async function openExamples() {
  render(
    <TooltipProvider>
      <ArtifactExamplesButton guide={{ id: 'g1', title: 'Tour' }} apps />
    </TooltipProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'What can you make here?' }))
  return screen.findByRole('dialog', { name: 'What can you make here?' })
}

const walkthroughLinks = (dialog: HTMLElement) =>
  within(dialog)
    .queryAllByRole('link')
    .filter((link) => link.getAttribute('href') === '/artifacts/g1')

describe('ArtifactExamplesButton', () => {
  it('opens on the first situation and copies the prompt of the one chosen', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const dialog = await openExamples()
    const radios = within(dialog).getAllByRole('radio')
    expect(radios[0]).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(radios[1]!)
    fireEvent.click(within(dialog).getByRole('button', { name: /Copy prompt/ }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(ARTIFACT_EXAMPLES[1]!.prompt))
  })

  it('links the walkthrough from a situation that uses it and not from one that does not', async () => {
    const dialog = await openExamples()
    const radios = within(dialog).getAllByRole('radio')
    const withGuide = ARTIFACT_EXAMPLES.findIndex((example) => example.showsGuide)
    const without = ARTIFACT_EXAMPLES.findIndex((example) => !example.showsGuide)
    fireEvent.click(radios[withGuide]!)
    expect(walkthroughLinks(dialog)).not.toHaveLength(0)
    fireEvent.click(radios[without]!)
    expect(walkthroughLinks(dialog)).toHaveLength(0)
  })
})

describe('ArtifactExamplesButton on the classic look', () => {
  it('keeps the original examples', async () => {
    delete document.documentElement.dataset.look
    render(
      <TooltipProvider>
        <ArtifactExamplesButton guide={{ id: 'g1', title: 'Tour' }} apps />
      </TooltipProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'What can artifacts do?' }))
    expect(await screen.findByRole('dialog', { name: 'What can artifacts do?' })).toBeVisible()
  })
})

describe('examplesFor', () => {
  it('offers the app situations only where apps are on', () => {
    expect(examplesFor(true).some((example) => example.kind === 'app')).toBe(true)
    expect(examplesFor(false).every((example) => example.kind === 'page')).toBe(true)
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
