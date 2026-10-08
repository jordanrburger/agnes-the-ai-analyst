import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

function mount(kind: 'curated' | 'flea') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const route = `/marketplace/guide/${kind}`
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route,
    routes: [
      { path: '/marketplace/guide/curated', spa: true },
      { path: '/marketplace/guide/flea', spa: true },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [route] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/marketplace/guide/curated', () => {
  it('walks the curator handoff in three numbered steps with the brand named', async () => {
    mount('curated')
    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Submit a skill or plugin to Curated Marketplace',
      }),
    ).toBeInTheDocument()
    const steps = document.querySelectorAll('.prose-view__steps > li')
    expect(steps).toHaveLength(3)
    expect(steps[0]).toHaveTextContent('Find a Curator.')
    expect(screen.getByText(/ask the Acme Data Analyst platform team/)).toBeInTheDocument()
  })

  it('offers the Flea Market fast path and a way back to the Curated tab', async () => {
    mount('curated')
    await screen.findByText('Want it live in minutes instead of days?')
    const fastPaths = screen.getAllByRole('link', { name: 'Submit a skill to Flea Market →' })
    expect(fastPaths).toHaveLength(2)
    for (const link of fastPaths) expect(link).toHaveAttribute('href', '/marketplace/guide/flea')
    expect(screen.getByRole('link', { name: /Back to Curated Marketplace/ })).toHaveAttribute(
      'href',
      '/marketplace?tab=curated',
    )
  })
})

describe('/marketplace/guide/flea', () => {
  it('walks the self-service upload in four numbered steps and links the upload form', async () => {
    mount('flea')
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Upload to Flea Market' }),
    ).toBeInTheDocument()
    expect(document.querySelectorAll('.prose-view__steps > li')).toHaveLength(4)
    expect(screen.getByRole('link', { name: '+ Upload to Flea Market' })).toHaveAttribute(
      'href',
      '/store/new',
    )
    expect(screen.getByRole('link', { name: 'format guide' })).toHaveAttribute(
      'href',
      '/marketplace/format-guide',
    )
    expect(screen.getByRole('link', { name: 'How curated publishing works →' })).toHaveAttribute(
      'href',
      '/marketplace/guide/curated',
    )
    expect(screen.getByRole('link', { name: /Back to Flea Market/ })).toHaveAttribute(
      'href',
      '/marketplace?tab=flea',
    )
    expect(screen.queryByText('Want it live in minutes instead of days?')).not.toBeInTheDocument()
  })
})
