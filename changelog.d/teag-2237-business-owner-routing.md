### Added
- **Business owners decide for their memory area.** Behind the rollout switch `memory_business_owner_routing`
  (off by default), open knowledge questions and memory proposals go to the people who own a memory domain.
  Question asks now try a metric owner, then the domain's curators, then people who taught on the topic, then the
  domain's Decision Owners, and only then an admin. A curator can ask the Decision Owners to decide, with a short
  reason. A question becomes a Decision Request that they see first, and nobody else is asked it in the meantime.
  A proposal stays in Review, where a Decision Owner of every one of its domains may approve or reject it, seeing
  an evidence summary; it is never approved automatically while it waits. Each curator, Decision Owner and person
  asked a question gets an Owner digest of what waits on them: the item, how many people asked, since when and a
  link, with passed-on items first, each opening from the Inbox. It arrives weekly by default
  (`corporate_memory_v2.owner_digest_days`), and `agnes memory waiting` lists the same.
  Decision Owners see their domains' open questions on Improvement, read-only, limited to the questions that
  reach them. `agnes memory asks ask-owners` and `agnes admin memory proposals ask-owners` do the same from the
  CLI.
