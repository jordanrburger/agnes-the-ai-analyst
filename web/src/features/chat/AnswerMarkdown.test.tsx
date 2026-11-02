import { render, screen, waitFor } from '@testing-library/react'
import { TooltipProvider } from '@keboola/design'
import { describe, expect, it } from 'vitest'
import { AnswerMarkdown } from './AnswerMarkdown'
import { StreamSealingContext } from './streamSealing'

const FLINT_SPEC = JSON.stringify({
  data: {
    values: [
      { month: 'Jul', revenue: 120 },
      { month: 'Aug', revenue: 90 },
    ],
  },
  semantic_types: { month: 'Category', revenue: 'Amount' },
  chart_spec: {
    chartType: 'Bar Chart',
    title: 'Revenue per month',
    encodings: { x: { field: 'month' }, y: { field: 'revenue' } },
  },
})

const ANSWER = `Revenue held up until August:\n\n\`\`\`flint\n${FLINT_SPEC}\n\`\`\`\n\n## Conclusion\n\nAugust was weakest.`

const mount = (text: string, streaming: boolean) =>
  render(
    <TooltipProvider>
      <AnswerMarkdown text={text} streaming={streaming} />
    </TooltipProvider>,
  ).container

describe('AnswerMarkdown flint charts', () => {
  it('draws a flint fence as a chart, not as code', async () => {
    const container = mount(ANSWER, false)
    await waitFor(() => expect(container.querySelector('svg')).not.toBeNull(), { timeout: 10000 })
    expect(container.textContent).not.toContain('"chartType"')
    expect(screen.getByText('Conclusion')).toBeTruthy()
  })

  it('withholds a half-written flint fence while streaming', () => {
    const container = mount(ANSWER.slice(0, ANSWER.indexOf('"semantic_types"')), true)
    expect(container.textContent).not.toContain('"data"')
  })
})

describe('AnswerMarkdown images', () => {
  it.each(['https://evil.example.com/px.png?leak=1', '//evil.example.com/px.png'])(
    'links an image on another host instead of loading it: %s',
    (url) => {
      const container = mount(`Hello\n\n![p](${url})\n\nthere`, false)
      expect(container.querySelector('img')).toBeNull()
      expect(screen.getByRole('link', { name: 'p' })).toHaveAttribute('href', url)
    },
  )

  it('loads an image served by this origin', () => {
    const container = mount('![chart](/api/chat/files/chart.png)', false)
    expect(container.querySelector('img')).toHaveAttribute('src', '/api/chat/files/chart.png')
  })
})

describe('AnswerMarkdown linked images', () => {
  it('keeps the author link and shows an off-host image inside it as text', () => {
    const container = mount('[![preview](https://images.example.com/p.png)](/documents/1)', false)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelectorAll('a')).toHaveLength(1)
    expect(screen.getByRole('link', { name: 'preview' })).toHaveAttribute('href', '/documents/1')
  })
})

describe('AnswerMarkdown diagram images', () => {
  it('drops an off-host image from a mermaid diagram and keeps the diagram', async () => {
    const container = mount(
      '```mermaid\nflowchart LR\n  A@{ img: "https://evil.example.com/px.png?leak=1", h: 80, w: 80 }\n  A --> B[Done]\n```',
      false,
    )
    await waitFor(() => expect(container.querySelector('svg')).not.toBeNull(), { timeout: 10000 })
    expect(container.innerHTML).not.toContain('evil.example.com')
    expect(container.textContent).toContain('Done')
    expect(container.querySelectorAll('svg [style]').length).toBeGreaterThan(0)
  })
})

describe('AnswerMarkdown with block sealing switched off', () => {
  const REFERENCE = 'See [the report][r].\n\nMore text.\n\n[r]: https://example.com/report'

  const mountWith = (sealing: boolean) =>
    render(
      <TooltipProvider>
        <StreamSealingContext.Provider value={sealing}>
          <AnswerMarkdown text={REFERENCE} streaming />
        </StreamSealingContext.Provider>
      </TooltipProvider>,
    )

  it('paints the whole answer at once, so a reference resolves across blocks', () => {
    mountWith(false)
    expect(screen.getByRole('link', { name: 'the report' })).toBeTruthy()
  })
})
