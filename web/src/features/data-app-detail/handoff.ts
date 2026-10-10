export function handoffPrompt(slug: string, packageIds: readonly string[]): string {
  let prompt =
    `Show me the data behind the "${slug}" data app and let's discuss it — ` +
    `run \`agnes app show ${slug}\` first`
  if (packageIds.length) {
    prompt +=
      ', then pull its declared data package(s) locally (`agnes stack add data_package <id>`' +
      ' for each, then `agnes pull`)'
  }
  prompt += '.'
  return prompt
}
