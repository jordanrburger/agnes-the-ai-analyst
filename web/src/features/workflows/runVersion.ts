export interface VersionChoice {
  value: number
  label: string
}

export function versionChoices(active: number | null, head: number | null): VersionChoice[] {
  const choices: VersionChoice[] = []
  if (active !== null) choices.push({ value: active, label: `Active version ${active}` })
  if (head !== null && head !== active)
    choices.push({ value: head, label: `Latest saved version ${head}` })
  return choices
}
