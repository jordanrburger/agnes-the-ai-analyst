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
    expect(screen.getByRole('link', { name: /^the report\b/ })).toBeTruthy()
  })
})

describe('AnswerMarkdown raw inline SVG charts', () => {
  const MATPLOTLIB = [
    '<?xml version="1.0" encoding="utf-8" standalone="no"?>',
    '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">',
    '<!-- Created with matplotlib (https://matplotlib.org/) -->',
    '<svg xmlns:xlink="http://www.w3.org/1999/xlink" width="460.8pt" height="345.6pt" viewBox="0 0 460.8 345.6" xmlns="http://www.w3.org/2000/svg" version="1.1">',
    ' <g id="figure_1">',
    '  <rect id="bar_0" x="10" y="20" width="40" height="300" style="fill: #1f77b4"/>',
    '  <text x="10" y="340">Jul</text>',
    ' </g>',
    '</svg>',
  ].join('\n')

  const mountAnswer = (text: string, streaming = false, rawSvg = true) =>
    render(
      <TooltipProvider>
        <AnswerMarkdown text={text} streaming={streaming} rawSvg={rawSvg} />
      </TooltipProvider>,
    ).container

  it('draws a matplotlib document with a prolog as the chart', () => {
    const container = mountAnswer(`Revenue by month:\n\n${MATPLOTLIB}\n\nJuly led.`)
    expect(container.querySelector('svg rect[height="300"]')).not.toBeNull()
    expect(container.textContent).not.toContain('<svg')
    expect(container.querySelector('svg[viewBox]')).toHaveAttribute('width', '100%')
    expect(screen.getByText('July led.')).toBeTruthy()
  })

  it('leaves a document still streaming in as it was', () => {
    const container = mountAnswer(MATPLOTLIB.slice(0, MATPLOTLIB.indexOf('</g>')), true)
    expect(container.querySelector('svg rect[height="300"]')).toBeNull()
  })

  it('leaves a document sharing its block with prose as it was', () => {
    const container = mountAnswer(`Here it is:\n${MATPLOTLIB}\nas promised.`)
    expect(container.querySelector('svg rect[height="300"]')).toBeNull()
  })

  it('draws nothing raw outside an answer', () => {
    const container = mountAnswer(MATPLOTLIB, false, false)
    expect(container.querySelector('svg rect[height="300"]')).toBeNull()
  })

  it('strips scripts and handlers like a fenced chart', () => {
    const hostile = MATPLOTLIB.replace(
      ' <g id="figure_1">',
      ' <script>window.pwned = 1</script>\n <g id="figure_1" onload="window.pwned = 1">',
    )
    const container = mountAnswer(hostile)
    expect(container.querySelector('svg rect[height="300"]')).not.toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('[onload]')).toBeNull()
  })
})

describe('AnswerMarkdown inline icons', () => {
  it('draws the icon of a token closed with bold markers instead of printing it', () => {
    const container = mount('### `icon:list-checks** Co zbývá\n\nDvě věci.', false)
    expect(container.textContent).not.toContain('icon:')
    expect(container.textContent).not.toContain('**')
    expect(container.querySelector('h3 svg')).not.toBeNull()
    expect(screen.getByRole('heading', { name: 'Co zbývá' })).toBeTruthy()
  })
})
