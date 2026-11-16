import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ProseInline } from './ProseInline'

describe('ProseInline', () => {
  it('renders Markdown instead of its raw characters', () => {
    const { container } = render(<ProseInline source={'**No ledger** and `is_bench`'} />)
    expect(container.querySelector('strong')?.textContent).toBe('No ledger')
    expect(container.querySelector('code')?.textContent).toBe('is_bench')
    expect(container.textContent).not.toContain('**')
  })

  it('turns a heading into bold text, not a heading', () => {
    render(<ProseInline source={'# Big\n\nbody'} />)
    expect(screen.queryByRole('heading')).not.toBeInTheDocument()
    expect(screen.getByText('Big').tagName).toBe('STRONG')
  })

  it('never renders an image, so nothing is fetched from outside', () => {
    const { container } = render(
      <ProseInline
        source={
          '![tracker](https://evil.example/leak.png)\n\n<img src="https://evil.example/x" onerror="alert(1)">'
        }
      />,
    )
    expect(container.querySelector('img')).toBeNull()
    expect(container.innerHTML).not.toContain('evil.example/leak')
    expect(container.querySelector('[onerror]')).toBeNull()
  })

  it('draws a same-origin image only when sameOriginImages is set, never an off-origin one', () => {
    const source = '![orb](/static/img/agnes-orb.png)\n\n![tracker](https://evil.example/leak.png)'
    const plain = render(<ProseInline source={source} />)
    expect(plain.container.querySelector('img')).toBeNull()
    plain.unmount()
    const { container } = render(<ProseInline source={source} sameOriginImages />)
    const images = [...container.querySelectorAll('img')]
    expect(images.map((image) => image.getAttribute('src'))).toEqual(['/static/img/agnes-orb.png'])
  })

  it('does not turn raw HTML into elements', () => {
    const { container } = render(
      <ProseInline source={'<script>window.pwned = 1</script><b onclick="x()">raw</b> text'} />,
    )
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('[onclick]')).toBeNull()
  })

  it('drops a javascript: link target and opens real links safely', () => {
    render(<ProseInline source={'[bad](javascript:alert(1)) and [good](https://example.com/a)'} />)
    const hrefs = screen.queryAllByRole('link').map((link) => link.getAttribute('href'))
    expect(hrefs).toEqual(['https://example.com/a'])
    expect(screen.getByText(/^bad and/)).toBeInTheDocument()
    const good = screen.getByRole('link', { name: 'good' })
    expect(good).toHaveAttribute('rel', 'noopener noreferrer')
    expect(good).toHaveAttribute('target', '_blank')
  })
})
