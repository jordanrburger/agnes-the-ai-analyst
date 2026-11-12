import { FactStrip, IndexSection, type QueryLike } from '../../patterns'
import {
  ImpactBasisNote,
  impactFacts,
  levelEmpty,
  levelGroups,
  levelRowKey,
  levelRows,
  levelSearchText,
  WorseWithItemsNote,
} from './impact-parts'
import { COMPARED_NODE_COLUMNS, NODE_COLUMNS, slice } from './loop-columns'
import { HELPING_ANCHOR } from './paths'
import type { Impact } from './types'

export interface HelpingSectionsProps {
  impact: QueryLike<Impact>
  failed?: string
  fixShown: boolean
  days: number
  term: string
  onTermChange: (term: string) => void
}

export function HelpingSections({
  impact,
  failed,
  fixShown,
  days,
  term,
  onTermChange,
}: HelpingSectionsProps) {
  return (
    <>
      <IndexSection
        title="Is it helping"
        anchorId={HELPING_ANCHOR}
        meta={`last ${days} days`}
        query={slice(impact, (data) => [data])}
        body={{
          results: ([data]) =>
            data ? (
              <>
                <WorseWithItemsNote impact={data} />
                <ImpactBasisNote impact={data} fixShown={fixShown} />
                <FactStrip label="Is it helping" facts={impactFacts(data, days)} />
              </>
            ) : null,
          messages: { loading: 'Loading impact', empty: 'No impact yet.', failed },
        }}
      />
      <IndexSection
        title="Conversation Themes, Categories and Topics"
        query={slice(impact, levelRows)}
        search={{
          label: 'Search themes, categories and topics',
          placeholder: 'Search themes, categories and topics',
          value: term,
          onChange: onTermChange,
          searchText: levelSearchText,
        }}
        body={{
          columns: impact.data?.honest_numbers ? COMPARED_NODE_COLUMNS : NODE_COLUMNS,
          rowKey: levelRowKey,
          groups: levelGroups,
          messages: {
            loading: 'Loading topics',
            empty: levelEmpty(impact.data),
            failed,
          },
        }}
      />
    </>
  )
}
