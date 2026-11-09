export const PER_ARTIFACT = 2

export function spreadByArtifact<T extends { artifact_id: string }>(
  items: T[],
  count: number,
  perArtifact = PER_ARTIFACT,
): T[] {
  const queues = new Map<string, T[]>()
  for (const item of items)
    queues.set(item.artifact_id, [...(queues.get(item.artifact_id) ?? []), item])
  const picked: T[] = []
  for (let round = 0; round < perArtifact && picked.length < count; round += 1)
    for (const queue of queues.values()) {
      const next = queue[round]
      if (next && picked.length < count) picked.push(next)
    }
  return picked
}
