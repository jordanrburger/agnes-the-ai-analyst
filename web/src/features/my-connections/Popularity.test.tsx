import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Popularity } from './Popularity'

describe('Popularity', () => {
  it('invites the first users when the count is hidden', () => {
    render(<Popularity count={null} max={10} />)
    expect(screen.getByText('Be one of the first to try it')).toBeInTheDocument()
  })
})
