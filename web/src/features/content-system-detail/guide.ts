import { record, records, text, texts, type ContentSystemPage } from './model'

const cell = (value: string) => value.replace(/\|/g, '\\|').replace(/\s*\n\s*/g, ' ') || '—'

const list = (items: string[]) => items.map((item) => `- ${item}`).join('\n')

const table = (head: string[], rows: string[][]) =>
  [
    `| ${head.join(' | ')} |`,
    `| ${head.map(() => '---').join(' | ')} |`,
    ...rows.map((row) => `| ${row.map(cell).join(' | ')} |`),
  ].join('\n')

const block = (title: string, body: string) => (body.trim() ? `### ${title}\n\n${body}` : '')

function styleGuide(cs: Record<string, unknown>, page: ContentSystemPage): string[] {
  const sentence = record(cs.sentence)
  const paragraph = record(cs.paragraph)
  const limits = [
    text(sentence.max_words_in_lists) &&
      `Sentences in lists: up to ${text(sentence.max_words_in_lists)} words.`,
    text(sentence.max_words_in_paragraphs) &&
      `Sentences in paragraphs: up to ${text(sentence.max_words_in_paragraphs)} words.`,
    text(paragraph.max_sentences) &&
      `Paragraphs: up to ${text(paragraph.max_sentences)} sentences.`,
  ].filter(Boolean)
  const advisory = texts(cs.advisory)
  const avoid = records(cs.avoid)
  const examples = records(cs.examples)
  return [
    block('Languages', texts(cs.languages).join(', ')),
    `### Limits\n\n${list(limits)}`,
    advisory.length ? `Advisory checks: ${advisory.join(', ')}.` : '',
    `### Rules\n\n${list(texts(cs.rules))}`,
    avoid.length
      ? block(
          'Avoid',
          table(
            ['Avoid', 'Use'],
            avoid.map((a) => [text(a.text), text(a.use)]),
          ),
        )
      : '',
    examples.length
      ? block(
          'Before and after',
          table(
            ['Before', 'After'],
            examples.map((e) => [text(e.before), text(e.after)]),
          ),
        )
      : '',
    block('Checklist', list(texts(cs.checklist))),
    block('How it combines with a document type', list(page.precedence_rules)),
  ]
}

function structureGuide(cs: Record<string, unknown>): string[] {
  const lead = record(cs.lead)
  const voice = record(cs.voice)
  const banned = texts(voice.banned_phrases)
  return [
    block(
      'Method',
      records(cs.method)
        .map((m, index) => `${index + 1}. **${text(m.step)}.** ${text(m.instruction)}`)
        .join('\n'),
    ),
    text(lead.guidance)
      ? block(
          'Lead',
          `${text(lead.guidance)}${text(lead.max_words) ? ` Up to ${text(lead.max_words)} words.` : ''}`,
        )
      : '',
    block(
      'Sections',
      table(
        ['Section', 'Presence', 'Word budget', 'Guidance'],
        records(cs.sections).map((s) => [
          text(s.title),
          text(s.presence),
          text(s.max_words) || '—',
          [text(s.answers), text(s.guidance)].filter(Boolean).join(' '),
        ]),
      ),
    ),
    block('Hierarchy', text(cs.hierarchy)),
    Object.keys(voice).length
      ? `### Voice\n\n${list(texts(voice.rules))}${banned.length ? `\n\nAvoid: ${banned.join(', ')}.` : ''}`
      : '',
    block('Visuals', text(cs.visuals)),
    block('Checklist', list(texts(cs.checklist))),
    block(
      'Variants',
      list(records(cs.variants).map((v) => `**${text(v.title)}.** ${text(v.when)}`)),
    ),
  ]
}

export function guideMarkdown(page: ContentSystemPage): string {
  const cs = page.payload
  return [
    text(cs.purpose),
    block('When to use', text(cs.when_to_use)),
    block('Not for', text(cs.when_not_to_use)),
    ...(page.content_kind === 'style' ? styleGuide(cs, page) : structureGuide(cs)),
  ]
    .filter(Boolean)
    .join('\n\n')
}
