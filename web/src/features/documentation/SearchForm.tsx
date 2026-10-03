import type { FormEvent } from 'react'
import { Button, SearchInput } from '@keboola/design'

type Props = {
  value: string
  onValueChange: (value: string) => void
  onSubmit: () => void
}

export function SearchForm({ value, onValueChange, onSubmit }: Props) {
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    onSubmit()
  }
  return (
    <form className="index-toolbar" role="search" onSubmit={submit}>
      <SearchInput
        type="search"
        className="index-toolbar__search"
        aria-label="Search the documentation"
        placeholder="Search the documentation"
        autoComplete="off"
        value={value}
        disableDebounce
        onValueChange={onValueChange}
      />
      <Button type="submit" variant="secondary">
        Search
      </Button>
    </form>
  )
}
