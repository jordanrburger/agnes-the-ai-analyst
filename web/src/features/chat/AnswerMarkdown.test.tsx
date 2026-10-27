import { render, screen, waitFor } from '@testing-library/react'
import { TooltipProvider } from '@keboola/design'
import { describe, expect, it } from 'vitest'
import { AnswerMarkdown } from './AnswerMarkdown'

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
