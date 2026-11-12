import { Button } from '@keboola/design'
import { StateView } from '../../patterns/StateView'

export function NoMatches({ term, onClear }: { term?: string; onClear: () => void }) {
  const words = term?.trim()
  return (
    <StateView
      state="nothing_found"
      message={
        words
          ? `No agents match “${words}”. Try fewer or different words.`
          : 'No agents match these filters.'
      }
      action={
        <Button type="button" variant="secondary" onClick={onClear}>
          {words ? 'Clear search' : 'Clear filters'}
        </Button>
      }
    />
  )
}
