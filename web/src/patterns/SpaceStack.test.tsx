import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SpaceStack } from './SpaceStack'

const cover = (id: string) => ({ id, title: `Doc ${id}` })

describe('SpaceStack', () => {
  it('draws up to three unnamed sheets for the first covers of a space', () => {
    const { container } = render(<SpaceStack covers={['a', 'b', 'c', 'd'].map(cover)} />)
    expect(container.querySelectorAll('.space-folder__paper')).toHaveLength(3)
    expect(container.textContent).not.toContain('Doc')
  })

  it('fills a sheet with the member picture when there is one', () => {
    const { container } = render(
      <SpaceStack
        covers={[{ ...cover('a'), picture: 'data:image/webp;base64,AAAA' }, cover('b')]}
      />,
    )
    const papers = container.querySelectorAll('.space-folder__paper')
    expect(papers[0]?.querySelector('img')).not.toBeNull()
    expect(papers[1]?.querySelector('img')).toBeNull()
  })

  it('draws no covers for a space with no artifacts', () => {
    const { container } = render(<SpaceStack covers={[]} />)
    expect(container.textContent).not.toContain('Doc')
  })
})
