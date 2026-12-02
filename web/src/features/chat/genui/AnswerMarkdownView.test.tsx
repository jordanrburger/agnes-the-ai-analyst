import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnswerMarkdown } from '../AnswerMarkdown'

const view = '{"blocks":[{"type":"note","text":"Drawn as a view"}]}'

describe('AnswerMarkdown with a view', () => {
  it('draws a view written right after text, with no blank line', () => {
    render(
      <TooltipProvider>
        <AnswerMarkdown
          text={`Here it is:\n\`\`\`agnes-view\n${view}\n\`\`\`\nAnd after.\n\nMore text.`}
          streaming={false}
        />
      </TooltipProvider>,
    )
    expect(screen.getByText('Drawn as a view')).toBeInTheDocument()
    expect(screen.queryByText(/"type"/)).not.toBeInTheDocument()
  })
})
