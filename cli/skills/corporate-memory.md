# Corporate Memory — Knowledge sharing and governance

## What It Is
Corporate memory collects knowledge from all analysts' CLAUDE.local.md files
and makes it available to everyone through a curated catalog.

## How It Works
1. Analysts write insights in their CLAUDE.local.md
2. `agnes push` uploads sessions and CLAUDE.local.md to the server
3. Server processes with LLM (Haiku) to extract knowledge items
4. Items go through governance (pending → approved/mandatory)
5. Approved items are distributed as Claude rules

## Governance Flow
- **pending**: New item, awaiting review
- **approved**: Available to all users
- **mandatory**: Force-pushed to all users' rules
- **rejected**: Not distributed

## Admin Commands
```bash
# View pending items (web UI at /admin/corporate-memory, CLI, or API)
agnes admin memory tree
curl http://server:8000/api/memory/admin/pending -H "Authorization: Bearer $TOKEN"

# Approve/reject (REST: POST /api/memory/admin/approve?item_id=<id>, POST /api/memory/admin/reject?item_id=<id>)
agnes admin memory approve <id>
agnes admin memory reject <id>
```

## Voting
Users can upvote/downvote knowledge items to surface the most useful ones.
