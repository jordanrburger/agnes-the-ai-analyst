export const startsWithQuestion = (text: string, question: string) =>
  text === question || text.startsWith(`${question}\n\n`)

export const withLinkedQuestion = (question: string, draft: string) => {
  if (!draft) return question
  if (startsWithQuestion(draft, question)) return draft
  return `${question}\n\n${draft}`
}
