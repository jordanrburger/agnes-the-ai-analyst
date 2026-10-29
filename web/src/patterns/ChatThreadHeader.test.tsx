import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { ChatThreadHeader } from './ChatThread'

it('calls the title handler when the title is clicked', async () => {
  const onTitleClick = vi.fn()
  render(<ChatThreadHeader title="Scout" chip={null} onTitleClick={onTitleClick} />)
  await userEvent.click(screen.getByRole('button'))
  expect(onTitleClick).toHaveBeenCalledOnce()
})
