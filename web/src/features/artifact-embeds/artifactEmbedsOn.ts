export function artifactEmbedsOn(doc: Document = document): boolean {
  const text = doc.getElementById('agnes-bootstrap')?.textContent ?? ''
  if (!text) return false
  try {
    const parsed: unknown = JSON.parse(text)
    if (typeof parsed !== 'object' || parsed === null) return false
    const switches: unknown = Object.entries(parsed).find(([key]) => key === 'switches')?.[1]
    if (typeof switches !== 'object' || switches === null) return false
    return Object.entries(switches).find(([key]) => key === 'artifact_embeds')?.[1] === true
  } catch {
    return false
  }
}
