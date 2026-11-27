import {
  formatAbsolute,
  formatExact,
  formatRelative,
  isRecent,
  parseTimestamp,
} from '../../patterns/timeFormat'

const NAME_WORD = /^\p{L}[\p{L}'’.-]*$/u
const NOT_A_PERSON = /\b(app|account|service|system|bot|admin|sharepoint|team)\b/i

/** "Anna Fields" → "A. Fields". Anything that does not look like a plain
 * given-name-plus-surname (one word, four or more words, an email, "Fields,
 * Anna", "SharePoint App") stays whole: a wrong abbreviation is worse than a
 * long name. */
export const shortPerson = (name: string) => {
  const words = name.trim().split(/\s+/)
  const first = words[0]
  const last = words.at(-1)
  if (words.length < 2 || words.length > 3 || !first || !last) return name.trim()
  if (!words.every((word) => NAME_WORD.test(word)) || NOT_A_PERSON.test(name)) return name.trim()
  return `${Array.from(first)[0]}. ${last}`
}

const capitalized = (text: string) =>
  text ? `${text.charAt(0).toLocaleUpperCase()}${text.slice(1)}` : text

/** "Yesterday", "3 days ago" within a week, then the date alone. */
export const changedLabel = (value: string, now: Date = new Date()) => {
  if (!parseTimestamp(value)) return ''
  return capitalized(
    isRecent(value, now) ? formatRelative(value, now) : formatAbsolute(value, { dateOnly: true }),
  )
}

export const changedTitle = (value: string, by: string | null) =>
  `Last changed ${formatExact(value)}${by ? ` by ${by}` : ''}`
