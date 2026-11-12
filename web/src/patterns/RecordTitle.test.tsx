import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SplitPaneContext } from './PaneHost'
import { RecordTitle, SectionTitle } from './RecordTitle'

describe('RecordTitle', () => {
  it('is the page h1 with its section an h2 when the record stands alone', () => {
    render(
      <>
        <RecordTitle variant="bar">Weekly revenue digest</RecordTitle>
        <SectionTitle variant="lead">Finance gets the agent</SectionTitle>
      </>,
    )
    expect(
      screen.getByRole('heading', { level: 1, name: 'Weekly revenue digest' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { level: 2, name: 'Finance gets the agent' }),
    ).toBeInTheDocument()
  })

  it('steps down one level beside a list, under the list title', () => {
    render(
      <SplitPaneContext.Provider value={true}>
        <RecordTitle variant="bar">Weekly revenue digest</RecordTitle>
        <SectionTitle variant="lead">Finance gets the agent</SectionTitle>
      </SplitPaneContext.Provider>,
    )
    expect(
      screen.getByRole('heading', { level: 2, name: 'Weekly revenue digest' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { level: 3, name: 'Finance gets the agent' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull()
  })
})
