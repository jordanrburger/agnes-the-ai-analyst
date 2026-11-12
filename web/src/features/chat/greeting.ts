export interface Greeting {
  text: string
  night: boolean
}

const salutation = (hour: number) =>
  hour >= 5 && hour < 12
    ? 'Good morning'
    : hour >= 12 && hour < 18
      ? 'Good afternoon'
      : 'Good evening'

export const firstName = (name: string | undefined) => (name ?? '').trim().split(/\s+/)[0] ?? ''

export const greeting = (hour: number, name: string | undefined): Greeting => {
  const first = firstName(name)
  const word = salutation(hour)
  return { text: first ? `${word}, ${first}` : word, night: hour < 5 || hour >= 18 }
}
