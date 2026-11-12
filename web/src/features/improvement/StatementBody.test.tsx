import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StatementBody } from './StatementBody'

describe('StatementBody', () => {
  it('renders neither an image, raw HTML nor a javascript: link from a statement', () => {
    const { container } = render(
      <StatementBody
        statement={
          '![x](https://evil.example/p.png)\n\n<img src=x onerror="alert(1)"><script>1</script>\n\n[go](javascript:alert(1))'
        }
      />,
    )
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('[onerror]')).toBeNull()
    expect(container.innerHTML).not.toContain('evil.example')
    const hrefs = screen.queryAllByRole('link').map((link) => link.getAttribute('href') ?? '')
    expect(hrefs.some((href) => href.startsWith('javascript:'))).toBe(false)
  })

  it('shows a dash for an empty statement', () => {
    render(<StatementBody statement="  " />)
    expect(screen.getByText('–')).toBeInTheDocument()
  })

  it('renders headings as bold text without anchors', () => {
    const { container } = render(<StatementBody statement={'# Title\n\nbody'} />)
    expect(screen.queryByRole('heading')).toBeNull()
    expect(container.querySelector('[id]')).toBeNull()
  })
})
