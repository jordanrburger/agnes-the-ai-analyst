const providerImages = new Map([
  ['keboola', '/static/icons/mcp/keboola-eu-aws.svg'],
  ['google_drive', '/static/icons/sources/google-drive.png'],
  ['bigquery', '/static/icons/mcp/bigquery.svg'],
  ['confluence', '/static/icons/sources/confluence.svg'],
  ['sharepoint', '/static/icons/sources/sharepoint.svg'],
  ['snowflake', '/static/icons/sources/snowflake.svg'],
  ['databricks', '/static/icons/sources/databricks.svg'],
  ['jira', '/static/icons/sources/jira.svg'],
  ['domino', '/static/icons/sources/database.svg'],
  ['local', '/static/icons/sources/file-text.svg'],
])

const providerAliases = new Map([
  ['google_drive_documents', 'google_drive'],
  ['confluence_service', 'confluence'],
  ['sharepoint_documents', 'sharepoint'],
])

export function providerSeed(sourceType: string): string {
  return providerAliases.get(sourceType) ?? sourceType
}

export function providerLogo(sourceType: string): string | undefined {
  return providerImages.get(providerSeed(sourceType))
}
