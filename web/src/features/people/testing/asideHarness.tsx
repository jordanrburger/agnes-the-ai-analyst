import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { vi } from 'vitest'
import { SidePanel } from '../../../patterns'
import { usePeopleAside } from '../PersonPanel'

type AsideProps = Parameters<typeof usePeopleAside>[0]

function Host(props: AsideProps) {
  const aside = usePeopleAside(props)
  return (
    <SidePanel
      docked
      open={aside.open}
      onOpenChange={() => undefined}
      title={aside.title}
      subtitle={aside.subtitle}
      bar={aside.bar}
    >
      {aside.content}
    </SidePanel>
  )
}

export function mountAside(props: Partial<AsideProps>) {
  const handlers = {
    onClose: vi.fn(),
    onPick: vi.fn(),
    onPickAgent: vi.fn(),
    onPickUnit: vi.fn(),
    onFilterUnit: vi.fn(),
    onStartChart: vi.fn(),
  }
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Host email={undefined} isAdmin={false} {...handlers} {...props} />
    </QueryClientProvider>,
  )
  return handlers
}
