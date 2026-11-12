import { createRequire } from 'node:module';

const moduleRoot = process.argv[2];
if (!moduleRoot?.startsWith('/')) throw new Error('An absolute engine package.json path is required');
const require = createRequire(moduleRoot);
const sql = require('postgres')(process.env.POSTGRES_URL, { max: 1 });
try {
  const result = await sql.begin('read only', async (tx) => {
    await tx`SET LOCAL statement_timeout = '20s'`;
    const [window] = await tx`SELECT now() AS collected_at, now() - interval '30 days' AS window_start`;
    const intervals = await tx`
      SELECT chat_id, created_at, db_updated_at, duration_ms, status
      FROM message
      WHERE role = 'assistant' AND created_at >= now() - interval '30 days'
      ORDER BY created_at
    `;
    return { ...window, window_days: 30, intervals };
  });
  console.log(JSON.stringify(result));
} finally {
  await sql.end();
}
