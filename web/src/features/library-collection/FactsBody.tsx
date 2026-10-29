import { Badge } from '@keboola/design'
import { ListRow, Pager, StatusMark } from '../../patterns'
import type { CollectionFactsSection } from './types'

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export const FactsBody = ({ section }: { section: CollectionFactsSection }) => (
  <div className="tw:flex tw:flex-col tw:gap-3">
    {section.type_counts.length > 0 && (
      <p className="tw:m-0 tw:flex tw:flex-wrap tw:gap-1.5">
        {section.type_counts.map((label) => (
          <Badge key={label} color="gray-inverse">
            {label}
          </Badge>
        ))}
      </p>
    )}
    <ul className="tw:m-0 tw:list-none tw:p-0">
      {section.facts.map((fact, index) => (
        <li key={`${fact.type_label}-${fact.name}-${index}`}>
          <ListRow
            interactive={false}
            title={fact.name}
            sub={fact.type_label}
            meta={`${plural(fact.claim_count, 'claim')} · ${plural(fact.quote_count, 'quote')}${
              fact.revealed ? ' · corrected by an admin' : ''
            }`}
          />
          {fact.conflicts.map((conflict) => (
            <div key={conflict.key_label} className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
              <StatusMark
                tone="needs-you"
                label={`"${conflict.key_label}" disagrees across documents`}
              />
              <ul className="tw:m-0 tw:pl-5">
                {conflict.entries.map((entry, i) => (
                  <li key={i}>
                    <strong>{entry.value}</strong> — {entry.document_name}
                    {entry.document_date ? ` (${entry.document_date})` : ''}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </li>
      ))}
    </ul>
    <Pager
      label="Facts pages"
      param="facts_page"
      page={section.page}
      range={{ total: section.total, pageSize: section.page_size, noun: 'facts' }}
    />
    {section.review_items.length > 0 && (
      <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
        <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Review items</h3>
        {section.review_items.map((text, i) => (
          <StatusMark key={i} tone="needs-you" label={text} />
        ))}
      </div>
    )}
  </div>
)
