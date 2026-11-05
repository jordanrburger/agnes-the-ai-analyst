const rules = new Intl.PluralRules('en')
const countFormat = new Intl.NumberFormat(undefined)

export function pluralWord(count: number, one: string, other = `${one}s`): string {
  return rules.select(count) === 'one' ? one : other
}

export function pluralize(count: number, one: string, other = `${one}s`): string {
  return `${countFormat.format(count)} ${pluralWord(count, one, other)}`
}
