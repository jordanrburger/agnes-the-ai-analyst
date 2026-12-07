# Agnes

The domain language of Agnes, grouped by area. Agnes is broad, so no area
claims a generic word on its own: a stage or unit that belongs to one area
carries that area's qualifier (**Claim Extraction**, not "extraction"; a
**Store Item** is not an **Entity**).

A change that introduces, renames or redefines a term updates this file in the
same PR. How: the `agnes-domain-language` skill
(`.claude/skills/agnes-domain-language/`).

## Knowledge Graph

Typed knowledge extracted from the Documents in Collections, where every
assertion keeps the Document it came from and the verbatim Quote that
supports it.

**Knowledge Graph**:
The graph of Entities and the Relationships between them, extracted from the Documents in Collections and filtered per caller by what each caller may read. "The graph" is the short form.
_Avoid_: Fact graph, node graph, knowledge base

**Entity**:
A real-world thing the Knowledge Graph knows about, such as a company, a person or an engagement.
_Avoid_: Fact, subject, object

**Relationship**:
A typed, directed connection between two Entities, such as one company being the client of an engagement.
_Avoid_: Relation, link, fact

**Node**:
The Knowledge Graph's representation of one Entity. Use it when talking about the graph's structure (traversal, neighbours, hops); use Entity when talking about what it stands for.
_Avoid_: Fact, vertex

**Edge**:
The Knowledge Graph's representation of one Relationship. Structural counterpart of Relationship, as Node is of Entity.
_Avoid_: Link, fact

**Node Merge**:
Folding a Node that duplicates another into it, so one Entity has one Node. It keeps every name, Claim and Relationship, a reader still sees only what they may read, and an admin can undo it, which brings the Node back under a new id. An admin applies one from a reviewed list; with automatic reconcile on, extraction applies one itself when an Identifying Attribute or the strict name shows two Nodes are one Entity, across collections only under the default `any_evidence` visibility mode. An undone merge or a Node Separation keeps its names apart from then on.
_Avoid_: Dedupe, entity resolution (the wider discipline of deciding two names are one Entity), split (for its undo)

**Node Separation**:
Moving chosen Claims and names off a Node onto a new one, because Claim Extraction fused different Entities into it. The opposite situation from a Node Merge, and undone the same way.
_Avoid_: Split, unmerge

**Attribute**:
A named value an Entity or a Relationship carries, such as a company's revenue or the role in an engagement. Its value always comes from Claims; which Attributes each type carries is defined by the Ontology.
_Avoid_: Attrs, property, field

**Identifying Attribute**:
An Attribute the Ontology marks with `identity`, so it can show that two names are one Entity: an identifier unique to one Entity of the type (a SKU, a project code), another name a Document states (a former name), or a person's name. Never an Attribute that points at another Entity, such as a customer id.
_Avoid_: Key, unique field, match key

**Allowed Values**:
The fixed list of values an Attribute takes, set in the Ontology either on the Attribute (`enum`) or as a named Controlled Vocabulary it refers to (`vocab`). A Claim with another value is kept and counted as off-vocabulary, never dropped.
_Avoid_: Enum (outside the ontology file), picklist, domain

**Controlled Vocabulary**:
A named list of Allowed Values in the Ontology's `controlled_vocabularies` block, shared by every Attribute that names it with `vocab`.
_Avoid_: Code list, lookup table, taxonomy

**Attribute Conflict**:
Claims a caller may read, dated the same and most recent, that give different values for one Attribute. Seen per caller: a caller who can read only one side sees a single value.
_Avoid_: Contradiction, conflict (unqualified)

**Exact Answer**:
A count, sum, average, median, minimum or maximum computed only over what the caller can read, with the number of facts it left out and why. Exact over that caller's view, not the company's true number. Shown as `graph_aggregate` and `agnes graph aggregate`.
_Avoid_: Aggregate query, total (unqualified), true number

**Typed Value**:
The value of an Attribute that the ontology declares a number, integer, date or datetime, read once when the Claim is stored and kept beside the value as written. A number keeps its currency symbol or code as its unit, and a list Attribute keeps each item of a JSON array. Values the graph can't read stay unparsed and are never guessed at. Exact Answers never add values with different units.
_Avoid_: Parsed attribute, coerced value, normalized value

**Second Hop**:
In an Exact Answer, one more relationship type followed from one end of the first relationship, such as projects for a client and then that client's industry. The node it reaches is the far end. A subject with no second hop the caller can read is counted as `no_via`, which doesn't mean it has none.
_Avoid_: Join, path, multi-hop (an Exact Answer follows at most one)

**Period**:
The value of an Attribute on a Claim that says which time the Claim's other values are for, such as a fiscal year, named by the caller of an Exact Answer and matched exactly. It isn't the document date.
_Avoid_: As-of date, document date

**Document Status**:
Where a Document stands, such as draft, proposed, superseded or final, kept on every Claim from it. It comes from the status the source reports for the file, else from the Document's own Node, else from the Document's own opening: a `Status:` line, its first heading or its file name. It says nothing about who may read the Document.
_Avoid_: Doc status, approval state, Artifact status (an Artifact's Draft or Final)

**Provisional Claim**:
A Claim whose Document Status is one the instance counts as provisional, by default draft, proposed or superseded. Reads mark it, a value from a Claim that isn't provisional wins over it, and an Exact Answer leaves it out and counts it unless the caller asks to include it.
_Avoid_: Draft fact, unapproved claim, tentative value

**Claim**:
One Document or Source Record asserting one thing about one Entity or Relationship, carried with the Quote that says it and the date. The unit of evidence everything else in the graph is derived from.
_Avoid_: Statement, fact, evidence

**Source Record**:
A table, metric, artifact, skill, plugin, agent, memory item or entity-list row that a Claim cites instead of a Document. On every read, that object's own access rule decides whether the caller may use the Claim. A Claim that cites one links to that object's own page.
_Avoid_: Anchor, source document, record (unqualified)

**Record Route**:
How Claims get into the graph from Source Records with no LLM call: a sweep compares each object with what the graph holds, writes what changed and removes what is gone. It records that an artifact uses a table or a metric, that a metric is computed from a table, and, where it is turned on, that a skill or an organisational memory item mentions a table, a metric or an Organisation from the Entity List.
_Avoid_: Record sync, graph import

**Untracked Dependent**:
A kind of thing that can depend on a table or a metric but that the Record Route does not record yet: data apps, and pipelines that run outside Agnes. Where it is turned on, a graph answer that holds a table or a metric lists these kinds as unknown, so nobody reads their absence as "nothing depends on it". A kind stops being one once the Record Route records it.
_Avoid_: Missing dependent, unsupported source, blind spot

**Entity List**:
A table an admin names whose rows are the Organisations the Knowledge Graph knows: one Organisation per row, kept apart by the row's id, so two with the same name stay two. Only each row's id and name are read, and the id is never shown. A mention links to a row only when its name matches exactly one row once legal forms are dropped; a name matching several rows links to none and waits for review. Everyone who may read the table sees all its Organisations, and nobody does while it carries an access policy.
_Avoid_: Customer list, master list, entity table

**Quote**:
The verbatim text of a Document that a Claim cites as its support.
_Avoid_: Passage, snippet, excerpt

**Re-read**:
A run an admin starts that sends Documents already through Claim Extraction back to the model because they were read under an older model, prompt or Ontology. Shows the document count and estimated cost first; an edit never starts one.
_Avoid_: Re-extraction, backfill

**Fact**:
Something the Knowledge Graph asserts to a given caller because at least one Claim they may read supports it; many Claims can support one Fact. Never stored on its own, so two callers can see different Facts.
_Avoid_: Using "fact" for a Node, a table, or the extraction stage

**Alias**:
An identifier an Entity is known by and searched by; one Entity can have several, gathered by Entity Resolution. A caller sees only the Aliases that came from Collections they may read; under the Document model, an Alias from a SharePoint Collection only through a Document they may read that it came from. An Alias is for matching, not for display: a name to show is an Attribute's job.
_Avoid_: Natural key, slug, producer id, label, name

**Correction**:
An admin's verdict, always with a reason, on a whole Entity or Relationship that overrides what its Claims alone would show. Never made on a single Claim.
_Avoid_: Override, flag, feedback

**Wrong**:
A Correction saying the graph asserts something false. Withheld from everyone, and Claim Producers are told so they stop producing it.
_Avoid_: Rejected, invalid

**Restricted**:
A Correction saying something is true but must not be shown, such as a legal hold. Withheld from everyone, whatever their access.
_Avoid_: Hidden, private, confidential

**Revealed**:
A Correction publishing knowledge that is not itself restricted, even though the Documents it came from are: the Entity or Relationship and its Aliases are shown to every signed-in user, while its Quotes and Documents stay withheld. Under the Document model, Revealed does not show knowledge that only SharePoint Documents the caller cannot open support.
_Avoid_: Public, published, unrestricted

**Graph Review Item**:
A question about the graph that a person has to decide, such as a possible duplicate Entity or an Attribute Conflict.
_Avoid_: Review item (unqualified)

A semantic model's **relationship** (a join between two datasets) is a
different concept from a Knowledge Graph **Relationship**, even though an
Ontology is stored as a semantic model.

### Ontology

**Ontology**:
The shared definition of which Entity Types and Relationship Types exist, and which Attributes and evidence each is expected to have. Claim Extraction may not go beyond it: information that fits no type or Attribute is dropped, and the Ontology changes only by a human decision.
_Avoid_: Schema (only as loose shorthand), taxonomy

**Ontology Map**:
The saved Ontology read when a question is asked: the other names of an Entity Type are added to the search, the search answer lists the terms used, and the workspace prompt names the vocabulary. Nothing is stored per passage, so changing the Ontology costs no re-embedding and no re-read of a document.
_Avoid_: Ontology index, ontology layer

**Entity Type**:
A kind of Entity the Ontology defines, such as Company or Person. Every Node has exactly one.
_Avoid_: Node type, fact type, class

**Relationship Type**:
A kind of Relationship the Ontology defines, naming which Entity Types it connects. Every Edge has exactly one.
_Avoid_: Edge type, relation type, predicate

**Convention**:
A rule written in an ontology file that applies to the whole Ontology, such as how to name things. The builder's import report names an imported file's `conventions` key, and publishing from the builder leaves the rules out.
_Avoid_: Global rule, policy

**Proposal**:
The draft of Entity Types and Relationship Types the model writes into an empty ontology draft from a sample of Documents, each with an example Quote when one was found word for word in the sample. Nothing is live until an admin publishes the draft.
_Avoid_: Suggestion, auto-ontology

**Suggested Type**:
An Entity Type or Relationship Type the model offers to an ontology draft that already has types, found in the organization's Documents. It waits until an admin adds it to the draft or dismisses it; a dismissed name is not offered again.
_Avoid_: Suggestion (alone), Proposal (that fills an empty draft), candidate

**Publish (ontology)**:
Saving an ontology draft as the live Ontology. New and changed Documents use it; Documents already read change through a Re-read, except one Claim Extraction found nothing in, which the next normal pass reads again; the Ontology Map reads it at once.
_Avoid_: Save to semantic layer, apply, activate

**Ontology Curation** _(not built yet)_:
Deciding changes to the Ontology based on what the Knowledge Graph holds, and consolidating Attribute Conflicts.
_Avoid_: Ontology sync, ontology update

**Organisation**:
The Entity Type for a company or other body the organization deals with, such as a customer, a vendor or a partner. It is a core type, so it needs no Ontology work. Being a customer or a vendor is a Relationship, not a type, so one Organisation can be both. Written with an s, as the type is named, which keeps it apart from the organization that runs Agnes.
_Avoid_: Company, account, client (as a type), customer (as a type)

**Entity Resolution**:
Deciding that two mentions, or two Nodes, denote the same real-world Entity.
_Avoid_: Dedup, merging (as the name of the concept)

### Filling the graph

**Claim Extraction**:
Reading Documents with an LLM against the Ontology to produce Claims.
_Avoid_: Extraction (unqualified), facts extraction, knowledge extraction

**Claim Extraction Pass**:
One execution of Claim Extraction over a set of Documents.
_Avoid_: Facts pass, run, job

**Table Part**:
One part of a long table in a Document, read by its own Claim Extraction call: a run of the table's rows, preceded by the Document's opening text and the table's header row. The Claims of every Table Part belong to the one Document.
_Avoid_: Chunk, slice, page, batch

**Table Re-ask**:
One more Claim Extraction call for a Table Part whose reply tied fewer than half of the rows that can state a fact, rows whose table header names a relationship's two entity types or an entity type and one of its attributes. A table short enough to read whole counts as one Table Part. Capped per Document and per Claim Extraction Pass.
_Avoid_: Retry, second pass, gap fill

**Coverage Manifest**:
What one Claim Extraction of a Document left unkept: the table rows no kept Claim ties, and the amounts, ids and person names no kept Claim holds, recorded as character offsets and counts, never as text.
_Avoid_: Coverage report, gap list, miss list

**Coverage Second Pass**:
One more Claim Extraction call for a Document, over only the table rows and amounts its Coverage Manifest flagged, carrying the Document's opening and the Claims already kept for those lines.
_Avoid_: Re-extraction, retry, gap fill

**Ontology-Gap Candidate**:
An amount a Document states on a unit whose entity types, those of the Nodes that quote the unit or that it names, have no attribute or attribute-carrying relationship that could hold it, recorded for ontology review instead of being sent to a Coverage Second Pass.
_Avoid_: Missing field, schema gap

**Claim Producer**:
Anything that sends Claims to Graph Ingest: Agnes's own Claim Extraction or an external pipeline.
_Avoid_: Producer (unqualified), caller, crawler

**Graph Ingest**:
Accepting Claims from a Claim Producer into the Knowledge Graph, checking each against its Document before it is kept.
_Avoid_: Ingest (unqualified), import

**Graph Ingest Batch**:
One delivery of Claims from a Claim Producer to Graph Ingest, with its own report of what was kept, deferred and rejected.
_Avoid_: Ingest run, run

**Deferred Claim**:
A Claim Graph Ingest holds back because its Document is known but not yet ready to check the Quote against; the Claim Producer sends it again later.
_Avoid_: Pending claim

**Graph Mode**:
Whether one agent's runs may use the Knowledge Graph: all (the default) or none. With none the agent is not told the graph exists and cannot query it, while every other agent keeps it. It never turns the graph on where the instance has it off.
_Avoid_: Graph scope, fact access, graph toggle

**Rejected Claim**:
A Claim Graph Ingest refuses because its Document is unknown or its Quote is not found verbatim in it. Unlike a Deferred Claim, it is not expected back on its own: sending it again helps only once the cause is fixed, such as the missing Document arriving.
_Avoid_: Rejected fact

## Semantic Layer

The business meaning of an organization's data, held as semantic models that describe datasets, fields, metrics, relationships and glossary terms. A semantic model a source owns is changed at that source; Agnes adds only reviewed Semantic Annotations on top.

**Semantic Layer**:
The one place in Brain where people read an organization's semantic models, metrics and glossary terms; certified queries sit beside it. Its admin pages are named for what they are for: Semantic layer health and Semantic sources.
_Avoid_: Definitions (as a page name), metric registry, metric catalog (as a separate place)

**Semantic Finding**:
An admin's verified statement that one attribute of one object in a semantic model a source owns is wrong or missing something. It opens an Improvement Proposal; only an approved finding changes what readers see, as a Semantic Annotation.
_Avoid_: Finding (alone), semantic signal, semantic feedback (an answer flagged as wrong is a different thing)

**Semantic Annotation**:
Agnes's own addition to, or correction of, one attribute of one object in a semantic model that a source owns. It is kept apart from the source's document, shown to every reader of the model with its origin labelled, and stops being shown when the source's text changes under it or the source adopts it.
_Avoid_: Override, patch, local edit, annotation (alone)

**Semantic Drafter**:
The system identity the semantic auto-draft sweep runs as, and the `Semantic drafter` system group whose only member it is. It reads only tables in Data Packages granted to that group; its drafts wait for review like anyone's.
_Avoid_: Drafter bot, auto-drafter, semantic agent

**Dataset Link**:
An admin's link from one dataset of a semantic model to a registered table, set when the automatic match finds none. It is kept apart from the model's document, so it survives every sync, and a dataset with neither a link nor a match is shown as unmapped with its reason.
_Avoid_: Dataset mapping, source mapping, binding

**Effective Document**:
A semantic model's document as readers receive it, meaning the source's document with its active Semantic Annotations applied.
_Avoid_: Merged model, overlay

**Definition-Only Metric**:
A metric whose only expression is in a language Agnes cannot run, such as DAX. It is kept and shown as a readable definition, never run as a query, and the agent says it cannot be calculated instead of giving a number.
_Avoid_: Unsupported metric, unparsed metric, text metric

**Accepted Versions**:
The Apache Ossie schema versions an instance reads. Version 0.2.0.dev0 is always accepted; 0.3.0.dev0 is accepted while the Ossie 0.3.0 setting is on.
_Avoid_: Supported versions, spec versions

## Collections

**Collection**:
A named set of Documents a caller can be granted access to; the unit the Knowledge Graph's evidence is scoped by.
_Avoid_: Corpus, file corpus

**Library Folder**:
A Collection in Library → Files that people can open to manage its Documents. A folder created there stays a folder when it holds a single Document or becomes empty.

**Collection Access Level**:
What a Grant on a Collection lets its Group do: **Reader** finds, opens, searches and downloads its Documents and may ask for a Folder Reindex; **Editor** may also upload, replace, move, delete and re-ingest them. A Grant starts as Reader. The Collection's owner and admins always hold both, and a Grant to everyone can only be Reader.
_Avoid_: Permission level, role, tier (an Audience Tier decides which version of a Claim a reader sees, not what they may change)

**Document**:
One file in a Collection, either uploaded by a person or brought in by Document Intake; a Collection fed by a Scope accepts no uploads.
_Avoid_: File, corpus file, item, source document

**Chunk**:
A piece of a Document's text, the unit Collections are searched by.
_Avoid_: Passage, segment

### Audience Tiers

**Tiered Collection**:
A Collection whose Scope defines Audience Tiers, so being able to read the Collection is not enough to see everything in it.
_Avoid_: Tiered corpus, tiered scope

**Audience Tier**:
A named, ranked group of readers of a Tiered Collection, such as `full` or `redacted`, defined by an admin on the Scope and mapped to Agnes groups. A reader of a tier also sees everything written for the tiers below it; a reader holds every tier whose groups they belong to, and admins hold all of them.
_Avoid_: Audience (unqualified), audience class, tier (unqualified), label, sensitivity

**Most Privileged Tier**:
The highest Audience Tier of a Tiered Collection; only its readers and admins get the Collection's document text itself, everyone else sees Claims and listings only.
_Avoid_: Top class, top tier

**Least Privileged Tier**:
The lowest Audience Tier of a Tiered Collection; the one an agent gets unless an Audience Tier Pin says otherwise.
_Avoid_: Default class, lowest class

**Audience Tier Pin**:
An admin's choice to give an agent a higher Audience Tier than the Least Privileged one for one Tiered Collection, honoured only while the agent's owner still holds that tier or a higher one.
_Avoid_: Class pin

**Tiered Claim**:
A Claim written for one Audience Tier. Tiered Claims from the same Document about the same Entity or Relationship are versions of each other, and a reader sees the version for the highest tier they hold.
_Avoid_: Claim variant, tagged claim

**Untiered Claim**:
A Claim written for no Audience Tier. Normal in a Collection that is not tiered; in a Tiered Collection, Audience Isolation decides who sees it.
_Avoid_: Untagged claim

**Audience Isolation**:
The instance-wide choice of how strictly Audience Tiers are kept apart: **Strict** (a leak across tiers must be impossible, so anything whose tier is unknown is withheld) or **Best Effort** (a leak should be unlikely). Strict is the default.
_Avoid_: Guarantee mode, leak guarantee, cross-audience-leak posture

### Document Intake

**Image Transcription**:
Extracting the text in an uploaded image so the Document becomes searchable. An admin can disable it for the instance; disabled images remain pending until reprocessed with transcription enabled.
_Avoid_: Image captioning

**Document Intake**:
Bringing Documents from an external system into Collections: crawling, converting, optionally anonymizing, and indexing them.
_Avoid_: Extraction, ingest

**Connection**:
A configured link to one external document system, such as a SharePoint site.
_Avoid_: Data source (that means a table source), source

**Scope**:
The part of a Connection, a drive or a folder, whose Documents Document Intake brings into exactly one Collection. One Collection can be fed by several Scopes, from one Connection or several.
_Avoid_: Source scope, mapping

**Reviewed Evidence Manifest**:
An approved inventory of source text positions for complete records in specific Document revisions. It binds the reviewed records to one Connection and Collection. Agnes uses those positions to recover values and cite their original lines when computing exact answers.
It can publish table and column names that people with Collection access can use to ask for exact answers.

**Approved Calculation**:
A named list, total or join published in a Reviewed Evidence Manifest. Its scope and rules come from the approved definition. The person opening the private result supplies their own Document access.

**Token scope**:
A limit on one Service account's token, such as `read:data`, so the token reaches only the routes its token scopes name, and never more than the account's own grants. An admin puts `read:data` on a token they mint; Agnes puts the App's own scope and the account's Job rights on the token of a Job run, and `write:sharepoint-sites:<connection-id>` on the token it mints for a Site registrar.
_Avoid_: Permission, role, token role, grant

**Site registrar**:
A Service account a SharePoint Connection names so that its token, carrying the `write:sharepoint-sites:<connection-id>` token scope, can add, remove and list that Connection's sites by URL and do nothing else. Each site it adds becomes a Scope with its own Collection, granted to the groups the Connection presets; each site it removes is purged.
_Avoid_: Site onboarding token, site writer

**Permission Zone**:
A folder inside a mirrored Scope whose source permissions differ from the Scope's, found automatically and given its own Collection so each Collection keeps one set of permissions. Permission Zones can nest; the deepest one wins.
_Avoid_: Zone (unqualified), subtree, sub-scope

**Parent Scope Proposal**:
A suggestion to replace several subfolder Scopes with a Scope on their parent folder, covering future subfolders too. It changes no Scopes until an admin accepts it.
_Avoid_: Auto-scope, scope merge, parent suggestion

**Uncovered Folder**:
A folder next to two or more folder Scopes of the same parent that is in no Scope itself, so no Crawl ever reads it. Typically a folder created after the Scopes were confirmed; a Scope on the parent folder would cover it.
_Avoid_: Unscoped folder, missing folder, skipped folder

**Crawl**:
One execution of Document Intake for a Connection.
_Avoid_: Extraction run, run

**Shard**:
One slice of a Crawl that covers one drive or folder, run in parallel with its siblings; a single remainder Shard covers everything the others do not.
_Avoid_: Split, child run, parallel crawl

**Folder Reindex**:
An update of one folder of a Collection fed by a Scope, asked for by a reader of the Collection (under the Document model, one who can also open the folder in SharePoint) and run apart from the Connection's Crawl: new and changed Documents in the folder and its subfolders are indexed, and Documents whose files are gone are removed. Under the Document model, reindexed Documents wait for a Permission Check before anyone can read them, and its counts cover only Documents the reader may read. Not a re-ingest, which processes one Document again from the content Agnes already stores.
_Avoid_: Resync, refresh, re-crawl, folder sync

### SharePoint Access

**Read Model**:
The rule that decides who may read a Document that came from SharePoint. Under the **Collection** model, the default, it is the Collection's own access, as for any Document. Under the **Document** model each Document is judged on its own, by who may open it in SharePoint. An admin chooses one for the whole instance.
_Avoid_: Permission model, access mode, ACL mode

**Label Filter**:
An admin setting that keeps SharePoint files carrying chosen Microsoft Purview sensitivity labels out of a Connection. The Crawl reads the sensitivity label of each new or changed file before downloading it. In enforce mode a file with an excluded label is never stored and a stored copy is removed, and a file whose label could not be read is not stored until it is read. In audit mode it records what it would skip and skips nothing. A sensitivity label here is Purview's classification of a file, not an Audience Tier and not a Sensitivity Rating.
_Avoid_: Label exclusion, DLP filter, sensitivity filter

**SharePoint Origin**:
Whether a Document came from SharePoint or not. It is fixed by where the Document came from and never by the Collection it later sits in, so moving a Document out of its Collection does not make it an ordinary one. A Document that cannot be shown to have a non-SharePoint origin is treated as coming from SharePoint.
_Avoid_: Source type, SharePoint flag, SharePoint-backed

**ACL Set**:
The list of people and groups SharePoint lets open a Document, read from the nearest folder or file above it that has its own permissions. Documents that inherit their permissions share one ACL Set.
_Avoid_: Permission set, access list, ACL (unqualified)

**ACL Binding**:
The link from one Document to the ACL Set that applies to it. A Document with no current ACL Binding is hidden from everyone while the Document model is on.
_Avoid_: Binding (unqualified, it also means a person's linked Entra identity), permission link

**Permission Check**:
The background step that links a Document written outside the regular sync, such as by a Folder Reindex, to its ACL Set and marks its ACL Binding current. Until it runs, the Document is hidden under the Document model.
_Avoid_: Approval, content verification

**Permission Walk**:
One full listing of a SharePoint library that finds every folder and file with its own permissions, reads their ACL Sets and links every held Document to its ACL Set. An admin starts it.
_Avoid_: ACL sync, crawl (a crawl reads content), sweep

**Permission Refresh**:
A re-read of the permissions of the ACL Sets already known for a SharePoint library, without listing the library again. It runs on its own schedule and when SharePoint reports a change, and an admin can start it.
_Avoid_: ACL sync, permission sync, re-walk (a Permission Walk lists the whole library)

**Membership Snapshot**:
The last complete copy of what a person is a member of for SharePoint access: their Entra groups, the Microsoft 365 groups they own and whether their account is enabled, kept per person, plus the members of each SharePoint site group, kept per group. A failed refresh keeps the last complete copy.
_Avoid_: Group sync (that is the sign-in group sync), membership cache

**Membership Change Tracking**:
Agnes following changes to people's groups and accounts in the directory as they happen, and refreshing the Membership Snapshot of each person affected right away. Without the directory consent it needs, it is off and Membership Snapshots are refreshed only on their schedule. When a change it accepted is not processed within 5 minutes, or it has not read the directory for 15 minutes, it is delayed, and Agnes refreshes everyone's Membership Snapshot once. An admin sees whether it is live, delayed or off.
_Avoid_: Group sync, directory sync, change feed

## Store

**Store**:
The community marketplace where any signed-in user uploads their own skills, agents and plugins, gets them reviewed, and shares them; other users install, rate and vote on them. Where a Store Item's source marketplace is named next to curated marketplaces (the Marketplace filter on the Plugins page, an item's detail page), the Store is shown as **Flea Market**, the name its members know.
_Avoid_: Flea Market (anywhere else)

**Plugins (page)**:
The page where a person sees and turns on what their agents can use: skills, plugins and connections, each with one button saying whether it is added, always on or needs a sign-in. Not the Store, where items are uploaded and reviewed, and not the Library, which holds data and files.
_Avoid_: Marketplace (as the name of the page), integrations, extensions

**Store Item**:
One skill, agent or plugin uploaded to the Store, with its versions, review status and votes.
_Avoid_: Entity, store entity

**Content system (Store)**:
A Store Item that is a skill carrying a content system: exactly one `SKILL.md`, generated by Agnes from one `content-system.json`, and nothing else. It is published from the payload, never from a hand-written `SKILL.md`, and keeps the name it was published with.
_Avoid_: Writing skill, template skill

**Held Review**:
A Store Item's automated review that has not started because no LLM provider was ready when it was submitted or released; it waits for an admin to retry it or override it. A review that has started and not finished is **In flight**, and an admin cannot start a second one.
_Avoid_: Stuck review, paused review

**Review gate**:
One of the three reasons a Store Item's automated review can block it, named to the submitter: the **security check** (the review found a risk, confirmed by a second review on a stronger model), **too large to review in full** (the review could not read the whole submission, so an admin reviews it; nothing to fix) and the **content-quality check** (a description is too vague; a rewrite that follows the reviewer's earlier suggestion passes).
_Avoid_: Held for an admin, size block, guardrail failure

**Marketplace Token**:
The git credential an admin stores for a private curated-marketplace repository. The vault holds the value and the registry only the name of the variable that carries it; Agnes records who set it, when, and when it expires, warns from seven days before that date (**expiring**, then **expired**), and reports a sync the host refuses as a rejected credential. Agnes never rotates it.
_Avoid_: PAT (one host's name for one kind of it), secret, API key

**Manifest Folder**:
The folder of a curated-marketplace repository whose `.claude-plugin/marketplace.json` Agnes reads instead of the one at the repository root, set as `manifest_dir`. It is the marketplace root in Claude Code's sense, so the plugin sources in that manifest resolve from it.
_Avoid_: Subdirectory manifest, manifest path (Claude Code's `path` names the file, not the folder)

## Artifacts

**Artifact Page**:
A page within an Artifact, with a stable reader link and its own version history. A Page can have an authored HTML presentation or be written in Markdown; agents can read its Markdown representation. Pages share the Artifact's access rules; its original document is the Home Page. A Page can sit under another Page of the same Artifact, which forms the page tree under the Home Page. A Page is not an independently shared member of a Space.

**Origin**:
Where an Artifact came from, fixed when it is created and never changed: a person, an agent, or an outside system whose content was imported (Confluence, Notion). It travels with the Artifact through an export and import, and the Artifacts list can be narrowed to one Origin. Not a data Source, and not the Artifact's `imported_from` claim about an earlier Agnes export.
_Avoid_: Source (a Source is a data connection), provenance, creator

**Import Verification**:
A read-only check of one imported Confluence Space: Agnes reads the Space in Confluence again and compares every page, version, file, comment and link with what the import stored. Its verdict is "Nothing lost" only when Confluence returned everything completely and nothing needs attention; it covers only what the connected account can see. The action is **Verify**; the downloadable list of every checked item is its **check results**. A check shown on a Space belongs to that Space's latest import.
_Avoid_: audit, validation, reconciliation

**Backlink**:
A link to a Page of an Artifact from another Page, or the Home Page, of the same Artifact, seen from the Page it points to. It follows the revision readers see now, so a trashed or unpublished Page is not a source for readers.
_Avoid_: Incoming reference, referrer

**Reserved Page ID**:
A Page id handed out for one Artifact before the Page exists, so an author can write links between new Pages first and then create each Page once with its id. Reserving creates no Page and an id that is never used needs no cleanup; it works only in the Artifact it was reserved for, and once a Page has it no second Page can take it.
_Avoid_: Planned page (the web editor's draft page id), placeholder page, stub page

**Section**:
A part of a Markdown Artifact Page that runs from a heading to the next heading of the same or a higher level, sub-sections included; the text before the first heading is the intro section. A Section has an id that stays with it across revisions, and can be read on its own; a Section of a Markdown Page can also be replaced on its own, which publishes a new full revision of the Page. An HTML Page or home with a Markdown companion and a Composed artifact have Sections of that Markdown, which can be read but not replaced; a Page written in HTML without a companion has no Sections.
_Avoid_: Block, chunk, fragment

**Section address**:
The id, revision and whole-section hash of the Section a search result matched best, returned only to a caller who may read that Section's source and only while the search index matches the current revision; otherwise the result says why there is none. A locator for that revision, not a permission: reading or replacing the Section checks access, the hash and the base revision again.

**Artifact edit**:
A change applied to one version of an HTML Artifact by edit operations and published as its new version. The version whose page is edited may be an older one; the newest version is only the check that nobody published in between. Every artifact edit returns an Edit receipt.
_Avoid_: patch, rewrite, restore (an artifact edit is not a design restore)

**Text edit**:
The edit operation `replace_text`: each piece of text the page shows is named exactly, or by a span id from the Outline, and replaced with new plain text, so every other character of the page, its markup, styles and scripts included, stays as it was. A Markdown companion is changed the same way or nothing is published. It does not promise the page looks the same.
_Avoid_: find and replace, content edit, "design kept"

**Edit receipt**:
What Agnes answers for every Artifact edit, computed by the server: the version published, the version edited and the newest version checked, fingerprints of the page and its companion before and after, whether the markup stayed byte for byte, how many texts changed and, when readers are pinned elsewhere, the version they still see. Agents report it and claim nothing beyond it.
_Avoid_: summary, confirmation, "design check"

**Outline** (of an Artifact version):
The list of editable text spans of one version of an HTML Artifact, each with its text as a reader sees it and an id that a Text edit can use instead of the text; any reader may list it. For a Composed artifact it lists the blocks with their ids, the Static datasets and the Parts with their fingerprints. Not the section outline of a Markdown Page.
_Avoid_: table of contents, structure

**Composed artifact**:
An HTML Artifact whose versions are published as Parts (design, behaviour, content and data) that Agnes compiles into the page readers get, so words, numbers and look can change separately. Its reading Markdown is derived by Agnes, never written by the author.
_Avoid_: template, layered artifact, structured artifact

**Part** (of a composed artifact):
One of the four pieces of a Composed artifact version: the design (CSS, optionally on a pinned design system), the behaviour (the page script), the content (tagged text with block ids) or one Static dataset. Each is stored by its fingerprint and shared by the versions that use the same bytes.
_Avoid_: layer, component, section

**Manifest** (of a composed version):
The record of which Parts make up one Composed artifact version, with their fingerprints, the design system it pins, the compiler and the fingerprint of the compiled page.
_Avoid_: bundle (a design system's file), index

**Lock the look**:
The owner's setting on a Composed artifact that refuses every new version whose design or behaviour Part differs from the locked ones, on every publish path, until the owner unlocks it. It does not freeze how the page looks: text and data can still change it.
_Avoid_: freeze, final (a final artifact refuses every change)

**Data approval**:
An admin's decision that one named person may see the live data of one Artifact although its Service account may not serve them. It covers the tables and views the Artifact read when it was decided, counts only in that person's own browser, lasts as long as the share (or until its end date) and ends when the Artifact reads another table or its account, data mode or owner changes. A person who needs one and has none is left out of the sharing that would add them, or reads the document without the numbers. A group, Everyone or a public link the account may not serve is refused instead.
_Avoid_: Data access, data permission, exception

**Prepared numbers**:
A report's query results for one reader of a per-reader Artifact (data mode viewer), kept encrypted for at most 72 hours and computed again each working-day morning with that reader's own sign-in, only after the reader switched on *Keep my numbers ready* in their own browser. Only that reader's browser session receives them; no colleague, author, admin or agent does. One morning run for one reader and report is a *preparation*. Not a snapshot, which every reader of a shared report sees.
_Avoid_: cache, warm-up, precomputed data, snapshot

**Static dataset**:
A named JSON table stored as a Part of a Composed artifact version and embedded in its page, which charts and the page script read with `Agnes.dataset(name)`. Every reader of the artifact can read it, like its text. Not live data: it changes only with a new version.
_Avoid_: query, live data, snapshot

**Revision properties**:
A small flat map of an author's own fields attached to one revision of an Artifact home page or Page, such as a kind, a language or tags. They are replaced as a whole with each revision and describe it; they grant no access and do not change lifecycle, approval or search. Not the Attributes of a Knowledge Graph Entity.
_Avoid_: metadata (unqualified), front matter, Attribute

**Draft Artifact**:
An Artifact whose content can still be changed. Draft describes work in progress, not who may read it; a shared Draft remains shared.

**Final Artifact**:
An Artifact whose current published version has completed a creation phase and is considered valid for use. It remains a living document that can receive updates; the transition from Draft can notify downstream publication processes. Final does not change its sharing, freeze live data or finalize the independent members of a Space. Its owner can source it for the Brain as a Brain Artifact.

**Artifact reader experience**:
How an Artifact opens and which presentation choices, reader-menu shortcuts and companion chat it offers. These display choices do not grant or revoke access to the Artifact, its data or commenting.
_Avoid_: Reader permissions (when only display choices are meant)

**Full page**:
An Artifact reader experience choice that opens the Artifact for members in its own viewer without the app's navigation, giving the document the whole window, as HTML app prototypes need. By default Artifacts open inside Agnes; the choice applies on the next opening and does not change who can open them.
_Avoid_: Full screen (Present's browser full screen), standalone mode (implementation term)

**Space**:
A thematic published place with its own stable link, connecting independently shared Artifacts. Its Home Page can present an automatically maintained overview or authored content with its own design. An existing Artifact can become a Space without changing its identity, document history or sharing. An Artifact, including another Space, may belong to several Spaces; membership grants no access to their contents. In Czech, Prostor.
_Avoid_: Artifact Collection, collection (a Collection holds Documents in the Library), workspace (the template a sandbox starts from), conversation space (a Chat Channel)

**Space map**:
A reader's navigation view of a Space, showing its nested Spaces, member Artifacts and their Pages, the reader's current location and their own access. A tree beside the document and a full-screen visual map follow the Space context used to reach it. The Space's audience can discover the names of its direct members, including locked members, without gaining access to their contents or seeing behind a locked branch. The author chooses whether navigation starts open; the reader can always open or close it. Editing the structure stays in the Space's settings. Navigation names, roles and structure are also available to authored Artifact scripts that render the map; document contents and live data keep their independent access rules.
_Avoid_: Artifact Collection map, Knowledge Graph, Artifact connections (different features)

**Space navigation**:
An optional header showing the route through Spaces to the current Artifact or Artifact Page. Its breadcrumbs follow the route the reader used, rather than assigning one permanent parent to a document. The outer Space controls the header for that route; opening a nested Space directly uses that Space's choice.
_Avoid_: Collection navigation

**Compact Space overview**:
A denser card view of a Space, showing the same available documents, groups and order as the ordinary card and list views.

**Home Page**:
The introductory page of an Artifact or Space. A Space can show a current overview of its available members or its authored document. The authored document keeps its own version history; the current member overview does not reconstruct historical membership.

**Artifact**:
A document with a Home Page and optional additional Artifact Pages, published at a stable link, with presentations for people and Markdown representations for agents, versions, sharing levels and comments. Its Pages share its access rules and retain their own histories. Artifacts can connect through Spaces while keeping their independent identities and permissions. The documents, images and data files people upload or an agent generates are **Files** in the Library, not Artifacts.
_Avoid_: Publication, page, report (as the name of the thing); artifact (for an uploaded or generated file)

**Reader host**:
The second host an instance serves Artifacts from (`artifacts.<domain>`), where every reader link opens. It has its own sign-in and its own, stricter security rules, and none of the app's navigation; the app's own pages live on the main host.
_Avoid_: Hub, artifacts domain, share host

**Reader link**:
An Artifact's address on the reader host, carrying its share id, which is the key of a public link. Rotating the link replaces it.
_Avoid_: Share link, public URL

**Readable link**:
An Artifact's short address on the main host, made of its Link words and offered next to the reader link once the Artifact has a published version. It leads a person who can open the Artifact to the Artifact viewer and everyone else to the reader link, and carries nothing from the title.
_Avoid_: Slug, pretty URL, short link, vanity link

**Link words**:
The four random English words of a readable link. They are the Artifact's key, unrelated to its content; rotating the link issues new ones, and words once issued never name another Artifact.
_Avoid_: Code, slug, name

**Visit**:
One load of an Artifact's document or Page by any reader, recorded with its time, scroll and UTM label while Access analytics is on. A reload or another Page is another Visit. A signed-in reader's Visit names them to the owner and managers; a public-link reader's Visit is Anonymous, and no webhook delivery names anyone. It is not an open, which is the separate per-reader record behind Access analytics and the Open count.
_Avoid_: Session, pageview, read (for this record)

**Recently opened**:
A person's own list of the Artifacts they opened in a browser, on the reader page or the Artifact page, or in the Agnes app for iPhone with a connection, newest first. Only that person sees it, through the web, `agnes artifact recent`, the API or their own agent running Artifact updates; an owner, a manager and an admin never do. Opens through the CLI or an agent do not count, and an older version of the iPhone app does not record its opens. It is kept for the server's limit (90 days by default) or the shorter time the person picks, and an Artifact the person can no longer open stays listed by the title they saw, without a link. Not a Visit and not an open in Access analytics.
_Avoid_: History (unqualified), recents, recently viewed

**Live cursors**:
The pointers and names of signed-in readers shown to others reading the same version of the same Artifact document or Page, with a "reading now" roster in the reader menu. A reader is shown only after choosing Show my cursor, once for every Artifact; nothing about a cursor is stored. Not a Visit and not presence in chat.
_Avoid_: Presence (in reader-facing text), whiteboard, co-browsing

**Active time**:
The seconds of a Visit while the tab was visible and the reader's last input was recent. An estimate reported by the reader's browser, so a signal rather than proof.
_Avoid_: Reading time, time on page, dwell time

**Scroll depth**:
The furthest position a Visit reached in a document, as a percentage of its height. A position, not proof that everything before it was read; a presentation or a document with several scrolling blocks is not measurable.
_Avoid_: Read percentage, completion

**UTM label**:
The standard `utm_*` parameters on a public Artifact link, naming the channel it was sent through. Anyone can edit one and a forwarded link carries the same label, so it never identifies a person.
_Avoid_: Tracking link, personal link, recipient

**Current version**:
The version of an Artifact its link shows readers: the newest one, unless an Editor made an older one current. An Editor changes it with Make current version in the Version history, the list of every version. With per-reader data, readers may see the Reader version until the current version passes its security check.
_Avoid_: Head, head version, latest (in anything a person reads; the API and CLI keep `head_version`)

**Reader version**:
With per-reader data, the version Readers, Commenters and public-link visitors are shown while the Current version has not passed its security check: the newest version at or below the current one that passed. Its queries are the ones live data runs. Editors see the current version and a line such as "Readers see version 4 until this version passes the security check"; the Version history marks it "readers see this version". The API and CLI call it `reader_version`.
_Avoid_: Last good version, approved head, reader head

**Artifact comment**:
A note a person or their assistant leaves on an Artifact: on a passage of one version or on the whole document, with replies under it and a status of Open, Addressed (in a named version) or Dismissed. The button that starts one is Comment and the one that sends it is Post.
_Avoid_: Thread (in anything a person reads; the API keeps `thread_id`), feedback, annotation

**Passage link**:
A link to one passage of an Artifact, copied with **Copy link** next to selected text: it opens the version being read scrolled to that passage and highlights it. It gives nobody access to the Artifact.
_Avoid_: Deep link, anchor link, text fragment

**Artifact (list kind)**:
An Artifact people read, comment on and present, as opposed to a Space, which connects Artifacts, or an App, which they use as a tool. The Artifacts list's Kind filter offers Artifact, Space and App side by side where Spaces and Apps are listed there.
_Avoid_: Page (retired as the name of the kind; a Page is part of an Artifact), document, doc (an uploaded file in the Library), report (as the name of the kind)

**Asset**:
An image, video, audio clip or file stored once for an Artifact and named by the SHA-256 of its bytes, so the same bytes are never stored twice for that Artifact. A page shows an Asset through its marker, `agnes-asset:` followed by the hash. An Asset nobody uses is deleted after a grace period.
_Avoid_: Attachment, upload, media file, image (as the name of the thing in general)

**Embed**:
A link in an Artifact page that readers see as the thing it points to: a card that plays a YouTube, Vimeo, Loom or Figma file outside the page's sandbox, or a Google Sheets or Docs file shown inline. The author marks it, with `data-agnes-embed` in HTML or `{embed}` right after a Markdown link (in the web editor: "Show as embed"); an unmarked link, a marked link Agnes cannot embed, or a Google file on a page with live data or form responses stays an ordinary link.
_Avoid_: Embed code, iframe, preview (the editor's view of an unpublished page), widget

**Media conversion**:
An Editor's explicit action on one page that moves the images, video and audio embedded in its text into Assets and publishes the result as one new version of that page, or changes nothing when there is nothing it can safely move. It is never applied on its own and never to a whole Artifact at once; the page afterwards shows each moved item through its Asset marker.
_Avoid_: Media migration, extraction, optimize (for the action)

**Report action**:
A named step an Artifact version declares: a pinned agent, a task with `{alias}` placeholders and the queries that fill them. A reader prepares it (the server freezes their own results into a private preview of the task) and opens it in a chat: an ordinary conversation with that agent whose message box is pre-filled with the task, for the reader to read, edit and send. Nothing is sent or run until the reader sends it. Not a button the page renders itself, and never prepared by a token or an agent.
_Avoid_: Macro, automation, webhook (a Report action opens a chat, it does not call a fixed URL), Action run (retired: a Report action no longer runs on its own)

**Access request**:
A signed-in person's request to an Artifact's owner for access, sent from a link they cannot open. The person only asks to read it and never picks a role. The owner, or an Admin, shares it as Reader, Commenter or Editor (Reader only while quick sharing is not rolled out), or declines it.
_Avoid_: Permission request, share request, invite (the owner's side of sharing)

**Package access request**:
A reader's request, sent from a Data package page or its chat card, for access to tables of the package that are restricted for them, or for a package not shared with them. {{ brand }} only sends it to the destination the operator configured (a web address or a signed webhook) and shows its state to the reader: requested, opened, or declined with the operator's note. It never decides or grants access; the request clears once the reader can read the table.
_Avoid_: Access request (that one is for an Artifact), permission request, approval

**Guest**:
A person outside the organization invited by email to one Artifact, as a Reader or a Commenter, until a set date. A Guest signs in on the Artifact's reader with a code or link sent to that email and is never an Agnes account, a member or a Group member; the invitation covers that one Artifact only. Removing a Guest ends their access at once and keeps their name on what they wrote.
_Avoid_: External user, visitor (an anonymous public-link reader), external member, collaborator

**Artifact handover**:
An admin moving the Artifacts a person owns, usually a deactivated person, to another active owner, one Artifact at a time, with the result listed per Artifact. Sharing stays, except the new owner's own direct share, which ownership replaces. The data identity and the versions do not move or change, so live data is never switched and nothing is republished; the expiry reminder agent is cleared, agent content grants the old owner gave stop applying, and a Workflow is paused as in a Workflow Handover. Watches stay with the person who set them up. Not a ZIP export and import, and not a Workflow Handover.
_Avoid_: Artifact migration, leaver transfer, offboarding transfer, reassignment (the command is `reassign`, the concept is the handover)

**Data identity**:
The account whose data access a shared-data Artifact uses for every reader, usually a service account whose audience groups cover the readers. Set through the Artifact's data settings; an Artifact handover leaves it unchanged.
_Avoid_: Data owner, run-as user, backing account (in user-facing text)

**Recorded version storage**:
The bytes of all stored Artifact and page versions as Agnes records them, the number Artifact usage and the admin Artifacts overview report. Not the whole object-store bucket: assets, data snapshots and previews are not counted.
_Avoid_: Bucket size, storage used, disk usage

**Publish surface**:
Where a version was published from: the credential channel (Web session, MCP, CLI and API token, Scheduler) times the author (a person, an agent, or Artifact updates); a Web session splits further into web editor, chat file and web, other. A version no audit row maps to is Unknown, and the admin overview shows the share that maps as coverage.
_Avoid_: Client, source, channel (alone)

**Hidden artifact**:
How an admin list shows an Artifact whose title the admin may not see: owner, kind, size and dates, no title. In the Artifacts overview a title shows only where Artifact handover would show it (the admin can read the Artifact, or its owner is deactivated). The Artifact inventory shows every title to every admin, whatever the credential, except a Brain page the admin cannot read.
_Avoid_: Private artifact (that is a sharing level), redacted artifact

**Artifact inventory**:
The admin list of every Artifact on the instance, trashed and importing ones included, with title, owner, sharing, status, last version, opens and last activity, never content. Every admin sees every title there; the one exception is a Brain page the admin cannot read, which stays a Hidden artifact. Opens are the reads recorded in the window (one reader once per 15 minutes, everyone without a sign-in on a public link as one reader); last activity is the latest of the last change to the content, the last published version and the last recorded open. An Artifact whose opens are not recorded shows "Not recorded", never 0.
_Avoid_: Artifact catalog, artifact report

**Attention condition**:
A named check on the admin Artifacts overview that counts Artifacts or jobs needing an admin (a stalled preview queue, public links without a password, failed previews and the like). One that cannot be computed reads "could not be checked", never 0; the same conditions show in Needs fixing on the admin overview.
_Avoid_: Alert, warning, issue

**Ownership offer**:
An Artifact owner's proposal to hand the Artifact to another person, which changes hands only when that person accepts. Until then nothing changes and the owner can cancel; on acceptance the previous owner stays an Editor. Distinct from the Admin's direct transfer, which needs no acceptance.
_Avoid_: Transfer request, ownership request (that would be the other person asking), gift

**App ownership offer**:
A hosted App owner's proposal to hand the App to another active person, which changes hands only when that person accepts. Until then nothing changes and the owner can cancel. On acceptance the App's credentials are replaced, Agnes redeploys it when the new owner may deploy Apps (otherwise a redeploy is needed), and the previous owner stays a collaborator unless they unticked it on the offer. An App that reads data as its owner needs both sides to confirm. Distinct from the admin's direct transfer, which needs no acceptance, and from an Ownership offer, which is for Artifacts.
_Avoid_: Transfer request, App handover

**Artifact audience**:
Who can open an Artifact beyond its owner, read from the Artifact's own settings and reported next to its sharing state. `everyone` means every signed-in person (instance-wide access) and makes the sharing visibility `workspace` whether or not groups are also granted. `public_link` means anyone holding the link, behind its password and external-access gates; it is never workspace-wide access. With neither, the visibility comes from grants alone: `private` (none) or `shared` (groups or people). A trashed Artifact claims no audience, because only its owner and Admins can open it.
_Avoid_: Visibility (for the audience; visibility is the grant-derived private/shared/workspace answer)

**Cover image**:
The picture that stands for an Artifact in link previews on other services and in Library tiles. It is an author cover an Editor uploaded, else the link-preview image the current version's document declares or the web editor captured when that version was published, else a card Agnes generates from the title and summary, and it is shown at 1200 by 630 pixels. Only a public link without a password shows a preview.
_Avoid_: Thumbnail (that is the live preview of the page, not an image), preview image (alone), banner

**Artifact Object Store**:
Where an instance keeps the files of every Artifact: an S3-compatible bucket, a Google Cloud Storage bucket or a directory on the server's disk. Its access keys, when it needs any, are its object store credentials: an admin sets them and Agnes never shows them again.
_Avoid_: Store (the community marketplace), artifact storage, blob store

**Row cap**:
The most rows one live-data query of an Artifact may return: the instance's per-query allowance, or the query's own lower limit. A query whose result would have more rows fails with an error and shows none of them; a result of exactly the cap is complete. Never partial rows: a top list asks the query itself for only its first rows.
_Avoid_: Truncated result, capped result

**Verified number**:
A live number in an Artifact that comes from an Approved Metric, was computed by Agnes from the contract the approver signed, and read data Agnes can trace and that is still within the approval's maximum age. Anything else is *unverified* (the author's own SQL, a remote table, a query over its *Row cap*, which shows no number at all) or *lapsed* (the approval was revoked or the metric changed, or the data is too old). It is judged on every read, and the document's own script cannot vouch for it: the trusted *Check numbers* page does.
_Avoid_: Certified number, trusted number, validated number

**Verifiable number**:
One query of an Artifact's current version that is bound to an Approved Metric or a certified query. The list counts these bound queries (two entries on one metric are two), not metrics, rendered numbers or returned cells. It says a number can be verified, not that it currently is: that is a *Verified number*, judged on every read.
_Avoid_: Verified number (that is the judged state), certified number

**Version lock**:
An Editor's choice to keep one certified query entry of an Artifact on the version of the query that was certified at that moment, instead of following each new certification. Once a newer version exists its numbers stay visible but are not a *Verified number*; revoking the locked certification hides them. Unlocking follows the newest version again, with no way back to the earlier one.
_Avoid_: artifact lock, Lock the look (that one is about a Composed artifact's design), pin, freeze

**Report**:
An Artifact whose current version contains at least one Verifiable number. It is a kind of Artifact: the list's Kind filter offers it next to Artifact, Space and App, and a report also counts as an Artifact. It does not mean its numbers are currently verified; a report starter qualifies once its bindings are published. Shown only while Metric governance is on.
_Avoid_: Verified report, dashboard (as the name)

**Verified calculation** (state `verified_narrowed`):
A Verified number whose run was narrowed by the reader's own access, an access policy or row filter on a table it read. The approved calculation ran correctly, but the value covers only the rows that access permits. Labelled *Verified calculation · your data* when the reader ran it and *Verified calculation · shared data* when the shared account did; a filter the reader chose in the document is shown separately. A result stored before the scope was recorded is unverified until refreshed.
_Avoid_: Partially verified, restricted number

**Refresh on open**:
A metric owner's or certified query owner's live switch that lets Artifacts refresh that metric's or query's verified numbers when a signed-in reader opens a report, only for numbers that are due and, for a certified query, only while its certification is current and its daily check is healthy. It is outside the approval or certification and never changes it.
_Avoid_: Auto-refresh, auto-update

**Filtered run**:
A reader's own execution of an Artifact query entry with values the reader chose: filters on a verified-metric entry that the entry, the Approved Metric and the metric owner's policy all allow, or Reader parameters on an entry of the author's own SQL. Metric filters narrow the entry's own filters, never widen them; the result is cached for a short time and, in a shared report, a metric result can be inspected like any Verified number.
_Avoid_: Drill-down, ad-hoc query, slicer

**Reader parameter**:
A typed value, such as the From and To dates of a period or a list of accounts, that an Artifact author declares on a query of their own SQL, with a default and bounds, and a reader picks in the report. A list parameter holds several values as a set; an empty list means all only where the SQL guards for it. Each choice is a Filtered run of that query; the published numbers use the defaults, and the result stays unverified because the SQL is the author's.
_Avoid_: Variable, prompt, input field

**Click to filter**:
A bar chart or table in an Artifact that sets a Reader parameter from the bar or row a reader clicks, so the report's other numbers follow; the clicked chart or table keeps its own bars or rows and marks the picked ones, and *Reset* returns to the published default. Each click is a Filtered run of the affected queries. In markup it is the `drill` attribute; in prose say "click to filter".
_Avoid_: Drill-down, cross-filter, slicer

**Number trace**:
The list of numbers an Artifact page shows that say which result cell they come from (query, result, key column, key, column), read from the screen by the render browser itself in a render with a trace, or reported by the page for a Pick or `Agnes.trace()`. Agnes reads each cell again itself, as the person asking and at the time they ask, and calls the number *verified* only when the text matches that cell; *mismatch* when it does not; *unverified* when it cannot read the cell for them. Only a render's own reading checks the screen; what the page reports is the author's claim.
_Avoid_: Lineage, provenance (a query's sources), number check

**Execution scope**:
Whether access policies or row filters narrowed what one run of a query could read for the person it ran as. It is recorded conservatively: an applied policy or row filter counts as scoped even if it removed no row, and it says nothing about restrictions applied upstream of Agnes. A Verified number computed under a narrowed scope covers only the rows that person may see.
_Avoid_: Row scope, data slice

**Artifact fetch**:
A call an Artifact's live data makes to a read-only tool of a connected MCP source, as each reader with that reader's own sign-in, whose rows become one table that the report's queries over fetches read. Only tools an admin approved for reports may be fetched, only in a report where each reader sees their own data, and the fetched rows are never shared with another reader. "Fetch" is the short form inside Artifacts.
_Avoid_: Connector query, tool query, MCP query, sync

**Certified query input**:
A call to a read-only tool of a connected MCP source that a certified query declares next to its SQL, written like an Artifact fetch, whose rows become a named table the query's SQL reads by that name. Its arguments may take the query's parameters. It is part of what is certified, so changing it makes the certification stale. It runs as the person whose identity the query runs under, with that person's own sign-in: the owner when the query is certified and in its daily check, the caller in a Certified Query Run. Its rows are readable only by that run. A run uses an input only when its whole answer arrived; otherwise the run fails with an error that names the input. "Input" is the short form inside certified queries.
_Avoid_: Fetch (inside certified queries), connector query, tool query, MCP query, data source

**Input fingerprint**:
What a certification remembers about each Certified query input it was made on: how many rows the input returned, a hash of those rows that does not depend on their order, and when they were read. A Certified Query Check that reads all its inputs compares its own rows with it and names the inputs that changed; a changed input alone never fails the check, only the result does. A check that stops on an input error compares nothing, and for a certification made before fingerprints were stored there is nothing to compare with, so no input is named. It holds no row values.
_Avoid_: Input hash, row hash, checksum, snapshot

**Fetch completeness**:
Whether the numbers computed from a reader's Artifact fetches cover everything the tool would return: incomplete when a fetch stopped at its page limit or the tool said its own answer was incomplete. Incomplete numbers are still shown, marked as possibly undercounted. When a fetch fails, the previous numbers stay, marked as from an earlier refresh, unless the failure is a refused connection or access, which removes them.
_Avoid_: Partial data, truncated (a query over its *Row cap* is an error, not partial data)

**Fetch key column**:
The column of an Artifact fetch that holds each entry's name when the tool answers with one entry per name, such as one per month or per region, instead of a list of rows: every entry becomes one row, and its name is that row's value in this column. A fetch without one reads its rows from a list.
_Avoid_: Index column, label column, row key

**Report component**:
A ready-made element an Artifact author places in a document to show a live query result: a KPI, a table, a chart or a provenance block. It draws what the query returns and never decides what is verified; a KPI's *On track* status is the author's assessment against a target, kept apart from the *Verified number* chip.
_Avoid_: Widget, block, card (as the name)

**Design system**:
A versioned brand kit for Artifacts: design tokens, role aliases, components, and written guidance on how a document in that brand looks. An Artifact version records the design-system version it was authored against; a new version keeps its base version's design system unless the publish replaces or removes it.
_Avoid_: Theme (that is the Agnes UI's colour scheme; a Conversation Theme groups conversation categories), brand kit, template (as the name)

**Content system**:
A versioned guide to how an Artifact is written, of one of two kinds: a Document type (structure) or a Writing style (sentences). Together with a Design system, which says how an Artifact looks, they are independent axes: an Artifact can carry one of each. Built-in ones are referenced as `agnes/<slug>@<n>`, Store ones as `<store item id>@<version>`. An Artifact version records the content system it follows, pinned by digest; a new version keeps its base version's content system unless the publish replaces or removes it. A content system authorises nothing: it shapes the document, never what the agent may do.
_Avoid_: Template, recipe (an SQL query template), playbook

**Document type**:
The kind of Content system that says how a document is composed: its outline (sections in order, each with the question it answers and a word budget), the method for writing it, its voice and banned phrases, and a checklist. An Artifact version records its document type in `content_system`.
_Avoid_: Template, content type, format

**Writing style**:
The kind of Content system that says how a document's sentences are written: the languages it covers, sentence and paragraph length limits, rules, words to avoid with what to use instead, before-and-after examples and a checklist. It owns wording and sentence construction, never structure: it cannot remove a section or relax a budget, and facts, numbers and quotes are preserved. An Artifact version records its writing style in `writing_style`, and a check reports where the text breaks its limits.
_Avoid_: Tone of voice, house style, style guide, theme (that is a Design system or the Agnes UI colour scheme)

**Artifact starter**:
What a new Artifact of a given kind begins from: the Design system and the Document type an admin recommends for it (when the person starting it can use them), plus a skeleton document whose numbers say "not configured" until queries are added. The only kind today is the report. A starter fills only what the person did not choose themselves, pins the versions when the Artifact is created, and authorises nothing: recommending a Design system never gives anyone access to it, and changing the recommendation never restyles an existing Artifact.
_Avoid_: Template, scaffold, boilerplate, preset

**Artifact Decision**:
A record on one Artifact of something decided about it: what was decided and why, its outcome (accepted, rejected or deferred), who decided and when, and the comments it came from. Editors record Artifact Decisions and every reader of the Artifact sees them; a later accepted Artifact Decision can replace an earlier one, which then reads as superseded. An Artifact Decision is a record beside the document and never changes it, and it binds nothing beyond its Artifact: a choice every agent must follow is a Company Decision.
_Avoid_: Decision (alone), resolution, verdict, ruling, version note (a note describes a version; an Artifact Decision is its own record)

**Form response**:
An answer a reader sends from a form built into an Artifact, after confirming it in a window Agnes controls. It is stored as a document comment marked as a form answer, so it follows the Artifact's comment rules; a person's latest answer that has not been withdrawn is their current one. Off until an Editor turns on the Artifact's form responses setting.
_Avoid_: Submission (a Store Item is submitted for review), survey result, vote

**Knowledge map**:
What an Artifact is tied to: the artifacts it is related to (linked by an Editor), the artifacts it references, the artifacts that reference it, and its Artifact Decisions. Shown as a map or a list in the Knowledge map card and read with `agnes artifact connections`. Not the Knowledge Graph (Entities extracted from Collections), and not Links to share, which are the URLs where the Artifact itself can be opened.
_Avoid_: Knowledge graph (that is a different thing), Links (alone), context, relations

**Knowledge bundle**:
Everything one caller may see about one Artifact, in one read for an agent: its details, the outline of the current version, the Artifact Decisions in force, open and recent comments, its Knowledge map links, the latest versions and its live data queries, cut to a size budget that names what it left out. Read with `agnes artifact knowledge` or the `artifact_knowledge` tool. It is assembled on each read and stored nowhere.
_Avoid_: Context (the Knowledge map graph route), briefing, digest, summary (an Artifact version's own summary)

**People filter**:
The control on an Artifact's review page that narrows the comments to those the chosen people wrote or replied to; a mention alone does not count. It combines with the status filter and works only over the comments the viewer may already see.
_Avoid_: Author filter (a person who only replied also matches), user filter

**Tag**:
A public word on an Artifact that everyone who can read it sees and can filter the list by. It is one of the keywords of the version being served, lower-cased and tidied, with a few filler words ignored; an Editor changes the Tags at any time without publishing a new version, and a new version keeps them unless it sends its own. A list row shows at most two Tags.
_Avoid_: Topic (the earlier name), Label or My label (private to one person), keyword (as the name shown to users), Conversation Topic (what a conversation is about, found by session analysis)

**My label**:
A private word a person puts on an Artifact or an App they can open, to keep their own list in order. The same word on a page and on an App is the same My label. Nobody else sees it, the owner included, and it is separate from the Artifact's Tags.
_Avoid_: Tag (public), private tag, folder

**Made by my agents**:
The Artifacts list view of everything that one of your own agents published. It appears only when you have at least one such Artifact.
_Avoid_: Agent artifacts, bot artifacts

**UI preview**:
An opt-in alternative version of a page that an admin can switch on, which people try beside the current page and rate with a thumbs up or down and an optional comment. The Artifacts list preview is the first one; the current page stays available throughout.
_Avoid_: Beta, experiment, feature switch (a UI preview is one page, and the rating is part of it)

**Artifact viewer**:
The page in Agnes where an Artifact is read and managed: the document on the whole screen with a slim bar of actions, one notice area and a side panel of Comments, Versions, Decisions and Details. It frames the Artifact's own reading session, so live data works and the open counts as a read. Not the reader host, which serves the document at its own link.
_Avoid_: Details page (the classic page it replaces), reading page, preview

**Artifact cover**:
The picture of an Artifact on its card in the list and in a Space and in a public link's preview. It comes, in order, from the image the author uploaded, the image taken from the version (its own preview image or the web editor's snapshot), the picture Agnes photographed with the Preview service, or the generated card with the title and summary.
_Avoid_: Thumbnail (a smaller size of the cover), og image

**Preview service**:
The system service that photographs an Artifact version without a cover of its own and stores the screenshot with the version as its `rendered` cover. Nobody can call it, and it never photographs reader-identity data, live tool data or a password-protected Artifact.
_Avoid_: Render service (the one people and agents call for screenshots), screenshot job

**Quick look**:
A look at an Artifact from the Artifacts list without leaving it, opened with Space or a row's expand button, stepping through the list with the arrow keys. It shows the current version as a preview, without live data, and does not count as a read.
_Avoid_: Peek, preview pane, popup

**Mention**:
A named person in an artifact comment or reply, or in a Channel Thread message, stored as data so they can be notified; only someone who can read that thread can be mentioned. Naming a Chat Channel's agent is not a Mention: it asks the agent and notifies nobody.
_Avoid_: Tag, ping

**Auth header**:
One optional request header (Authorization or an X- name) an owner attaches to an artifact change webhook or a URL watch channel, so a receiver that wants a static key accepts the delivery. Its value is write-only: stored encrypted, sent on every delivery and test, and shown back only as its name and that it is set. It sits beside the signing secret, which still signs every delivery.
_Avoid_: Custom header, API key (Agnes does not issue it), signing secret (a different thing)

**Follow**:
A person's own interest in an Artifact, created by interacting with it (creating, publishing, commenting, being mentioned or shared with, or opening it) or by hand. Only a Follow that came from opening expires. It decides which of the Artifact's events concern the person, and is private to them. Not a Watch, which is the delivery subscription that routes changes into a channel.
_Avoid_: Subscribe, bookmark

**App alert**:
A message to the owner of a hosted app, and only the owner, that a production deploy succeeded or failed or that the app errored. The owner chooses per app which events alert and where they go: the Agnes bell, their own Telegram chat, Slack channels, signed webhooks. The same app error alerts once per cooldown. Not a Watch, which is a reader's subscription to an Artifact's changes.
_Avoid_: Deploy notification, app error message

**App notification**:
A message an app sends on its own to the Inbox of its owner or of the admins, through the app's own token or a job it runs. It names what happened and where to look, opens the app, and is either information (under Updates) or something a person has to act on (under Needs you). The same key updates the same item and the app can close it. Not an App alert, which Agnes sends about a deploy or an error.
_Avoid_: Signal, alert (alone), app message

**Watch channel**:
A person's saved place where changes to the Artifacts they watch go: their agent, which reads the change and tells them in Agnes, Telegram, Slack or Google Chat, or a URL of theirs that gets a signed POST. It lives on their watches page and is reused across Artifacts. One of them can be their default, which a Watch without a named channel uses; only "Make default" changes it, and their first channel gets it. Not an owner's artifact change webhook, which belongs to one Artifact.
_Avoid_: Channel (on its own), delivery target

**Artifact updates**:
What a person's agent does with the Artifacts they follow: it reads their own Artifact events and tells them in Agnes only when a change matters to them, with one Digest a day. Where the instance binds each person's Default agent to them (the `chief_of_staff` switch), the Default agent does it; otherwise a separate agent bound to the person does, provisioned when they first follow something. Settings, digests and rules live on the Artifact updates page. An admin may offer it to members of some groups only. Not a Watch, which only delivers.
_Avoid_: assistant, bot, notifier

**Default agent**:
The one agent every person has from their first sign-in, shown under the product brand ("Agnes"): every chat that names no agent runs as it, it uses the person's own memory notebook and authority, and it cannot be deleted, shared or renamed. Where the instance turns on one agent per person (the `chief_of_staff` switch), it works for that person with their own context, connections and memory, reads an About section the person writes at the start of every conversation, keeps their schedules, artifact updates and digest in one pinned home conversation, answers `agnes ask` and `agnes chat` without an agent name, and is where they land after signing in. A separate agent a person had before for this is merged into their Default agent once and retired. It is not listed among Agents, which are the person's AI colleagues.
_Avoid_: Chief of Staff, CoS, personal agent, artifact agent, My artifact agent, executive assistant, Agnes (as a second assistant beside it), the plain chat agent

**Wake**:
One autonomous run of Artifact updates over a batch of the person's Artifact events, in a worker job with no session. It ends in a recorded disposition for every event, never in a chat transcript. Not a chat turn or a scheduled run.
_Avoid_: Poll, tick, scan

**Digest**:
The one Notification Artifact updates send each local day: what it parked for the person and a count of the changes it judged not worth a message. It is composed without a model call, delivered at the person's digest time (the instance default until they choose their own), and its entries are checked against what the person can read each time it is opened. Not a Notification about a single event, and not an Admin queue notification.
_Avoid_: Summary, report, newsletter, roundup

**Instruction Artifact**:
An Artifact an agent follows as its instructions, in chat and in Voice Calls, always at its latest version; a call keeps the version it started with. Its Editors can therefore change how the agent behaves, and a person may use the agent only if they can read the Artifact themselves. When the agent can no longer read it, the agent refuses to work rather than fall back to older instructions.
_Avoid_: Prompt artifact, bound document, system prompt (as the name of the Artifact)

**Instruction Revision**:
One version of an agent's own instructions, the text every person who uses the agent gets. A new one is recorded each time the text changes: an edit, a restore of an earlier version, or the starting text an agent already had when its history began. Revisions are never deleted; restoring an earlier one records a new revision with the same text. The agent's owner reads and restores them. When an agent follows an Instruction Artifact or a template-repo file, its revisions are the fallback text it keeps, not what it follows. Not a Standing Instruction (one person's preference for an agent) and not an Artifact version.
_Avoid_: Prompt version, system prompt change, prompt history

**Working copy**:
A person's private draft of a Markdown Artifact, or of one Markdown Artifact Page, in the web editor: new, or taken from the Markdown source of an Artifact or page they can edit. A person holds at most one per page. Only its owner can read it; it is saved as they type with a revision count and becomes a version of that Artifact or page only when they publish it. A new document that is not published yet can hold **draft pages**, each its own working copy; publishing the document publishes the document and its pages together, and discarding the document discards the pages that were not published. When the page is trashed or Pages are switched off, it stays readable and deletable but cannot be saved or published. Not an Artifact, a version or a comment's suggested text. While its owner holds one for an existing Artifact, only the owner sees the private status **Unpublished changes** on that Artifact. An HTML Artifact has one too, per person, when Agnes edits it for them with the Agnes panel switched on: edits made through Agnes (`to: working_copy`) land there as numbered revisions instead of publishing, an earlier revision can be restored, discarding drops it, and publishing makes it the next version (refused when a newer version appeared meanwhile, unless overwritten). Readers keep seeing the published version.
_Avoid_: Draft (an Artifact's status is `draft`), editor session, scratch copy

**Unsent answers**:
What a reader typed into an Artifact's form and has not sent yet, kept for them in the browser and for their account until they send or discard it. Only that reader sees them; they belong to the version they were typed on. A kept answer counts as sent once a saved form response holds exactly its current value, which the server records in a receipt; editing it afterwards makes it unsent again. The routes and the table call them a draft. Not a Draft Artifact and not a Working copy.
_Avoid_: Form draft (in what a person reads), saved answer, pending response

**Sheet**:
An Artifact whose content is a Workbook rather than a document: a spreadsheet with formulas that its Editors change in the browser, through the CLI or through an assistant, and that readers open as a read-only table with the Workbook to download. An Artifact is a Sheet or a document from the moment it is created and never turns into the other. Not a sheet tab, and not a table from a data source.
_Avoid_: Spreadsheet artifact, xlsx artifact, grid

**Workbook**:
The spreadsheet a Sheet holds: one or more Sheet tabs of cells, values and formulas, exchanged as an `.xlsx` file. A published version of a Sheet keeps the Workbook of that moment, which readers can download.
_Avoid_: Excel file, spreadsheet (for the content of a Sheet)

**Sheet tab**:
One grid of cells inside a Workbook, with its own name, shown as a tab under the grid. Not a Sheet, which is the whole Artifact.
_Avoid_: Worksheet, sheet (alone, for one tab), page

**Sheet draft**:
The one unpublished state of a Sheet, shared by everyone who can edit it: each saved change is visible to all of them at once, and any of them may publish it as a version. Readers never see it. Unlike a Working copy it is not private and not per person.
_Avoid_: Working copy (for a Sheet), personal draft

**Revision (of a Sheet draft)**:
The count of saved changes to a Sheet draft, raised by one with each change. A change is accepted only against the current revision, so a change made against an older one is refused and nothing of it is kept. Not a version, which is what publishing makes.
_Avoid_: Version (for an unpublished change), save number

**Generation (of a Sheet draft)**:
The count of times a Sheet draft was replaced as a whole: by importing an xlsx file over it, resetting it to a published version, basing it on the latest version, or an engine upgrade. A new generation means everyone editing reloads the Sheet. Not a Revision, which counts single changes.
_Avoid_: Epoch, reset count

**Editor assistant**:
Agnes inside the web editor: a person selects text in a Working copy, asks it to rewrite, shorten or make it formal (or types a request), and gets a proposal shown beside the text, which they accept as one undoable change or reject. It also revises a passage to address an open comment, splits a whole document into slides by proposing **page breaks** without rewriting any text, and adds a one-paragraph summary at the top of a document. It writes nothing by itself and has no tools; each person has a daily spend limit. Shown as the **Agnes** tab and the **Ask Agnes** button. Not the Agnes chat, an agent profile or Artifact updates.
_Avoid_: Copilot, AI writer, autocomplete

**Page settings**:
The heading font, body font and width of a Markdown Artifact, chosen with **Page** in the web editor and kept in the document's header (`agnes: font`, `agnes: width`). **Default** is Inter. A published version carries the fonts it uses, so it never changes. Not a design system, which stays provenance for a Markdown document.
_Avoid_: Theme, style, layout

**Nearby artifacts**:
Artifacts, Pages or sections that cover a topic similar to a given Artifact, Page or section, computed from the section index of Semantic search, with the matched sections named. Each has a score saying how much of the given one it covers, which is not a check for duplicates. Not a Knowledge map related link, which an Editor adds by hand.
_Avoid_: Similar artifacts, related artifacts, duplicates, recommendations

**Similar sections**:
From a passage a reader selects in an Artifact's main document, the sections of other Artifacts closest to the section that passage is in, at most one per artifact, found from the same section index as Nearby artifacts. Only the current version is compared and only Artifacts the reader can open are listed.
_Avoid_: Similar passages, related content, similar artifacts

**Content review**:
A list of every Artifact a person can open with the facts for deciding what to keep: age, origin, owner and whether that account is active, Spaces, links from other artifacts' main documents, related links, opens in 180 days where they may see them and other artifacts with the same title, plus moving up to 100 of them to the trash at once, each checked on its own. It never deletes for good and is not a duplicate check.
_Avoid_: Clean-up tool, audit, bulk delete, duplicate finder

**Semantic search**:
Artifact search that ranks by meaning: the current version of each Artifact and of each of its Pages is split into **sections** at its headings, an embedding model the admin connected compares them with the query, and the result is merged with word matching and optionally re-ranked by a second model. Each result may name its **best section**, the heading of the part that matched best and, when that part is on a Page, the Page. When the model cannot answer in time the search is **degraded**: it answers with word matching only. Only Artifacts the person can open are compared.
_Avoid_: Vector search, AI search, smart search

**Keboola GPU**:
The choice of search model that uses a model service from Keboola for Semantic search and Collections. Whoever runs the server switches it on and writes its addresses and models into the instance configuration; choosing it copies them into the search settings, and the admin adds only the access key. The service receives the text of documents and artifacts, search queries and the text found for them, and the Brain's open knowledge questions, source gaps and the memory items compared with them. Not a built-in model, which runs inside the instance.
_Avoid_: Hosted model, GPU model, managed embeddings

**Access end date**:
The moment one way into an Artifact stops granting access: its public link, the Everyone audience, one Group or one person it is shared with. After it the Artifact opens for nobody through that way alone, while any other way (another Group, a direct share, Everyone, the public link) and the owner are unaffected. The share stays listed as ended until its owner removes it or sets a new date. Shown as **Access ends**, and **Ended on** once past. Not the Artifact's Valid until date, which says how long its content stays valid, and not an expiry that removes the share.
_Avoid_: Valid until, expiry, expiration, revoke date

## Apps

**App**:
A hosted web app that runs next to the data, deployed from a git repository, or a linked app that runs elsewhere and is only listed and access-controlled here. The Where it runs filter calls them In Agnes (hosted) and External (linked); the stored values stay Hosted and Linked. Listed in Artifacts as the App kind beside Pages where an instance shows Apps there; otherwise under Apps in the menu.
_Avoid_: Data app (in the interface), dashboard (as the name of the thing)

**App secret**:
A value an App needs from another system, such as an API token, stored encrypted with the App and handed to it as an environment variable on its next deploy; nobody can read it back. The owner, a Collaborator or an Admin sets, replaces or removes one on the App's page, with `agnes app secrets set`, or in the secure form the web chat offers, so the value never passes through the chat. It belongs to the App: it moves with the App to a new owner and is deleted with it. The audit log records who set or replaced it and, for a token, whether it is a Service token or a personal access token and who owns it, never the value.
_Avoid_: App credential, env secret, vault entry

**Service token**:
A token of another system, kept as an App secret, that belongs to a team or a technical account there rather than to one person, so the App keeps working when people leave. The secret form recommends it over a personal access token, which makes the App act as that person and stops working when they leave or lose access. Not a token of an Agnes Service account.
_Avoid_: Bot token, system token, team token

**App draft**:
A private copy of an App's code that its owner, a Collaborator or an Admin changes in the Code tab or with git, with its own preview, variables and secrets, tables and files. The running App does not change until the draft is published. Someone else's App draft opens read-only. Not a Draft Artifact (an Artifact's status) and not a Working copy (a person's unpublished edit of a Markdown Artifact).
_Avoid_: Branch (except in git commands), dev copy, staging app, Draft Artifact, Working copy

**Live version**:
The code a running App was deployed from, named by when it was deployed and its short commit, never by a number. Not an App draft, which is code that has not been published.
_Avoid_: Version 4, release, production copy

**Redeploy** (an App):
Deploying an App that already has a Live version again. Agnes first asks, naming what ships: the live commit again when `main` has nothing new, or the newest commit on `main` and the commits since the live one. The deploy ships exactly the commit it named and restarts the App. An App that clones an external Git repository deploys whatever is on its branch. Not Start, which brings back the last version that ran without deploying newer code.
_Avoid_: Rebuild, restart, reinstall

**Publish (an app draft)**:
Making an App draft's code the App's live code: Agnes deploys it and removes the draft; a deploy still starting keeps the draft. It waits until the draft has been updated from live. Not publishing an Artifact version or a Working copy, and not the Publish surface.
_Avoid_: Merge, promote, ship, release

**Push address**:
A git address of one App's repository with a credential in it, for pushing the App's code. The owner, a Collaborator or an Admin gets one in the Code section of the App's page or with `agnes app git-credential`; it works for 24 hours and only for that App's repository, and each one is a new credential. Not the App's address, which opens the App.
_Avoid_: Git credential, clone URL, push token

**Build apps**:
The permission that lets a group create, deploy and change its own Apps; without it a person can still open Apps shared with them. Granted to a group in Access, where it is listed among the capabilities, and offered as a step in the admin overview. Not the right to open an App (that is sharing) and not an Admin's tools for every App.
_Avoid_: App authoring, publish apps, developer role

**Collaborator**:
A person or a group an App's owner lets change the App too: deploy it, edit its settings, secrets, files and tables, and see its logs and usage. A Collaborator can open the App without a separate share, and can share it and add other Collaborators, but cannot delete it; deleting stays with the owner and Admins. Not a Viewer, who can only open the App. Adding one to an App that reads data as its owner, or to a Service app, needs the owner's confirmation, because their code then runs with that data access.
_Avoid_: Editor (that is the Artifact role), co-owner, contributor, member

**Trash (Apps)**:
Where an App goes when its owner or an admin moves it there instead of deleting it. A trashed hosted App is stopped (a linked App is only hidden, and the app it points to is not touched), its drafts are deleted, and its source code, settings, collaborators and sharing are kept but confer nothing: only its owner and admins can see it, in the Trash view of the Apps list, and the only things they can do are Restore and Delete permanently. Its slug stays reserved, so no other App can take it, and its App tables stay in the catalog and readable. An App left in trash is deleted permanently after `data_apps.trash_retention_days` (default 30, 0 keeps it); that cleanup never deletes the App's tables. Moving to trash is offered only while its rollout switch is on.
_Avoid_: Bin, recycle bin, archive, soft delete

**App table**:
A table an App declares and fills with the rows it collects, such as a form's responses. Listed in the Library as its own kind beside Data packages and queryable by its catalog name once its catalog view refresh finishes, a few moments after it is declared or changed; only the App's owner, its Collaborators and Admins can see or query it, and sharing the App does not share it. Not a table of a Data package, and not something you add to or remove from your agents.
_Avoid_: Data app table, app database, form table

**View** (of an App):
A read-only, named question an App declares in its deployed `agnes-config/views.json`, with optional typed parameters, a row limit and either one SELECT statement or a table. An agent reads an App through its Views and sees only what the App would show whoever the agent acts as, narrowed by the agent's own scope. Not a database view, and not the App's own page.
_Avoid_: Query (alone), report, endpoint, saved query

**UI target** (of an App):
A named step on screen an App declares under `ui` in its deployed `agnes-config/views.json`: go to a page, open a record, fill a field or press a button, with typed parameters. An agent asks for one by name, never by selector, and it runs in the person's open view of the App only; a destructive one waits for the person's Allow. Not a View or an action, which run on the server.
_Avoid_: Selector, DOM command, UI action, screen script

**Not answering** (an App):
A hosted app marked running whose address does not send a page back, checked twice a few seconds apart before it is said. Shown as the app's status on its page, with Try again. Not said when Agnes could not reach the service that runs apps.
_Avoid_: Down, offline, crashed, unresponsive, Running too long

**What agents know** (an App):
The view on an App's Agents section that shows its App description as agents read it: what the App is for, its tabs, metrics and charts, the Views agents can read and the actions they can call. It shows; it changes nothing.
_Avoid_: More info, agent details, manifest view

**Agent access** (of an App):
The App owner's or an Admin's choice, off by default, to let agents read the App through its Views. It is ready only when the App's description is valid and synced; until then agents are refused with a plain reason. Not a grant on the App and not the App's sharing.
_Avoid_: Agent permission, agent sharing, API access

**App description** (for agents):
What an App's owner writes in `agnes-config/views.json` so agents know how to read it: what the App is for, its metrics (with units and thresholds), what its charts show and the Views, and which tab of the App shows each of them. It states facts about the App, not the rules an agent applies. Not the App's description shown in the Library.
_Avoid_: Manifest, agent prompt, metadata

**Job** (of an App):
A command an App's deployed `agnes-config/jobs.json` declares, with a schedule (an interval of at least 5 minutes, daily times, a cron expression, or by hand only) and a time limit. Each time it runs, Agnes starts a one-off container from the App's deployed code with the App's secrets, tokens made for that run only and the App's network limits. A Job of a Service app works with that account's grants; a Job of any other App runs as the App's owner. One run of a Job runs at a time. The Jobs come with the code: a deploy or a rollback replaces them with those of the version it deploys. Not a background job of the server (one unit of work in the job queue) and not an agent's scheduled run.
_Avoid_: Cron job, task, scheduled task, worker job, background job

**Job run**:
One execution of a Job of an App, started by its schedule, a Workflow, the App's owner, a Collaborator or an Admin. It records when it started and ended, how it ended (succeeded, failed, timed out at its time limit, or lost when its container disappeared), its exit code, the last line it printed and the last 64 KiB of its output; the last 50 Job runs of each Job are kept. Its tokens are deleted before it is marked finished. When a Job run of a Service app's Job does not succeed, every Admin gets a Service problem notification once, when that run ends, and it stays open until the Job's next good run; a later run of another Job never announces an older failure again. A run started by a Service Workflow shares that workflow's failure notification.
_Avoid_: Execution, build, deployment, job (alone)

**Job param**:
A value a Job run gets that the Job declares under `params` in `agnes-config/jobs.json`: text, a number, yes or no, one of a few words, a date, a list or an object, required or optional, with an optional line of help. A run by hand, from the CLI or MCP, or from an Service Workflow's step passes them; the run gets them in `/data/params.json` and as `AGNES_JOB_PARAM_<NAME>` variables, and keeps them in its record. A name the Job does not declare, a missing required one or a wrong type is refused before the run starts. Job params are not secret; credentials stay in the App's secrets. Not an App setting, which every run of every Job shares, and not a Workflow binding.
_Avoid_: Argument, option, input, job variable, job setting

**Job right**:
Something an admin lets the Jobs of the Apps bound to a Service account do beyond reading data: manage the groups it owns, report service problems to every Admin, or write access policies for allowed tables. Agnes puts the Job rights only on the token of one Job run of a Service app, never on the App's web part or on a token an admin mints. They belong to the account, so two Apps bound to the same account get the same Job rights.
_Avoid_: Job permission, job scope, job role

**App usage**:
The record of how often an App was opened and by whom, shown as Usage on the App's page. An open is a signed-in person loading the App's page, counted at most once per person per 15 minutes; assets, background requests and a waking App's holding page are not opens. Who opened it is recorded only while Usage tracking is on, which the owner, a Collaborator or an Admin switches on per App, and only they see it. How many times it was opened, without names, is its Open count. Not Access analytics, which is the Artifact equivalent.
_Avoid_: Telemetry, readership, views, hits, page views

**App screenshot**:
The image of an App's first screen that Agnes takes after a new deployment reaches running (at most three openings per deployed code) and shows on the App's card, unless its owner uploaded a cover image, which always wins. Agnes opens the App as a neutral visitor with no name, email or groups, and only for an App that reads data as its owner or a Service account. An app screenshot stops showing when the App changes owner or the identity it reads data as, or when new code is deployed (waking a sleeping App keeps it).
_Avoid_: Thumbnail, preview image (alone), snapshot (that is a stored copy of data)

**App criticality**:
How much an App matters to the people who use it, 1 (most critical), 2 or 3 (the default). The owner or an Admin sets it in the App's settings. Autoscaling grows a more critical App sooner and lets it reach a larger size.
_Avoid_: Priority, importance, tier, SLA

**Autoscaling**:
The agent that reviews every running App on a schedule and decides whether its size fits, reading its memory and CPU use, restarts, logs and recent opens. It moves an App one size at a time and tells the Admins what it decided. Off until an Admin turns it on in Server config.
_Avoid_: Auto-resize, scaler, optimizer

**Autoscaling mode**:
What Autoscaling does with a decision: Dry run records it, Notify only also tells the Admins, Automatic also changes the App's size and redeploys it. New instances start in Dry run.
_Avoid_: Autoscaling level, scale policy

**App Page**:
One page of an App, identified by the first part of its path in the App's address (`/tab-1`), counted in App usage while the instance counts every open. Not an Artifact Page, which is a page within an Artifact.
_Avoid_: Sub-page, tab (the browser can switch tabs without the App's server seeing a page), route, screen

**Open count**:
How many times an Artifact or an App was opened and by how many different people, without names, shown in the Opens column of the Artifacts list, the Apps list and Admin › Apps. Where the instance counts every open, every item has one and everyone who can see the item sees it; otherwise only items with Access analytics or Usage tracking on have one, and only their owner, managers and Admins see it. Who opened an item is Access analytics for an Artifact and App usage for an App.
_Avoid_: Views, hits, page views, readership

**Deployment**:
One attempt to deploy an App: its commit, outcome and error. A succeeded Deployment starts as Not approved; Approved marks it as safe to go back to and makes it the version the Library lists, and the owner can revoke the approval again. Any earlier Deployment that deployed can be rolled back to; rolling back to one that is not approved approves it in the same step. The Deployment running now is marked Live. A Deployment can carry a **Deployment note**: free text of at most 500 characters the owner leaves on that row, for example that it must not be rolled back to.
_Avoid_: Release, build, version (for an attempt that failed)

**Start** (an App):
Bringing a stopped App back by deploying again the newest Deployment that succeeded, never a draft and never a build that failed. Where the instance keeps no Deployment history, it uses the commit the App last recorded. When no version has ever run, Start is refused and the person deploys the latest code instead. It needs Build apps. Not Deploy, which builds the newest code.
_Avoid_: Restart, resume, redeploy (for this)

**Not published yet** (an App):
A hosted App before its first Deployment: it has a name, an address and settings but no Live version, so opening it explains how to publish it instead of showing the App. Its owner pushes code and deploys it; everyone else is told the owner hasn't published it yet. Not an App draft, which is unpublished code of an App that already runs.
_Avoid_: Empty app, created app, not deployed

**Reads as** (an App):
How an App's header, its Who sees what panel and the Apps list details panel name whose data a hosted App reads, for its owner, Collaborators and Admins: Reads as you, Reads as <owner>, Reads as each person or Reads as <service account>. Everyone else reads You see <owner>'s data, You see your own data or You see shared read-only data instead. When the App's Service account is deactivated, both say the App can't read data. Not a Data identity, which is an Artifact's setting.
_Avoid_: Runs as, run-as user, data owner, reads with each person's access

**Can see** (an App):
What People & access and the Share dialog call a person or group that may open an App without changing it, beside Collaborators, who can also change it. It is the App's sharing, not its data: what they see inside the App still depends on how the App reads data (see Reads as). Agents shared the same way are listed as Can use.
_Avoid_: Can open, viewer access, read access

**App conversation** (an App):
A conversation a person starts from the Ask bar of an App opened inside Agnes, kept with their account and private to them. It also appears among their chats, marked as asked in that App.
_Avoid_: Ask chat, app chat history, delete (for archiving)

**App settings panel** (an App):
The panel that opens beside an App shown inside Agnes, titled Settings for the owner, a Collaborator or an Admin and Details for everyone else. It is grouped by task (About, Access, Data, Agents, Operations, Variables & secrets, Runtime, Alerts) and the address names the open group. Not the App's own page, which stays for drafts, linked Apps and Apps in the trash.
_Avoid_: Settings page, settings tab, config screen

**Operations** (an App):
The full-width view of an App's Deployments, logs, Jobs and usage, opened from the App settings panel in place of the running App, with tabs and Back to the App. Only the owner, a Collaborator or an Admin sees it.
_Avoid_: Admin view, ops page, console

## Brain

The one place, behind the `knowledge` switch, where people see what Agnes knows about the business: definitions, Company Decisions and organizational Memory Items, grouped into Topics.

**Brain**:
The rail destination that gathers what Agnes knows about the business, grouped into Topics. It replaces Library and Decisions in the menu while the `knowledge` switch is on; its address stays `/knowledge`.
_Avoid_: Knowledge (as the page name), knowledge base, Library (for the whole place)

**Your Brain**:
The overview a person's Brain opens on behind the `brain_home` switch: a search, every Brain page on the map of its Brain parts with a count where one exists, counted only from what that person may read, and what waits for them on Needs Review. Admins also see totals across all people. Agents read the same overview with `agnes brain overview` or the `brain_overview` MCP tool.
_Avoid_: Brain dashboard, home page, Knowledge overview

**Brain part**:
One of the four columns of the Brain map, in order: Conversations, Learning, Your Brain and Answers. Every Brain page belongs to exactly one part; the Brain menu, the map on Your Brain and the admin map on Admin › Brain are built from one list of Brain pages.
_Avoid_: section, area, Brain Space (a different thing)

**Topic**:
One business concept in Brain, such as ARR or Churn, with the definitions, Company Decisions, Memory Items, Certified Queries and data packages that belong to it. Topics are built once from everything in Brain, and each viewer gets only the items they may see.
_Avoid_: Concept page, entry, Conversation Topic or Agent Topic (different things)

**Brain definitions used and accepted**:
The share of analyzed conversations with a Brain definition that applied (a metric or glossary term the agent looked up, or an organizational Memory Item it found, was cited or was given) where the answer used one without a problem shown, the task succeeded and the user did not react negatively. Shown on Admin › Session analysis.
_Avoid_: Fact use rate, memory hit rate, Brain accuracy

**Brain autopilot**:
The rollout switch under which Agnes approves or rejects each company Memory proposal itself with one model call, with no memory checks, no Memory Domains limiting reach and no person asked before storing. A decision shows as **Approved by Agnes** or **Rejected by Agnes** with its reason. Conflicts, agreed definitions and widening an item still go to people, unless the Autopilot reach is everyone.
_Avoid_: auto-approve (the older `approval_policy: auto` rule), AI review

**Held for people**:
An open company Memory proposal that Brain autopilot leaves to a person instead of deciding it, with the reason in plain words: it contradicts a stored Memory Item, names an agreed definition (a metric or glossary term; admins see which one each word in the proposal matched), would widen an item's Reach, was moved in by an admin, is a Memory Note suggested for everyone, was passed to the Decision Owners, or comes from files whose readers Agnes cannot tell. It is the reason the proposal waits; an earlier memory check result is not.
_Avoid_: Waiting (the review status without autopilot), Couldn't check

**Needs Review**:
The Brain list of what waits on the viewer: items that disagree, Company Decisions recorded in their name, open questions they can answer, definitions they own that need a look, and Memory Items to approve.
_Avoid_: Inbox (a different place), to-do

**Brain Score**:
A number from 0 to 100 for one run of a Brain Score set: the average over the answers each Persona should get, full for a right answer by a trusted path, less for a sourced or improvised one, none for a wrong one. Expected refusals count on their own Access line and leaks on their own, so neither moves it; a run that stopped early has none.
_Avoid_: eval score, accuracy, benchmark

**Brain Score set**:
Questions an admin keeps in Brain, each with an Expected answer per Persona, and the Personas who ask them. Every run is stored, so runs compare.
_Avoid_: eval set, test set, dataset, question file

**Story**:
An optional part of a Brain Score set: chats the set's Personas say and Brain steps between them, played through the real Brain before the questions are asked, so a run checks what Agnes answers after it was taught or corrected. What it writes is Hidden test data, and each step's checks are graded in the run.
_Avoid_: scenario, fixture, test case

**Story recording**:
The model answers a Story's Brain steps got when an admin recorded it, kept with its Brain Score set. Later runs replay them instead of calling the model, so the story costs nothing and comes out the same, until the story changes or a step asks something the recording does not have.
_Avoid_: cassette, fixture, cache

**Persona** (scoring):
A real person's account a Brain Score set answers as, with their groups, data packages and row rules and with admin powers off, the rule of View as them. Only an admin who may view as that person adds, runs or reads it; a run never shows in that person's history, memory or budget.
_Avoid_: test user, impersonation

**Expected answer**:
What one Persona should get for a question, in plain words: the figure, where it comes from and what would be wrong, or that it should refuse. Agnes says back in one sentence what it will check.
_Avoid_: ground truth, gold answer, expected value, answer type

**Answer changed**:
A result where Agnes reached a new figure by the same trusted path, with the same definition and period, as its last right answer, so the data probably moved. It counts once an admin confirms it, which updates that Persona's Expected answer, or rejects it as wrong.
_Avoid_: drift (in text people read), stale answer

**Leak** (Brain Score):
A result where a figure or name the Expected answer says must not appear does appear, even inside a refusal. Never averaged into the Brain Score; shown on its own red line.
_Avoid_: failed refusal, breach

**Asked back**:
A result where Agnes asked a clarifying question instead of answering. It counts as not right.
_Avoid_: clarification, needs input

**Reach**:
The people a Memory Item reaches in a conversation: everyone, or certain groups. It follows from the item's Memory Scope and from who its Memory Domain is shared with. Admin pages show it as **Reaches**.
_Avoid_: Audience (in text people read), visibility

**Autopilot reach**:
The instance setting (`corporate_memory_v2.autopilot_reach`) that decides who company knowledge reaches under Brain autopilot: **groups** (the default) keeps a Memory Item with the group it was kept for, and widening it waits for a person; **everyone** proposes new and changed knowledge for everyone and lets Agnes widen a group's item, except one in a Sensitive Domain, one holding a secret, or one from a private conversation. **Widening** (`agnes admin memory autopilot widen`) applies it once to the items already kept for a group.
_Avoid_: share by default, public memory

**Sensitive Domain**:
A Memory Domain an admin lists under `corporate_memory_v2.sensitive_domains`, such as HR or Legal, whose knowledge keeps its group Memory Scope when the Autopilot reach is everyone. It changes nothing while the Autopilot reach is groups.
_Avoid_: private domain (private reads as a secret in settings), secret domain, restricted domain

**Brain** (the place a Brain Page lives):
Company, for everything that reaches everyone, or a Memory Domain that is shared with groups and not with everyone. Who may read a Brain's pages follows the Brain live: Company any signed-in person, a domain Brain the people who receive that Memory Domain. A Memory Item in two domains appears on a page in both Brains.
_Avoid_: reach, audience (in text people read), group Space

**Settled by agreement**:
How Brain autopilot settles a contradiction without a person: one Memory Item can have several competing versions, and the version that more people independently said (at least two, more than stood behind the stored item and more than any other version) is applied, and the others are closed. One person against the stored item, a tie, or an item a person already settled stays with people.
_Avoid_: majority vote, auto-resolve, consensus (alone)

**Brain Space**:
The Space where one Brain reads company memory as Brain Pages: **Brain · Company** for what reaches everyone, **Brain · Finance** for the Finance Memory Domain. A person sees the Brain Space of every Brain they may read, and its index groups the Brain Pages by Memory Domain or function. Agnes Brain publishes and arranges it; Memory Items stay the truth behind it. There are no combined group Spaces.
_Avoid_: Brain (the rail destination), knowledge base, wiki, Area

**Brain Artifact**:
A Final Artifact its owner or an admin sourced for the Brain (the **Sourced for the Brain** box when it is marked Final). Sessions are told to check Brain Artifacts before other artifacts; each is listed on its Brain's page and found first by artifact search, with its summary, and the Brain picks its Memory Domain. No Brain Artifact's summary or content is pushed into sessions.
_Avoid_: Brain reference, indexed artifact, Library

**Brain Page**:
One page about one subject, such as MRR, written by Agnes for people in plain prose as a Markdown page from at least three Memory Items (fewer when one is a whole procedure), with a short "In short" at the top. Brain Pages have origin `brain`, live apart from ordinary artifacts and are listed under the Brain menu. Where two people disagree, it says so and who said what. Under Brain autopilot it can end with a short part for definitions of its subject that nobody has settled yet, which are not facts. Agnes publishes and rewrites it when its memory changes; people never edit it, they comment. The facts of subjects with fewer items share one page per Brain, **General**, until their subject has three and gets its own page.
_Avoid_: Topic Page, Area, wiki page, article, Topic (a business concept in Brain)

**What the Brain learned**:
The page in the Brain Space (`/brain/learned`, behind the `brain_learned_page` switch) that tells what changed in company memory this week and why, read from recorded events rather than from page text. It shows the open contradictions (a Disputed Memory Item with an open decision request), most people first, and for admins **Improvements**: Open Knowledge Questions asked by several people, those asked once, and missing data (open source gaps). Each change in its feed is one kind: **Learned** (a new Memory Item), **Corrected** (its statement changed), **Removed** (retired), **Contradiction settled** or, for admins only, **Refused** (an Improvement Proposal that Agnes or a person rejected). **Undo** retires the Memory Item and is offered only to people who may retire it.
_Avoid_: Changelog, activity log, history (alone), audit log

**Source Note**:
The small marker in the margin of a Brain Page next to a sentence. Clicking it opens a card with who said it and when; the words themselves show only to Domain Owners of the item's domain and admins, and the link to the conversation only to people who may open it.
_Avoid_: Footnote, citation, Sources table

**From the Brain line**:
The line under a web chat answer that used a Brain Page: "From the Brain", the page's title as a link and, while the fact the answer used was taught or last changed in the last 30 days, "taught by" the person who last changed it and how long ago. One line per page, at most three. It shows only when the answer linked the page, cited a fact on it, or named it after opening it, never because the page was loaded at the start of the conversation.
_Avoid_: citation, Brain badge, answer source

**Suggested Change**:
How an open Improvement Proposal on a sentence of a Brain Page is shown: beside the page, with the current and the suggested text and its checks, only to the people who may decide it (the item's Domain Owners and admins), who accept or reject it there. It is not page content for other readers, and it is the same proposal that waits on the Review page, not a second object. A person's comment on a sentence, or text they put forward with Suggest text, becomes one after the improvement agent and the checks have looked at it.
_Avoid_: Suggestion (the word names no decision), pending edit, draft statement

**Suggest text**:
The action on a selected sentence of a Brain Page that opens a comment starting with "Suggested text:" followed by the replacement wording. It never edits the page; the comment goes through the same checks and approval as any correction.
_Avoid_: Edit statement, propose edit

**Hidden test data**:
The rows a Brain Score run writes into the Brain's tables while it tests the Brain on a real instance, tagged with the run. Only admins can see them; every other reader of the Brain (Brain Pages, the AI judge, agreement, search, what a session receives, What the Brain learned, cards and notifications) and the telemetry export skip them. While a run is bound, it cannot change a real row: a correction it approves to a real fact changes the run's own copy of that fact, which the run reads in place of the real one. Nothing it causes reaches a person or the job queue: every notification, push and follow-up job is held back and recorded with the run instead. They are deleted 7 days after the run, or at once by an admin.
_Avoid_: Test rows (alone), sandbox data, fake data

**Instance mirror**:
A staging instance's copy of another instance's finished sessions and Brain knowledge: every hour the target asks the source what is new and settled and copies it, so people test on the target with the same data. A start date (`instance_mirror.since`) can limit the sessions to recent ones, while Brain knowledge is always copied in full. Private, restricted, erased and memory-off sessions never leave the source, and the target deletes a copy the source no longer lists. Every copy is marked, and no Brain step that calls a model or contacts a person acts on a copy unless an admin releases it as a sample, so the target never pays to analyse what the source already analysed. The two instances are the *source* and the *target*.
_Avoid_: Sync (alone), replica (the target keeps its own data beside the copies), prod copy, Support Mirror (that one mirrors issue reports to a tracker)

## Memory

What Agnes keeps between conversations, in one store. Every memory item has a Memory Scope: the organization's reviewed knowledge reaches everyone or a group; a person's notes reach only them; an agent's notes reach its runs. Nothing crosses scopes on its own: a Memory Note never becomes organizational knowledge without going through Company Memory's review. Where they disagree on a definition, metric or business rule, the organization's knowledge wins; a note only shapes how answers are presented and what a person focuses on.

**Company Memory**:
The organization's shared knowledge about how to read its data — rules, caveats, known pitfalls — curated and reviewed, and given to every agent that may use it.
Brain lists it as Company memory, and Settings › My memory shows each person the part they get. Where a person settles a contradiction, what it holds is shown as **In the Brain now** beside the **New statement**, and the question reads "Which is right about <subject>?", never naming company or corporate memory. Once settled, the page shows the statement that was chosen as **Picked** when it is no longer what the Brain says, what the Brain says as **In the Brain now**, and a new statement that was turned down as **Not kept**.
_Avoid_: Corporate memory, Learned, knowledge base (alone), shared memory, memory (alone)

**Memory Signal**:
A sign, found by session analysis in a conversation, that a person taught or corrected knowledge about the organization, that what is written down about its data is wrong, out of date or silent, or that knowledge the conversation needed is missing — stored with a verbatim quote as evidence wherever one exists. A fact a person states in chat and chooses to suggest for everyone is also a Memory Signal (an explicit capture), recorded the moment they choose, and so is the general version of an active Memory Note its owner suggests for everyone; one captured without that choice never counts as support. A note an external knowledge base has already approved (today, Keboola Kai's approved notes) is a Memory Signal too, marked Approved Upstream; deleting or editing the note upstream withdraws the evidence for its old text. Input to Company Memory, never delivered to agents on its own.
_Avoid_: Signal (alone), lesson, insight

**Fast Path**:
The route that analyses a conversation at once, without the quiet period, when a classifier on the server, or a Decision Model, scores one of the person's messages as a correction or a taught fact. Session analysis still decides whether there is a Memory Signal, and approval is unchanged. Behind the `brain_fast_path` switch.
_Avoid_: Priority lane, express capture, fast capture

**Approved Upstream**:
The mark on a Memory Signal or Improvement Proposal whose knowledge an external knowledge base's own reviewers have already approved. By default a person still reviews it; an instance may opt in to trusting it, and then only once memory checks have verified it.
_Avoid_: Pre-approved

**Memory Item**:
One statement Agnes keeps between conversations, with a Memory Scope and immutable revisions. In an organizational scope it is approved knowledge — a definition, a source of truth, a business rule — with domains, approved through an Improvement Proposal; in a person's or an agent's scope it is a Memory Note, and its owner approves it. A person can dismiss an organizational item they receive; it then stops reaching them, and only them. A retired item keeps a record of who retired it, the proposal that did, if any, and why.
_Avoid_: Knowledge item (the removed legacy store), memory (alone), fact

**Disputed Memory Item**:
An organizational Memory Item that an open Improvement Proposal says was never true, waiting for a person to decide which statement holds. It is still delivered, marked as disputed, so an answer does not present it as settled, and it stops being disputed once the proposal is decided either way. The proposal applies by itself only when a Decision Owner for every domain of the items it contradicts wrote and confirmed the newer statement themselves and those items reach the whole organization; otherwise their Decision Owners, or the admins, get a Decision Request with both statements.
_Avoid_: Contested, conflicted, Attribute Conflict (a different thing in the fact graph)

**Memory Scope**:
Who a memory item is kept for and delivered to: everyone, one group, one person, an agent for everyone who runs it, or an agent for one person who runs it. A group is named by its id, so renaming the group changes nothing. Domains are a separate axis: a scope says who, a domain says about what. The admin pages show the result of both as **Reaches** (Everyone, the groups, or Admins only), next to the item's **Domain**. A proposal can carry a **suggested scope**, the narrowest one its filer judged right, such as the one person a Brain Score answer was asked as: **Reaches** then reads **Only** that person, the approve dialog starts from it, and approving at it adds the item to that person's own notes; a reviewer widens it on purpose. In the approve dialog **Reaches** shows the result before approval, and the scope changes only after **Change who it reaches**: the organization-wide scope reads **Everyone who receives its domains** while the item has domains, because they still limit who it reaches, and **Everyone** otherwise.
_Avoid_: Audience (the field's old name), visibility, share

**Audience Hint**:
Who the signal pass judged a lesson to concern: `org-wide` (anyone in the organization), `team` (one team, group or project) or `personal` (only the person who taught it). It is advice for the reviewer, not a Memory Scope: on its own it never decides who an item reaches. Admin pages show it only when it adds something, as one line under **Reaches** ("From 1 person in 1 conversation" when one person's knowledge would reach everyone, "Kept to Finance, as one team's knowledge"), never as a label of its own. A new proposal hinted `team` is proposed for its author's one group (a group not everyone belongs to), or, when the author is in several, to the one of them granted the proposal's memory domain, waiting for a person to choose when no single group fits; only a person can widen it. Under automatic approval an admin chooses which hints may apply without a person; `personal` never does.
_Avoid_: Audience (alone), audience tier, scope

**Improvement Proposal**:
A proposed change to what shapes agent behavior, with its evidence and how many distinct users support it, waiting for a reviewer or an explicit policy. For memory it creates, updates or retires an item, or resolves a conflict between items. Nothing changes an item except an applied proposal or a reviewer retiring it. One piece of knowledge waits in one proposal: knowledge about the same task as an open proposal of the same domains and Memory Scope, such as a caveat to a recipe, is combined into it with the evidence of both, and a reviewer can merge one such proposal into another. The one merged away is a **merged proposal**: it is closed, names the proposal that now holds its knowledge, and never changes an item.
_Avoid_: Suggestion, candidate, pending item, duplicate proposal (for a merged proposal). On a Brain Page an open proposal is shown as a Suggested Change.

**Review Status**:
The one line a waiting Improvement Proposal shows on the Review list: the next step for the person looking at it, worked out from whether they may decide it (**Ready to approve**, **Wait for the checks**, **Needs a Finance curator**), with its check result as a second line. It groups the Waiting list: Ready to approve, Needs your input, Needs a fix, Waiting for checks, Someone else decides. It is not the proposal's decision state (Waiting, Applied, Rejected) and not its check state alone.
_Avoid_: Next step column, Check column (as two columns for one status)

**Domain Owner**:
Someone who reviews, approves and rejects improvement proposals and retires items for a memory domain without being an admin, through a `memory_domain_curation` grant on that domain. A Domain Owner approves only proposals whose every domain they own; on a proposal that also names a domain they do not own, they may **co-sign** it for their own domain ("Looks right for Sales", shown as "Sales: approved by Tomás"), a note for the admin who decides it. A Domain Owner may pass a question or a proposal they may decide to the domain's Decision Owners, with a reason, instead of deciding it. Owning a domain this way is not holding its decision rights.
_Avoid_: Memory Curator, curator, moderator, knowledge admin

**Memory Domain**:
A named label an admin creates (Finance, Engineering) that a memory item or improvement proposal carries to say what it is about, and that also limits who receives the item: an item in a domain reaches only the groups the domain is shared with, through a `memory_domain` grant, and admins. An item in no domain reaches everyone its scope names. A domain shared with nobody keeps its items from everyone but admins, which the admin pages say in plain words ("Reaches: Admins only"). The admin pages show the domain as **Domain** and the computed result as **Reaches**, never as one combined label; Brain groups its topics by Domain too.
_Avoid_: Subject, Area, Conversation Topic (what a conversation is about), Topic, category, bucket, collection, memory collection

**Improvement Agent**:
The scheduled job that turns memory signals into improvement proposals: it compares each signal with the nearest memory items and open proposals and proposes the smallest change, or none. Its policy is the editable instructions of the seeded `memory-improvement` agent profile. It can never apply a proposal.
_Avoid_: Curator (a person), memory bot, extractor

**Improvement Loop**:
How Agnes learns from use: conversations yield memory signals, the improvement agent turns them into improvement proposals, memory checks test them, a person or an explicit policy decides, and what is approved is delivered to agents. Reviewers, including memory curators, work the whole loop on one page, Improvement, whose Company memory tab is the approved knowledge itself; the loop also carries proposed semantic-layer edits, so the page is named for the loop, not for memory.
_Avoid_: Learning pipeline, memory pipeline, feedback loop (alone)

**Waiting Count**:
How many improvement proposals wait for a decision on Review: the open memory proposals plus the open semantic-layer edits, which Review shows with the action *Edit*. The Review tab, the admin Overview, the *Proposals to review* Inbox item and the Improvement badge show this one number, under one name; the badge adds open questions and source gaps, and its label names each part. Review's filters and the counts beside them cover every proposal, not the page loaded so far, and a proposal with no domain is filtered as *No domain*.
_Avoid_: Queue size, backlog (alone), pending count

**Source Gap**:
Something a conversation showed to be wrong in the data Agnes has, or wrong or missing in what is written down about it. It is either a fix to make, something someone must correct in the data or the documents, which goes to the owner of what it names when there is one and to the admins otherwise and never becomes memory; or knowledge, a rule a later answer must follow, which an admin may promote into a memory proposal.
Under Brain autopilot a Source Gap is one brief per subject: a table, a table to build from data Agnes has, an access setup, or a document people or agents read. Later remarks about the same subject join it and the brief is rewritten, so a subject has one open gap. An undecided definition and a detail of one conversation never become a Source Gap; data Agnes does not have is a Data Request.
_Avoid_: Data gap, documentation bug, knowledge gap, Data Request (the data is not in Agnes)

**Can't-Answer Report**:
What an agent files when it cannot answer because something is missing: the question, what is missing and where it looked, never an answer. Each one goes to the queue for what is missing, such as a Data Request, and only its reporter and the admins see it.
_Avoid_: IDK tool, gap report

**Can't-help card**:
The card the web chat shows under an answer the agent could not give: one sentence on why, and at most two next steps the person can send with a key, such as asking for access. It is part of the answer and files nothing; when the agent also filed a Can't-Answer Report, the answer says so.
_Avoid_: Can't-Answer Report (that is the filed report), refusal card

**Data Request**:
A request, gathered from Can't-Answer Reports, for data that is not in Agnes at all. There is one open request per missing thing, and reporting it again adds the reporter to it without telling them that anyone else asked. Session analysis also adds a conversation the assistant could not answer for lack of data when no report was filed in it; such a report reads *Found by session analysis*, counts its person among the people without listing or telling them, and brings the request to the admins' Inbox only once a person reports it too or two conversations hold it. A report may carry a **source hint**: where the person said the data lives (a system, a schema or table, a report or dashboard that already uses it) together with their own words saying so. An admin may mark an open request **in progress**, which its reporters see on their own reports, and resolves it as added, a duplicate of another request or declined; the people who reported it are told when it is added or declined.
_Avoid_: Source Gap (the data is there), data ticket

**Open Knowledge Question**:
Something people needed the organisation to have decided or written down, and it had not, gathered from every conversation that ran into it, whatever its wording. Its wordings are the different ways people asked it: they are grouped when their conversations share a Conversation Topic and their words overlap, or when an admin merges them, and an admin can split a wording out. An admin answers the question, and the answer goes to review as an improvement proposal like any taught fact, dismisses it, or requests a decision; whichever happens closes every wording. An admin can also decide it in one step: an answer drafted with Agnes and edited is approved as a Company Decision in their name, as an answer that goes to review, or as a proposed note on an existing metric. The people who asked it are then told it was answered, in their own wording, once the result reaches them: at once for a Company Decision or a metric note, and when the proposal is applied for an answer that went to review. A Domain Owner of its domain who was asked it may also request a decision from the domain's Decision Owners, with a reason. An answered or dismissed question comes back when a conversation the decision did not consider asks it again, so answered is a state, not an end.
_Avoid_: Knowledge gap (reads as a gap in a written-down source), open question (alone), missing knowledge, variant (for a wording)

**Improvement Summary**:
What was improved in a period: the Open Knowledge Questions answered or decided, with how many people asked each, the Company Decisions made, and the knowledge that reaches the whole organisation approved, written to paste into an organisation's own release notes. A question about a person, pay, health, a client or another sensitive subject is counted but not listed. Admins open it as Improvement summary on the Open questions page.
_Avoid_: Changelog and What's new (product changes to Agnes itself), digest (a summary of what waits on someone)

**Memory Check**:
A question with the claim its answer must state, judged for meaning by a model, and phrases a wrong answer would contain, run against an agent with and without a proposed memory change to show whether the change makes the answer right. A proposal is verified when the check passes clearly more often with the change than without it, and no neighbouring item's check gets worse (with fair check scoring on, worse by at least the required improvement). With fair check scoring on, a neighbouring item's check counts only when it last passed cleanly with its own item, and a check whose question holds most of its answer is flagged as one that *may give away its answer*. When the proposal is applied, its checks become the item's checks. A proposal's check state is *Queued*, *Checking*, *Verified*, *No clear gain* (it gained less than the required improvement; when every answer failed both with and without the change, even after its checks were drafted again once, the reason reads *checks could not show this helps*), *Failed* (a check got worse with it; that check is marked *Got worse*) or *Couldn't check*, shown beside its decision state (Waiting, Applied, Rejected) and never mixed into it. A new item whose checks the assistant already passes without it, and no better with it, is *already known*: under automatic approval it can be rejected by the policy instead of waiting for a person. A check *stopped early* ended once the proposal could no longer pass, without running its remaining attempts; it settles only on what the answers already given prove, and its page says which runs finished.
_Avoid_: Test, eval (alone), validation, data probe (a different instrument that checks a claim against the data)

**Memory Reach Comparison**:
The success rate of conversations a Memory Item reached (delivered to them, returned by a search or cited) beside conversations in the same Conversation Topics that none reached. It is observational, not a measure of effect: who an item reaches isn't random, and reaching a conversation doesn't mean it was used. A Memory Check is what tests whether an item changes the answer.
_Avoid_: Impact (for this comparison), lift, effect

**Memory Use Report**:
For each approved Memory Item, how many conversations it was loaded into, how many found it through a search, how many answers cited it, the context it cost, and its Candidate Misses. A citation can only be told apart from a search in web chat. It counts what is recorded; an answer that followed an item without citing it reads as not used.
_Avoid_: Usage report (alone), memory analytics, Memory Reach Comparison (the success-rate comparison)

**Candidate Miss**:
A conversation where an approved Memory Item may have applied but was neither loaded into it nor cited: the conversation is in a Conversation Topic where the item was cited elsewhere, or its summary names what the item is about, and the item could have reached its person. It is unconfirmed until someone, or a model, judges it.
_Avoid_: Miss (alone), missed memory, false negative

**Memory Use Judge**:
A paid run, started by a super admin with a spending cap, in which a model reads each conversation's summary and final answer and decides, for every approved Memory Item that was loaded but not cited or is a Candidate Miss, whether it applied and whether the answer used it. It confirms or rejects what the Memory Use Report can only count, keeps counts per item and changes nothing in memory.
_Avoid_: Memory audit, usage eval, judge (alone)

**Memory Re-check**:
A memory item's own memory checks run again, on a schedule or when asked, against what agents receive today, to show the item is still true and still changes the answer. Only the item as delivered is tested, never a version without it. A check that stops passing opens an improvement proposal to update the item; a re-check never changes the item by itself, and one that errored is no verdict at all. An item addressed to one group is not re-checked, because the check runner cannot act as the group.
_Avoid_: Re-verification, revalidation, health check

**Candidate Overlay**:
What a memory check's run sees instead of the delivered memory: the same bundle with the proposed change applied, as it would be after approval. Only check runs receive it.
_Avoid_: Preview, sandbox memory; not the Effective Document (a semantic model with its annotations applied)

**Memory Notebook**:
An agent's Memory Notes: those for everyone who runs it and those for each person who runs it, kept between conversations and used only by that agent. Its owner sees both, curates them and decides whether the agent may write: not at all, by proposing notes for approval, or directly. A run uses the notes for everyone, and a person's own notes only when that person is the run's one reader, so the owner's runs never use a colleague's notes until the owner shares them. An admin sees an agent's notes for everyone, never the notes kept for one person.
_Avoid_: Agent memory (alone), memory (alone; corporate memory is the organization's shared knowledge, a different thing), knowledge base

**Memory Note**:
A Memory Item in a person's or an agent's scope, such as a standing preference for how answers should look or what a person works on. A note the agent proposes is either Stated (the person said it outright) or Observed (the agent noticed it across a conversation and says what it saw). A note counts only once it is active, and it may replace an older note, which is retired when the replacement becomes active. In search results a note is labelled *your note* (the person's own) or *agent note* (the agent's), beside the organisation's items, labelled *organisation*. Where the instance turned it on, an active note's owner can suggest it for everyone without giving it up: only a general version of it, without names, which the owner approved, reaches the organisation's reviewers as a Memory Signal, and the note stays as it is, privately linked to the outcome.
_Avoid_: Memory (for one item), fact, preference, Decision (a Company Decision is the organization's, never one agent's note)

**User Memory**:
A person's own Memory Notes, as their Private Conversations with their default agent and with the agents they own use them: the active notes are read when a conversation starts, and the agent may propose new ones. A Claude Code or Codex session on the person's own computer writes to the same notebook once the person says yes, and records which session the note came from. It exists only on an instance that turned it on; a person can turn it off for themselves, and still suggest a fact for everyone, and can start a single conversation without it. Only the person reads their notes; an admin sees how many there are, can erase them, and can screen the notes saved automatically for sensitive topics, which shows counts by category and by owner, never a note's text, and can take the flagged ones out of use for their owner to restore.
_Avoid_: Personalization, profile, chat history, long-term memory

**Conversation without memory**:
A conversation the person started with memory off: it loads none of their Memory Notes, the agent proposes none, and it neither searches earlier conversations nor is found by a Past Conversation Search. The choice is made before the first message and cannot change afterwards.
_Avoid_: Incognito chat, private chat (it is saved like any other), temporary chat

**Private Conversation**:
A conversation whose only reader is one person and whose output reaches only them: their own chat, Slack direct message or call with their own key, with nobody else joining, sharing or driving it. Only a Private Conversation receives the person's Memory Notes, and only with their default agent or an agent they own. A conversation one agent opened in another agent is private only when every conversation above it is private to the same person, on agents they own. Not a Conversation without memory, which loads no notes at all.
_Avoid_: solo session, personal chat, private chat

**Past Conversation Search**:
The agent's keyword search over a person's own earlier plain web chats, used when their Memory Notes do not answer a question about an earlier chat. It runs only where the person alone reads the answer and follows User Memory, so it is off where User Memory is off and in a Conversation without memory.
_Avoid_: Chat history (the list of conversations), session search (the admin search over sessions), recall, memory (alone)

**Standing Instruction**:
A lasting preference a person gives one agent ("from now on answer in Czech"), kept for that person and that agent and followed in every run of that agent for them: their chats, their schedules and Run now, a conversation one of their agents opened in another on their behalf, and the Wakes of their Artifact updates. The agent records it the moment the person says it in a chat they type themselves, as the person's own words, and tells the person what it kept; it is never taken from a document, a tool result or an unattended run. Each person's are private to them, so in a shared chat or a Slack thread an agent follows only the ones its owner shared. An agent's owner may share one of their own with everyone who uses the agent; sharing fixes its wording at that moment. Rules a person gave for their Artifact updates are Standing Instructions. Not a Memory Note (what the agent keeps for itself about the person's work, which the agent's owner may read) and not an Instruction Artifact (what defines the agent). Exists only where standing instructions are turned on.
_Avoid_: Agent instructions (those define the agent, see Instruction Artifact), rule (the earlier Artifact updates word), preference, system prompt, memory (that is Memory Note)

## Personal Knowledge

A person's own notes, kept by their Scout engine and hosted by Agnes for that person alone. Interface text says Scout where it means the Scout product (its engine, its runs, its plugin); the thing Agnes stores is the Personal Knowledge Repository.

**Personal Knowledge Repository**:
A person's own git repository of notes about their work (people, projects, decisions, action items), kept by their Scout engine and hosted by Agnes for them alone. Only the person reads it, and their agents read it only in a Private Session (in a Slack direct message, only the notes not marked private); admins see its size and can erase it, never its content. Nothing in it or learned from it reaches another person's agent, except a Shared Area the person opened to that other person. Personal Memory Notes drawn from it stay in the person's own notebook and reach only their own Private Sessions. Scout calls the same thing the vault.
_Avoid_: Vault (in Agnes, the store of secrets), Scout vault, knowledge base, notebook (a Memory Notebook is an agent's notes), second brain, Collection (a Collection can be granted and admins read it)

**Local-Only Path**:
A folder or file of a person's Scout vault that never reaches Agnes: by default only machine files, and trading wherever the vault has it. Personal notes are not Local-Only; they sync and are private to the person. The person may add paths, and Agnes refuses any change that would bring one of them in.
_Avoid_: Excluded path, ignored path, private folder (a private note is a different marking)

**Shared Area**:
A folder, or a single note, of a Personal Knowledge Repository that its owner shared with named people or groups, read-only, through their own agents. The owner marks it in their own vault. Sharing names people and groups, never a role, and never the whole organisation.
_Avoid_: Public, published (nothing leaves the instance), lend (that is a Collaborative Session, where a person's live access runs for others), federation (Scout's word for the policy keys only)

**Shared With Me**:
The notes of other people's Personal Knowledge Repositories that are shared with the caller, read only on the caller's own credential or in their own Private Session.
_Avoid_: Inbox, public notes, team notes

**Share Read**:
One read of a shared note by a person or agent other than its owner, recorded for the owner, either opened in full or shown as a snippet in a search result. It never records what the reader searched for.
_Avoid_: Access log, view

**Repository Writer Lease**:
The right to write a Personal Knowledge Repository, held by one place at a time, the person's own computer or Agnes, for a bounded time, so two Scout Runs never write it at once. Reading needs no lease, and a holder that lost the lease cannot write afterwards.
_Avoid_: Lock, sync lock, Lease (alone; a durable turn's lease is a different thing)

**Scout Run** _(not built yet)_:
One unattended run of the Scout engine in one mode (briefing, consolidation, dreaming or research) over a Personal Knowledge Repository, on the person's computer or in Agnes as a run of the person's own agent. In Agnes it holds the Repository Writer Lease for its whole length and is paid from Agnes's budgets.
_Avoid_: Scout session (a session is one chat's runtime), Scout job (a job is one unit of background work)

## Decisions

What the organization has decided and every agent must follow, and the questions it has not decided yet. A Company Decision is authority, not evidence: Company Memory, documents and conversations never change or outrank it, and no agent or automatic policy ever records one.

**Company Decision**:
A choice the organization has made that every agent must follow, such as a policy, a definition or a standard, with who decided it, when, why, and which Memory Domain it governs. It stays in force until a later Company Decision supersedes it or a Decision Owner retires it, and only a Decision Owner, never an agent, records one. One recorded on someone else's behalf binds nothing until that person confirms it.
_Avoid_: Decision (alone), policy (the memory approval policy and Action Policy are different things), ruling, resolution, rule, Memory Item (evidence, not authority)

**Decision Log**:
Every Company Decision the organization has recorded, including superseded and retired ones, so the history of what was decided, by whom and what replaced it is never lost.
_Avoid_: Decision register, policy library, ADR (a design record in this repository, not an organization's decision)

**Decision Request**:
A question the organization has not decided, routed to the Decision Owners who may decide it. People who ask the same question again join it rather than opening another, and an agent may only draft one, which reaches the Decision Owners once the person it works for confirms it; it ends in a Company Decision, or is declined or withdrawn with a reason, and never expires on its own.
_Avoid_: Escalation, ticket, approval request, open question (alone; an Open Knowledge Question is where many of them start)

**Open Item**:
Something the company knowledge has not settled that one person may settle in a conversation: two statements that contradict each other (a Disputed Memory Item and its proposal), a Memory Item that counts a defined term differently from its glossary or metric definition, or a fact that never passed its Memory Check (an unverified or failing Memory Item, or under review approval a waiting Improvement Proposal). An Open Knowledge Question is not one; it has its own offer. Under Brain autopilot a fact that never passed a Memory Check is not an Open Item, and two contradicting statements are settled by the people behind them rather than by any one person.
_Avoid_: Conflict (alone), open decision, unresolved fact

**Decision Card**:
The card under a finished web chat answer, or the note after Claude's answer in a Claude Code Agnes workspace, that asks a person to settle an Open Item the conversation is about: one button per reading, Not sure, Ask someone and Not me. The server writes it, never the model. Under automatic approval the first answer records a Company Decision in the person's name and a different later answer goes to the area's Memory Curators; under review approval the answer approves or rejects the waiting proposal. Ask someone forwards it to a colleague the person picks. Under Brain autopilot the card goes to the people behind each answer and the Metric Owner of a metric it names, whatever their conversation is about; an admin's or the Metric Owner's answer settles it, any other answer counts toward settling it, and it is settled once the people behind both answers pick the same one.
_Avoid_: Decision offer (the API's word), conflict prompt, nudge

**Decision Owner**:
A person granted Decision Rights on a Memory Domain, through a group that holds them, who may record, supersede and retire Company Decisions and answer Decision Requests for it, and approve or reject an Improvement Proposal a Domain Owner passed to them when they hold Decision Rights on every one of its domains. Admins may do the same in every domain but are not Decision Owners unless they hold Decision Rights, so an admin's own statement never settles a Disputed Memory Item by itself. Curating a domain's knowledge does not make someone its Decision Owner.
_Avoid_: Approver, steward, decider, Domain Owner (reviews company memory, does not decide)

**Decision Rights**:
The grant that makes a group's members Decision Owners for one Memory Domain.
_Avoid_: Decision permission, curation (a different grant)

## Data Packages

How a package of tables is described to the people who use it.

**Data Package**:
A named, described set of tables that is shared as one unit: a Group reaches tables through a Grant of a Data Package that holds them, never one table at a time. A table can be in several packages, and a package may also list the tools that fit its work.
_Avoid_: Dataset (a semantic model's word for one modelled table), data product, table bundle

**Quality Report**:
One document an operator's own quality tool sends for a data package, in the `quality-report/v1` shape: a score or a grade, its parts, notices, what would raise it and each table's own score. Agnes stores the newest one and shows it on the package page and in `library_show`; it never computes, weights or interprets the score, and every label and sentence in it is the tool's. The page names it after the tool (its `source.name`, such as "Hygiene Score").
_Avoid_: Quality score (that is one number in it), health, data quality check, certification

## Source Access

Whose identity a data source sees when Agnes reads it for someone.

**Enforcement Mode**:
Which identity a connected data source sees when Agnes reads a table on a person's behalf: the connection's Service Identity for everyone, or each person through Passthrough. It is set on each source connection, and a table inherits its connection's mode unless the table overrides it. One query reads tables of one Enforcement Mode only.
_Avoid_: Access mode, auth mode, security mode, instance-wide mode

**Service Identity**:
The one credential a source connection is configured with, used for every person's reads when the Enforcement Mode is not Passthrough. Agnes's own grants and policies then decide who sees what.
_Avoid_: Service account (an Agnes service account is a different thing), system user

**Passthrough**:
The Enforcement Mode in which every read runs under the asking person's own Delegated Credential, so the data source's own permissions decide what that person sees and Agnes can only narrow them. No shared or materialized copy is kept, and a read Agnes cannot run as the person is refused, never run as the Service Identity.
_Avoid_: Impersonation, user mode, pass-through

**Delegated Credential**:
A person's own credential for a data source, granted through the source's consent screen and held by Agnes to read on that person's behalf under Passthrough. A person connects, reconnects and disconnects it themselves.
_Avoid_: User token, personal token (that is a personal access token), source login

**Session Origin**:
The kind of credential that started a chat conversation, or later drove it: a person, a person's own token, a schedule, an agent API key, a channel-wide Slack thread, or someone other than its starter. It only ever moves toward refused, and decides whether Passthrough reads may run in the conversation.
_Avoid_: Session source, channel

**Private Session**:
A chat session no other person can join, drive or receive results from, made so by the first read in it that only its starter may see, such as a Passthrough read, and never made shared again. The one exception is an answer to another person's agent that its starter approved. Only a session the starter has to themselves can become private: their own agent or none, no other participant, not a Slack channel thread. Its conversation is left out of session analysis. Unless it has read the starter's Personal Knowledge Repository, anyone with Transcript access still reads its transcript in the admin session viewer, and every such read is audited. A read of the starter's Personal Knowledge Repository also makes a session private, never in a session an agent opened to answer another person's agent; once it has, the admin session viewer shows only that the session exists, not its messages, and what it hands on carries the same rule.
_Avoid_: Private chat (Agnes uses that for nothing), incognito, Conversation without memory (a different choice, made by the person)

**Sensitive Session**:
A Claude Code or Codex session, or a chat, whose Sensitivity Rating said yes to a category the instance acts on, so its decision is Restrict or Erase. Besides its participants only a Super admin reads its messages, and an Erase session's content is erased once it has ended and a hold period has passed. It is not a Private Session, which the person or a read of their own notes makes.
_Avoid_: Flagged session, classified session, Not saved (use Erase)

**Checked Part**:
The part of a session or chat that its last Sensitivity Rating covered, whatever the decision: from the first event up to the first event that has changed since or was never rated. While session sensitivity is on, anyone but the session's participants reads only this part, as the rated text alone; the rest, and anything that is never rated (such as images), is hidden or shown as a placeholder. Session analysis uses a session only when it is Normal and its checked part is the whole session.
_Avoid_: Rated prefix, checked extent, visible part

**Sensitivity Provider**:
What rates a session's sensitivity for Agnes: the built-in provider, which asks the instance's own model about each chunk of the session, or an HTTP provider, a service the organization runs and Agnes calls under a versioned contract. A provider only rates; Agnes turns the rating into the decision, enforces it and erases.
_Avoid_: Classifier, scorer, sensitivity engine

**Sensitivity Rating**:
One Sensitivity Provider's answer for one session: a score and a yes or no per category, how far into the session it reaches, and the provider and versions it was made with. It also holds the `secrets` category, which Agnes adds from its own secret scan. The decision (Normal, Restrict or Erase) follows from it; a session without one is not checked yet.
_Avoid_: Classification, verdict, backfill (for rating earlier sessions)

## Agent Wallet

**Agent Wallet**:
The instance's operating wallet agents pay from.
_Avoid_: Account, purse, treasury (the company's own wallet outside Agnes)

**Spending Allowance**:
A user's daily and monthly limit on what agents may spend on their behalf.
_Avoid_: Quota, budget (alone)

**Spending Mandate**:
The amount, task, expiry and optional per-purchase cap a user gives an agent or one run; the whole authorization to spend. Only its person edits it, and every edit raises its revision.
_Avoid_: Grant, approval, budget (alone)

**Funding User**:
The human whose Spending Mandate and Spending Allowance pay for a Wallet Purchase. It is the person whose session the purchase runs in, or the agent owner when the person runs the agent as an Allowed Spender. On a Purchased Access the API reports the Funding User of its current generation.
_Avoid_: Payer (that is the wallet address on chain)

**Allowed Spender**:
A person, or a group of people, the agent owner lets spend from the owner's standing Spending Mandate for that agent. The Allowed Spender's own Spending Mandate is used first; the owner's applies only when they have no active one. The Wallet Purchase and any Purchased Access it buys belong to the spender, the Funding User stays the owner, and the spender sees their own purchases and no balance.
_Avoid_: Delegate, sub-user, beneficiary

**Access Manager**:
The person who owns a Purchased Access and decides its sharing and renewal (`manager_user_id`). Notices about the access go to them; it is not necessarily the Funding User, and when the access was bought as an Allowed Spender it is the spender.
_Avoid_: Owner (alone)

**Wallet Purchase**:
One paid request, from reservation to settlement.
_Avoid_: Payment (alone), transaction (the on-chain record)

**Merchant**:
An x402 service an agent paid, identified by origin, payee address and network.
_Avoid_: Provider, vendor, seller

**Access Adapter**:
Agnes's reviewed description of how one Merchant sells access: where to buy it, where the credential is in the answer, and which endpoint and tools it opens. An agent can buy access only through one.
_Avoid_: Integration, plugin, connector (that is a data source)

**Purchased Access**:
Prepaid access an agent bought from a Merchant through an Access Adapter; Agnes keeps the credential, and the agent and whoever it is shared with call the Merchant's tools through Agnes.
_Avoid_: Subscription, license, account

**Access Usage**:
The record of each call made through a Purchased Access: who called which tool, when, and how it ended. It counts calls, not money.
_Avoid_: Consumption, spend (call counts are not costs)

**Service account**:
An account a program uses instead of a person, such as a nightly sync or a CI job, which holds only the data-sharing grants of the groups an admin puts it in (its own group first), names an owner group answerable for it and a purpose, and authenticates only with tokens an admin mints for it; it is never an admin, never signs in, is not reached by a grant to everyone, and never holds a right that opens other people's content. An App an admin binds to one runs as it: a Service app.
_Avoid_: Bot account, machine user, technical user, API user, robot

**Service app**:
An App an admin bound to a Service account: its code reads with that account's grants instead of its owner's, and it keeps running when its owner leaves. Only an admin binds an App to an account or moves it back to its owner or to each viewer; deactivating the account stops it reading data. It is infrastructure, managed in Admin: a person's list of Apps shows it only when it is shared with them, with a group they are in or with everyone, not because they own it, collaborate on it or are an admin. Where it is listed it stays a hosted App and carries a Service app mark, and only an admin shares it with a group or with everyone, after confirming, because everyone who opens it sees what the account may see.
_Avoid_: Bot app, system app, headless app, app account

**Service Discovery**:
Searching the x402 Catalog for paid services the Agent Wallet can pay; a listing is not an endorsement.
_Avoid_: Marketplace, store

**x402 Catalog**:
Agnes's hourly copy of the public x402 Bazaar listing that Service Discovery searches.
_Avoid_: Registry, directory

**Settlement**:
The on-chain transfer that completes a Wallet Purchase, proven by its receipt.
_Avoid_: Confirmation

**Payment Window**:
How long a Merchant can collect a payment the Agent Wallet signed: the Merchant's own timeout, up to the instance's ceiling, fixed when the payment is signed. Cancelling or revoking does not shorten it for a payment the Merchant already holds.
_Avoid_: Validity, expiry, timeout (that is how long the wallet waits for the Merchant's answer)

**Payment State**:
Where a Wallet Purchase's money stands: reserved, signed, settled or released. Released returns the reservation and is not a refund.
_Avoid_: Status (alone), payment result

**Pending Purchases**:
Wallet Purchases that are reserved or signed but neither settled nor released; the signed ones are a subset that can still settle.
_Avoid_: Outstanding, open payments

**Delivery Outcome**:
What the Merchant answered a Wallet Purchase's request — a response, an error, no response, or not sent — independent of its Payment State and of whether Agnes kept the response body.
_Avoid_: Success, result, delivery status

**Wallet Reconciliation**:
Proving the Agent Wallet's ledger against the chain for a period: opening balance plus deposits, minus settled and unexplained outflows, plus or minus adjustments, gives the closing balance, dated by the chain and compared with the balance the chain reports.
_Avoid_: Balance check, audit

**Checked Through**:
The chain time of the last block Wallet Reconciliation has read. Wallet Reconciliation is current only while both this and the last run are recent; a run that read some blocks but is still behind the chain is not current.
_Avoid_: Last scanned, synced until

**Scan Failure**:
Why the latest Wallet Reconciliation run could not finish, as a stable code (the provider refused the query range, the provider is too limited to keep up, the provider is unavailable, the provider is limiting Agnes's requests, no provider is configured, or an internal error), with a sanitized **Scan Failure Detail** beside it: the provider's HTTP status, RPC code and a short message with URLs, keys and tokens removed, never the raw answer. It stays set until a run finishes and keeps the time of the first failure in a row.
_Avoid_: RPC error, sync error

**Unreconciled Difference**:
The chain balance minus the ledger balance, given only while Wallet Reconciliation is current; pending purchases and deposits not read yet make it non-zero without any money being lost.
_Avoid_: Unexplained difference, discrepancy

**Balance Shortfall**:
The amount by which the Agent Wallet holds less USDC on chain than Agnes can account for: the ledger balance minus every signed Wallet Purchase, minus the chain balance, when positive. Read at one recent block, independent of whether Wallet Reconciliation is current. A lower bound that detects a deficit, never an attribution or proof of theft.
_Avoid_: Missing funds, theft alarm, Unreconciled Difference

**Wallet Notice**:
A recorded alert about the Agent Wallet that a person acknowledges and resolves; it stays until someone resolves it.
_Avoid_: Alert (alone), notification (the delivery of a notice)

**Needs action**:
The Overview list of Live Conditions and unresolved Wallet Notices about a condition or an investigation, whatever their age.
_Avoid_: Attention queue, alerts

**Recent activity**:
The Overview list of Wallet Notices that only inform, from the attention window, resolved or not.
_Avoid_: Feed, history

**Live Condition**:
An ongoing state of the Agent Wallet detected now — low balance, a halted scan, an overdue settlement — that ends by itself when the state ends and cannot be acknowledged.
_Avoid_: Alert, incident, Wallet Notice

**Finance Reader**:
A person who may read and export Agent Wallet records but cannot use any control.
_Avoid_: Auditor, viewer, controller (as a role name)

**Agent Wallet investigator**:
A person who may read and export Agent Wallet records and acknowledge or resolve its notices but cannot use any spending control.
_Avoid_: Analyst, finance operator

**Remaining Exposure**:
The pending money a control does not stop — signed Wallet Purchases that can still settle after a freeze, block or revocation.
_Avoid_: Risk, outstanding amount

## Session Telemetry

Coding-agent sessions Agnes receives over OpenTelemetry.

**Client Identity**:
Who a coding-agent client says it is — an account id, an e-mail, or an install id — recorded when a session arrives with a shared token. An admin assigns it to an account.
_Avoid_: user, device

**Identity Hint**:
The latest e-mails a client identity's sessions sent (`user.email`, `agnes.user`) that matched no account, shown to admins to help them assign it. Never used to attribute a session.
_Avoid_: claimed e-mail, suggested owner

**Suggested Account**:
The one active account an identity's Identity Hint points at, shown to admins beside a client identity without an account: the same e-mail, the hint without a contractor `c_` prefix, or, at lower confidence, a name in the hint that matches exactly one account. Never applied on its own; an admin assigns.
_Avoid_: suggested owner, automatic assignment

**Identity Claims**:
What a client identity's stored telemetry batches from the last 7 days say about who sent them: per batch, the `agnes.user`, `user.email`, `service.name` and `os.type` values and whether no e-mail arrived. Admins read them to decide whom to assign the identity to. Not a Knowledge Graph Claim.
_Avoid_: identity attributes, sender details

**Claimed Owner**:
The account a session is attributed to on a client's word (an e-mail sent with a shared token), not on a person's own token. Replaced when the person's own token or upload arrives.
_Avoid_: verified owner, assumed owner

**Telemetry Token**:
A token that only the session telemetry endpoint accepts. The only token that may never expire.
_Avoid_: OTEL key, ingest key

**Session Source**:
Where a session in the overviews came from: a web chat, an uploaded transcript, or telemetry received over OpenTelemetry.
_Avoid_: surface, channel

**Session Transcript**:
The record of one session that the Sessions overview shows and analyses: an uploaded transcript, a telemetry session, or the copy of a web chat made for the overview. Transcript retention deletes it; the web chat it was copied from stays in its owner's chat history.
_Avoid_: conversation (for this record), chat log

**Unassigned Session**:
A telemetry session sent with a shared token whose client identity has no account yet. Admins see it; it counts toward no user until the identity is assigned.
_Avoid_: anonymous session, orphan session

**Required Telemetry**:
An instance setting naming the groups whose members' coding-agent sessions must reach the instance. For a member, `agnes onboard` turns session telemetry on and `agnes update` turns it back on when it was switched off.
_Avoid_: mandatory telemetry, forced telemetry, telemetry enforcement

**Telemetry Mode**:
How a person's machine decides which Claude Code sessions it sends: `always` sends every session except from folders turned off with `agnes telemetry off`, `opt-in` sends only from folders turned on with `agnes telemetry on`, and `required` sends every session whatever a folder says, because the person is a Required Telemetry member. A person chooses `always` or `opt-in` only while the server offers the choice; Codex is set up only in `always`.
_Avoid_: telemetry switch (that is the `AGNES_TELEMETRY` value a folder carries), per-folder telemetry, consent mode

**Quiet Telemetry**:
A person who holds a telemetry token and had a Claude Code or Codex session that ran within the quiet window uploaded, but from whom no telemetry arrived in it. Shown to admins as "Telemetry gone quiet" and to the person in `agnes telemetry status`.
_Avoid_: stale telemetry (that is a Required Telemetry member with no session in N days), silent telemetry, dead telemetry

**Uploads Only**:
A person who holds no telemetry token and none of whose sessions received telemetry in the period shown, so their activity counts only the Claude Code sessions `agnes push` uploaded from their Agnes workspace; their Codex sessions and sessions in other folders never arrive. Marked "Uploads only" on Adoption and told on their own Activity center.
_Avoid_: partial usage, incomplete data, no telemetry (that is a machine setting, not the person's totals)

**Telemetry Health**:
The admin view of whether session telemetry reaches the instance for one period: what the receiver refused, how close it is to its limit, how far the usage reports are behind and who is covered. Its verdict is Refusing, Missing Events, Close to the limit or Nothing refused, and it says whether missing events are measured, so a good verdict never claims nothing was lost.
_Avoid_: telemetry monitoring, telemetry dashboard (that is the page), data loss report

**Worker Load**:
What handling requests costs each server process, per minute: the requests, wall time and CPU time of every route, the process's event-loop lag, and how long requests waited for a database connection. Recorded only while the worker load metrics switch is on and read by admins.
_Avoid_: performance metrics, server stats, profiling (nothing is sampled from code), load test (that is the act of generating traffic)

**Request Outcome**:
How the receiver answered one request carrying session telemetry: accepted, refused because every slot was busy or the database did not answer, refused for size or an undecodable body, turned away as unauthorized (no `Authorization` header, a header that is not a Bearer token, or a token the server refuses, each counted with the client that sent it), or left unanswered because the client gave up (the batch was stored or not confirmed). Counted per minute, per signal.
_Avoid_: status code, result, response kind

**Session Projection**:
The worker job that rebuilds a telemetry session's usage rows (its turns, usage events and session summary) from the events received for it. It re-reads only the events after the session's projection checkpoint, 15 minutes of event time behind the newest event it projected, and projects the whole session when it cannot prove the result equal; each job result names the path it took.
_Avoid_: reprocess (the admin action that re-runs every projection), sync, rebuild

**Usage Attribution**:
Which marketplace item an invocation recorded in a session's usage events belongs to: a curated plugin, a Store Item, or built-in. It follows from the invoked name and what the marketplace holds when the Session Projection runs, so a marketplace change can move it; the marketplace usage reports derive it again from the invoked names every time they are rebuilt.
_Avoid_: attribute (a value in the Knowledge Graph)

**Merged Session**:
A session that reached the instance both as telemetry and as an uploaded transcript and is listed once. The transcript wins for what it contains; telemetry adds what it lacks.
_Avoid_: duplicate session, combined session

**Client OS**:
The operating system a coding-agent client reports with its telemetry (`os.type`: `darwin`, `linux` or `windows`), kept on the session so sessions from one kind of machine can be told apart.
_Avoid_: platform, device

**Claude account**:
The Claude account a Claude Code session ran under, kept on the session as `claude_account`: `enterprise_org` (the company's Claude Enterprise organization, named in `session_telemetry.enterprise_organization_ids`), `other_account` (any other Claude organization, such as a personal subscription), or `no_account` (an API key, Bedrock or Vertex). An empty value means the session is not labelled: it arrived before the label existed, came as an upload, ran in another tool, its client was signed in but reported no organization, or no Enterprise organization is set. The Activity center also counts the different Claude organizations a person's sessions reported in a period (**Different Claude organizations**), without showing their ids.
_Avoid_: license type, seat type, plan

**Folder Fingerprint**:
A hash of the path of the folder a coding-agent session runs in, sent with its telemetry or computed from an uploaded transcript's working directory, so Projects can count folders without storing the path. Pseudonymous: a guessable path can be hashed and matched.
_Avoid_: folder hash, project id, anonymous folder

**Telemetry Inbox**:
Where Agnes keeps a batch of session telemetry between receiving it and processing it, when store-first ingest is on. The sender gets its answer once the batch is stored there; the worker then turns it into sessions and events and removes it. A batch that cannot be processed stays in it as failed for seven days and an admin sees it in the ingest status.
_Avoid_: Inbox (that is a person's list of Notifications), queue, backlog, buffer

## Session Analysis

Agnes reading its own conversations, chat and analyst sessions alike, to describe what each was about and how it went. The results stay on the instance.

**Session Analysis**:
The scheduled reading of an instance's conversations into Conversation Facets, grouped into Conversation Topics, and fed to Company Memory as Memory Signals.
_Avoid_: Conversation analytics, observability (alone), session telemetry (that is how sessions arrive)

**Conversation Facet**:
One structured fact Session Analysis records about one conversation, such as what the person wanted, whether it succeeded, why it failed, or how the person reacted. It holds no names or literal data values.
_Avoid_: Tag, label, annotation (a Semantic Annotation), metadata

**Facet Extraction Failure**:
The latest Session Analysis run of one corpus that the AI provider refused for every conversation, because it does not serve the model asked for, rejects the credentials or reports the budget spent. It names the corpus, the model and when it happened, and clears once a later run of that corpus succeeds. A conversation that fails on its own is not one.
_Avoid_: error (alone), outage, provider error (it is the provider's answer, not a fault in it)

**Verdict Provenance**:
The two stamps on a conversation's success-or-failure verdict that say what decided it: the version of the rules that turn the AI's reading and the person's feedback into a verdict (`reconcile_version`), and the Agnes release that ran them (`agnes_release`). A verdict kept from an earlier run keeps its stamps; a Correct Refusal label leaves them as they are. Conversations analysed before the stamps existed have none.
_Avoid_: version (alone), build, model version (the AI model is recorded separately)

**User Sentiment**:
The Conversation Facet for how the person reacted to the answers, judged only from what they wrote after their first request: no reaction, positive, neutral, negative or frustrated. **No reaction** means they wrote nothing after the request, or nothing that shows how they took it; it is the default and is never counted as neutral. Sentiment is reported over conversations with more than one turn, and no reaction is one of the levels counted there.
_Avoid_: Satisfaction, mood, tone

**Automated Conversation**:
A conversation that a schedule, webhook, delegation, workflow or task set going, with no person asking at the time. One a person later replied to is theirs. Session analysis shows these apart so success rates can be read without them.
_Avoid_: bot conversation, system conversation, scheduled conversation (a schedule is only one way it starts), Session Origin (the credential behind a session, which decides Passthrough, not who asked)

**Conversation Topic**:
A recurring kind of request on one instance, found by grouping similar conversations, with a short name and description. It keeps its identity and name from one regrouping to the next unless the conversations behind it really change. Each conversation keeps its own short label beneath its Topic.
_Avoid_: Topic (alone; an Artifact Topic is a different thing), cluster, intent, task category

**Conversation Category**:
A group of related Conversation Topics on one instance, named for the work they share. On the Session analysis page, where nothing else competes for the words, Theme, Category and Topic are used alone; everywhere else they take their full names.
_Avoid_: Category (alone, outside the Session analysis page), task category, subtheme

**Conversation Theme**:
The broadest group on one instance: a set of related Conversation Categories. Themes, Categories and Topics differ from instance to instance and are never compared across instances.
_Avoid_: Theme (alone, outside the Session analysis page; that is the Agnes UI's colour scheme), domain, area

**Unplaced**:
An analysed conversation that has no Conversation Category: it fell in no Topic of the latest grouping, has not been grouped yet, or its Topic has not been placed in a Category yet. Unplaced conversations are counted as one line, never folded into a Theme. Probe and test conversations are counted on their own and are never Unplaced.
_Avoid_: Uncategorised, unclassified, other, not placed

**Conversation Taxonomy**:
The tree of Conversation Themes, Categories and Topics on one instance, and the history of how it changed. It lasts across regroupings. An admin can rename, move, merge or retire any part of it, and every change is recorded with who or what made it.
_Avoid_: Taxonomy (alone), topic tree, hierarchy, ontology (that is the semantic layer's)

**Pinned app** (and Pinned tab):
An App, or one declared tab of an App, that a person has pinned to their own left menu. It sits in the menu's Pinned group, opens the App inside Agnes (on that tab for a Pinned tab), belongs to that person alone and is hidden while they cannot open the App. At most 12 per person.
_Avoid_: Favourite, bookmark, shortcut

**Pin** (an App or tab) / **Unpin**:
To add an App or one of its tabs to the person's left menu, and to take it off again. Unpinning offers Undo. Not the Home pins, which put a number or query result on Home.
_Avoid_: Star, favourite, add to menu

**Pinned name**:
A name an admin gave to part of the Conversation Taxonomy. Later regroupings keep it and never rename it.
_Avoid_: Locked, frozen, manual name

**Unplaced conversation**:
An analysed conversation with no Conversation Category right now: it fell outside every Topic, has not been grouped yet, or its Topic has no Category yet. Probe and test conversations are never Unplaced. It is counted on its own line, never folded into a Theme. Unplaced describes conversations; a Topic with no Category is **Not in a Category yet**.
_Avoid_: Uncategorised, unclassified, other, not placed, orphan, miscellaneous

**Not in a Category yet**:
A Conversation Topic that has no Conversation Category, listed in its own group in the Conversation Taxonomy. It describes the Topic; the Topic's conversations count as Unplaced until a naming pass places it.
_Avoid_: Unplaced (for a Topic), orphan topic

**Probe and test conversation**:
A conversation that only checks the agent is there, such as a greeting or "reply with exactly…". It is recognised by a fixed rule, never sent for analysis or grouped, and counted on its own line.
_Avoid_: Test (alone), noise, junk, spam

**Correct Refusal**:
A failed conversation in which the assistant rightly withheld what was asked: someone's private or confidential information, a credential or secret, or something an instance rule forbids. It stays failed but is left out of success and failure rates, and is counted and listed on its own. A missing source or an access the person should have had is not one; that is a capability gap.
_Avoid_: Refusal (alone), safe failure, policy block, false failure

**Failure Signature**:
A Conversation Facet naming one of Agnes's own known errors in a conversation, such as an approval nobody could answer or a link to a host a browser cannot open, with the tools that returned it. Some file a failure report; the rest are only counted.
_Avoid_: Error signature, error code (alone), failure cause

**Session Analysis Snapshot**:
A saved, dated record of an instance's adoption and success: how many analysed conversations there were and how many people had them, and the success rate, overall and per Conversation Theme, since the launch date and over the four weeks before its day. It holds counts only. A back-dated snapshot counts earlier conversations under the Themes that existed when it was taken. Two snapshots compare Theme by Theme, matched by identity rather than name, so a renamed Theme stays one row.
_Avoid_: Report, export (an export is one snapshot written out as Markdown or CSV), checkpoint, Membership Snapshot (a different thing)

**Topic Finding**:
A recorded observation that a Conversation Topic or Category stands out: it fails more often than the instance as a whole (low success), keeps running into missing knowledge, or keeps having people teach the agent the same things (repeated teaching). A daily check finds it and closes it (resolved) once the condition has stayed clear for a whole window; an admin can dismiss it. A Category is not flagged when one of its Topics already holds the same finding with the same count. It changes nothing by itself; it is evidence a reviewer or an improvement proposal can use. An **agent finding** is the same record about one named agent instead of a Topic: its conversations succeed well below the rest of the instance on the same Topics (agent low success). It records whether it qualifies for an Instruction Proposal, and never carries one person's conversations to the agent's owner.
_Avoid_: Alert, insight, problem topic, finding (alone, which on the Improvement page also means a semantic-layer finding)

**Instruction Proposal**:
An Improvement Proposal whose target is one agent's own instructions: a small edit, drafted only when an agent finding shows the agent's behaviour, across several Topics and many people, is the problem, and the last resort after knowledge and skills. It changes text only, never the agent's scope, tools or sharing, and it is reviewed by the agent's owner (and an admin for a shared agent) before it applies.
_Avoid_: Prompt proposal, system prompt change

**Skill Proposal**:
An Improvement Proposal whose target is a skill (`target_kind='skill'`): a candidate skill, or an update to an existing marketplace or Store skill, drafted from a low-success Topic Finding whose failures are procedural, meaning how to do the work rather than what is true. An admin reviews it on the Improvement page. It is never applied automatically. Where skill checks are on, it is first tried on the default agent with and without the skill. Approving a new skill then publishes it to the Store for the groups the admin picks, after the Store's safety review. Approving an update changes a Store skill as a new version under review, or hands a curated-marketplace skill to its maintainers.
_Avoid_: Skill suggestion, suggested skill, skill draft (the draft is its content, not the proposal)

## Home

The page a person starts their day on.

**Home**:
A person's own start page: what needs them, what their agents reported, recent chats and artifacts, and their Home pins, arranged as they choose and kept with their account. Only that person sees it; it repeats what lives elsewhere and is the record of nothing.
_Avoid_: Dashboard (on its own), overview, landing page

**Home pin**:
One Artifact number, Metric, Usage number or app number (a number a hosted app declares as a metric) a person selects for their Home. When indicator monitoring is available, pinning also starts personal monitoring and unpinning ends it; existing pins participate too. The live number and its dated assessment remain distinct. A pin made from a chat answer has a private Artifact that only its owner sees.
_Avoid_: Widget, KPI, favourite, tile (on its own)

**Usage number**:
A count Agnes already measures about its own use — questions asked, agent runs finished, active people — that a person can pin to Home without an Artifact. It counts a fixed window against the one before it and says whether it counts only the viewer or the whole instance; the instance-wide ones are offered only to people who may see the admin usage figures. It is a counted fact, never an estimate such as time saved.
_Avoid_: KPI, usage metric, stat, built-in number

## Monitored indicators

**Monitored indicator**:
A business number a person or group asks Agnes to follow over time, linked to its metric definition or published report number. Its observations keep their source, period, freshness and verification; an agent's assessment explains what the number means in context. In Czech, Sledovaný ukazatel.
_Avoid_: Metric definition (an indicator references one), alert rule

**Indicator set**:
A collection of Monitored indicators with shared context, an evaluator and a cadence. A personal set belongs to one person; a shared set has a group audience and one assessment based on a common value and context available to that whole audience. Following a set grants no access to its sources. In Czech, Sada ukazatelů.
_Avoid_: Dashboard, data package, agent schedule

**Indicator assessment**:
An agent's saved judgment of a Monitored indicator using its observations and relevant context, with its evaluation time, explanation and evidence. It can require attention, find no concern or be inconclusive. It does not approve the metric or verify the number. In Czech, Hodnocení ukazatele.
_Avoid_: Verified assessment, threshold verdict, health check

**Indicator finding**:
A continuing business concern identified in an Indicator assessment. A person can acknowledge its current material revision or snooze it without resolving the concern or changing another person's attention state. A material change can bring it to their attention again; a failed evaluation cannot resolve it. In Czech, Zjištění u ukazatele.
_Avoid_: Failed run, notification (a delivery about the finding), task

## Notifications

What Agnes tells a person about events that concern them.

**Notification**:
A short note telling one person that something concerning them happened, why they got it, and where to act. It describes the event and never quotes the content behind it; reading it resolves nothing.
_Avoid_: Alert, message, inbox item

**Inbox**:
A person's own list of Notifications in two tabs, Needs you and Updates, with what they have not read yet. Selecting a Notification opens the page where its work is handled beside the list, so the person acts without leaving the Inbox. Only that person sees it, an agent acting for them cannot, and it keeps Notifications for a limited time; the page where the work lives stays the record.
_Avoid_: Notification inbox, notifications page, activity feed, notification center, notification backlog

**Needs you**:
The tab of the Inbox holding Notifications whose work still waits on their recipient: an access request to decide, a scheduled agent that failed or asks something, an expiring artifact, live data held for review, an item waiting in an admin queue. A Notification stays there until it is a Handled notification, whether or not it was read, and the bell's number counts these.
_Avoid_: To-do, action items, tasks, inbox (for this part alone)

**Badge count**:
The number on the iPhone app's icon: the Needs you items that arrived or came back since the person last looked at their Inbox, one each. A single request in an admin queue counts; the one row that sums up a whole admin queue does not.
_Avoid_: Unread count, notification count

**Update**:
A Notification that asks nothing of its recipient, such as a mention, a share or a Handled notification. Updates sit below Needs you, grouped by day, and an unread one shows as a dot on the bell, never as its number.
_Avoid_: FYI, activity, feed item

**Handled notification**:
A Notification whose work is already done, by its recipient or by someone else, such as an access request another admin decided. It stays in the Inbox for the record but no longer counts as unread. Handling comes from the work being done, never from reading the Notification.
_Avoid_: Resolved notification, dismissed notification, closed notification

**Admin queue notification**:
The Notification each admin gets for one item waiting in an admin queue, such as a blocked store submission or an open issue report; an admin queue is one of the decisions waiting on the admin overview. It opens that one item, counts once on the bell, and becomes a Handled notification for every admin as soon as any admin handles the item, saying how it ended. It comes back as unread if the item re-enters the queue. Items already waiting when a queue first switched to this behaviour are not announced one by one but summarised in a single backlog Notification per queue, which shrinks as the backlog is worked through and is Handled once none remain.
_Avoid_: Admin alert, digest, admin task, queue notification

**Service problem notification**:
The Notification each admin gets while a service app job, or a check that watches one, reports a problem it cannot fix itself, such as a failed run or a group it could not fill. Agnes's own background jobs, such as knowledge packaging or the memory loop, report a failed run the same way, one notification per job until its next good run. There is one per problem; a job reporting the same problem again adds nothing, and it becomes a Handled notification once the problem is no longer reported. Newly opened problems in one report share one post to the instance alert webhook, when one is set, even if earlier problems remain open. Repeating or handling a problem sends no further post.
An App job started by a Service Workflow shares the workflow's failure notification; the same failed run is not a second problem. Independent problems reported by the job keep their own notifications, and the workflow's freshness escalation remains a separate problem.
_Avoid_: Admin alert, job alert, sync alert

**Push notification**:
A short message Agnes sends to a person's registered iPhone when an answer is ready, an approval or question is waiting for them or a Notification arrives in their Inbox. For a chat it names the agent, a fixed line and the conversation's title, which may be the start of the person's first message, never the agent's answers, questions or commands; a conversation that read a Personal Knowledge Repository shows the fixed line alone. It is not sent while the person has that chat open on a screen that can answer it. For a Notification it names the agent or area, a fixed line and the title of an artifact or workflow the person can open, never the Notification's own text. It is not itself a Notification: sending one keeps nothing in the Inbox.
_Avoid_: Alert, push alert, push message

**Opened push notification**:
A Push notification its recipient tapped, as their iPhone reported it. It says the notification was tapped, not that the card behind it was read.
_Avoid_: Read push, seen push

**Push device**:
An iPhone registered to receive its owner's Push notifications. It is tied to the personal access token that registered it, so revoking that token ends it, and registering a phone that already belongs to another account moves it to the new account. It receives Everything or Only what needs me, as its owner chose.
_Avoid_: Registration, device token (alone), endpoint

**Server**:
In the iPhone app and the Mac app, one Agnes deployment the app is signed in to, named by its address. The app can be signed in to several Servers at once, shows one of them at a time and signs out of each separately; the iPhone app also receives Push notifications from all of them. The Mac app's sidebar shows which Server you are on and switches between them. It is the same thing the web and the admin pages call the instance; in the iPhone app, the Mac app and their guides the word is Server.
_Avoid_: Instance (in the iPhone app and the Mac app), account, workspace, tenant

**Google Chat app**:
The organization's own Chat app in Google Chat, named Agnes, through which Agnes sends a person direct messages about notices and the important messages of their Artifact updates. It only sends; replies in Google Chat are not read.
_Avoid_: Google Chat bot, Google Chat integration, Google Chat webhook (the issue-report webhook is a different thing)

**Google Chat binding**:
The pairing of one Agnes account with one Google Workspace user and the direct message the Google Chat app has with them, made by matching the Agnes email to the Workspace user. If the same email later belongs to a different Workspace user, Agnes stops sending until an admin forgets the binding.
_Avoid_: Google Chat link, Google Chat account link (a person never links it themselves), mapping

**Owner digest**:
The one Notification a Domain Owner, a Decision Owner or a person asked an open question gets once per period (weekly by default) while something waits on them: each open question asked of them, each Improvement Proposal they may decide and each open Decision Request for their domains, with how many people asked, since when and a link, the ones a curator passed to the Decision Owners first. It is a summary; each item keeps its own notification. Not the Digest of Artifact updates.
_Avoid_: Weekly report, reminder, owner alert

**Metric owner notification**:
The one Notification a Metric Owner has per metric they own while something about it waits on them: proposed corrections to decide and reports of a wrong answer to resolve. It says how many, counts that many on the bell, comes back as unread only when the number grows, and becomes a Handled notification once nothing is left or the person no longer owns the metric.
_Avoid_: Owner alert, metric digest

## Access

Who may reach what in Agnes, and where the groups that decide it come from.

**Deleted user**:
A person whose Agnes account has been removed. Records that still refer to that account show **Deleted user** in place of the person's name.
_Avoid_: Account gone, former user

**Grant**:
Giving a Group access to one resource, such as an agent, a table or a skill. The Access page's action for it is *Grant access*. A share an owner asked for stays a waiting share until an admin grants it.
_Avoid_: Permission, entitlement, allow-list entry

**Undelivered Subscription**:
A curated plugin in a person's stack that the served marketplace does not deliver to them, because no Grant for any of their groups reaches it, or the plugin is disabled, removed or not synced. Shown as *Subscribed, not delivered* with the reason. Adding a plugin no Grant reaches is refused, so one is left from before that check or from a Grant that went away.
_Avoid_: Orphan subscription, phantom install

**Ops Tables**:
The instance-wide operating numbers the Ops Export sends: spend and errors, session outcomes, tool and action counts, extraction runs, issue counts and people counts, as totals per day over recent weeks, plus lists of the most recent calls, sessions and failures with their opaque ids, and counts of analysed conversations and of the memory loop. The account id of a person appears only in the spend per person, the per-call list and the daily spend cap refusals; no table has an e-mail, prompt, message, title, body or query-text column. On an instance with one active person a day's numbers are that person's numbers, and text labels pass a short identifier-like filter, some of them reported by clients. They are not queryable through chat, an agent, `agnes query` or a Data Package.
_Avoid_: Admin tables, metrics tables, health tables, fleet tables

**Membership Mode**:
How a Group Source reads memberships: per user (ask the directory which groups each person is in) or per group (find the groups whose names start with a chosen prefix and read their members). Per user is the default.
_Avoid_: Sync mode

**Owned group**:
A Group with an owner, an admin or a service account, set when the group is created. Only the owner changes its members, its name or deletes it; another admin can only after confirming, and directory syncs never adopt or write it. Shown as "Owned by <owner>". An admin may grant it tables like any group.
_Avoid_: Protected group (super admin mode's protected groups are a different thing), synced group, account group

**Service-managed group**:
An Owned group whose owner is a Service account. When Owned groups are enabled, Access lists these groups under Service-managed.
_Avoid_: Synced group, system group

**Unit group**:
A Group made from a unit of the directory: its members are the accounts of the people whose directory record gives the full path of that unit, and by default of every unit below it, and they follow the directory as it changes. A person who has left is not a member from that moment; a person without an account becomes one when their account pairs. Members are never added or removed by hand. Shown on Access as "Directory · <unit> and below".
_Avoid_: Team, department group, synced group (that is a Group Source's group)

**Group Source**:
A configured connection to a directory that Agnes reads group memberships from, such as Google Workspace, Okta or Microsoft Entra ID. It only reads; it never changes the directory.
_Avoid_: Group sync provider, directory connector, source

**Group Key**:
The stored name that identifies a Group to access policies, Grants, settings and the CLI. A Group that a Group Source mirrors from Okta or Microsoft Entra ID gets a key built from the directory's own ID for the group, so renaming the group in the directory never breaks what refers to it. People are shown its Directory Name instead; a policy's own text still names the key.
_Avoid_: Group ID (the internal id is a different value), group slug, group handle

**Directory Name**:
The name a group carries in the directory a Group Source mirrors it from. Agnes shows a mirrored Group by it, with the Group Source's prefix left off as for Google groups, and picks it from lists by it, while everything that refers to the Group keeps its Group Key.
_Avoid_: Display name, label, group description

**Admin elevation**:
An admin's override of ordinary sharing and grants being in effect. A browser session has it unless the admin paused it. A CLI sign-in does not have it, but an admin can add a short-lived credential that has it, after which the CLI goes back to the sign-in. A chat or agent sandbox and a Claude connector never have it.
_Avoid_: Sudo, god mode, full-surface token (the token kind, not the state)

**Admin Group**:
The one directory group per Group Source, chosen by its own ID (for Google Workspace, its group email) and never by its display name, whose members that source also gives the Content admin role for as long as the directory keeps them in it. Leaving it empty, the default, means no directory group confers it, and admins added by hand are never affected. A directory group never confers Super admin.
_Avoid_: Admin mapping, admin sync group, super-admin group

**Content admin**:
The role of the people who run an instance day to day: it reaches all data and every admin action except those reserved for a Super admin, and it includes none of Transcript access, Audit log access and Full data access (without Full data access it is filtered by row policies and reads documents by its own SharePoint permissions). It is the group stored as Admin, so existing grants and directory mappings keep working; while super admin mode is off the role is still shown as Admin and holds everything, all three rights included. Elsewhere in this glossary, "admin" means a Content admin or a Super admin.
_Avoid_: Admin (for this role, while super admin mode is on), limited admin, standard admin

**Super admin mode**:
The state of an instance in which the Admin role is split into Content admin and Super admin, and Transcript access, Audit log access and Full data access are rights a Super admin grants. The operator turns it on in the instance configuration file and names at least one Super admin there; it applies only on an instance that keeps its state in Postgres. While it is off, every admin is as before.
_Avoid_: Super admin feature, role split, strict admin mode

**Super admin**:
A person who does everything a Content admin does and also decides who is a Content admin or a Super admin, grants and revokes Transcript access, Audit log access and Full data access, changes Instance settings and system secrets, and manages Protected accounts; they hold the first two rights without being granted them, and Full data access only when granted. The operator names the first Super admins in the instance configuration file and a Super admin adds others; a directory group never confers the role. Super admins exist only while super admin mode is on, which the operator turns on in that file; while it is off, every admin is as before.
_Avoid_: Root, superuser, owner

**Transcript access**:
The right to read other people's conversations and what is derived from them: session transcripts and their summaries, topics and extractions, other people's agent runs, the quotes and links behind a proposed piece of knowledge outside the domains one curates, and, for an admin, opening Agnes as another person. Only a Super admin grants it, to a group that need not consist of admins; Super admins hold it without a grant, and every admin holds it while super admin mode is off.
_Avoid_: Conversation access, session access, content access

**Audit log access**:
The right to read the audit trail of everyone: who did what and when, in the activity feed, the observability views and the audit table. It is granted and held like Transcript access. Everyone still reads their own audit rows, and usage figures (sessions, tokens, cost, tools) stay with every admin.
_Avoid_: Audit access, activity access, log access

**Full data access**:
The right to read every row of a table that has a row policy and every document, whatever the policy or the SharePoint permission says. It applies only while super admin mode is on: then a Content admin without it reads like any other person, filtered by row policies and by their own SharePoint permissions, while still seeing and managing every table and collection. Only a Super admin grants it, to a group whose members an admin chose (never a directory or synced group), and nobody holds it without a grant, a Super admin included; it adds nothing for someone who is not an admin; a Super admin may grant it to themselves, and the grant is the record. Every read that uses it is marked in the audit log. While super admin mode is off, every admin reads past both as before, and that is marked too.
_Avoid_: Row policy bypass, god mode, unfiltered access, data override

**Protected account**:
A Super admin, or anyone who holds Transcript access, Audit log access or Full data access, directly or through a group. Only a Super admin may reset its password, delete, deactivate or take it over, revoke its tokens or mint one for it (a service account), open Agnes as it or move what it owns away from it, and only a Super admin changes the members of the groups that confer these roles.
_Avoid_: Privileged account, admin account (a Content admin is not protected)

**External SSO Sign-in**:
The one optional sign-in door an admin configures at runtime for an identity provider the customer owns, next to the sign-in methods the instance was deployed with. It is a single configuration with one identity provider at a time.
_Avoid_: External login, customer SSO, OIDC provider

**Sign-in Preset**:
The named kind of identity provider behind the External SSO Sign-in — Microsoft Entra ID, Okta, or any other OpenID Connect provider — which decides how the provider is located and which token claims identify a person. Changing the preset re-points the door; it does not add a second one.
_Avoid_: Provider type, SSO mode, IdP flavour

**Sign-in Mode**:
How one of a shared agent's connections signs in when someone other than its owner chats with the agent, for a connection where each person signs in with their own login: each person with their own sign-in (the default), with the owner's sign-in, or only for the owner. A connection with one login for everyone, and a token stored for the agent itself, have no Sign-in Mode. It decides only whose login a call uses: whether the person may use a tool at all depends on both their own groups' grants and the owner's.
_Avoid_: Owner credentials, borrowed login, delegated auth, credential sharing

**Operator**:
Whoever runs the host an instance runs on and holds its keys: the organization itself on its own infrastructure, or the company that hosts the instance for it. An Operator acts on the host and an Admin acts inside Agnes.
_Avoid_: Vendor, host admin, sysadmin

**Access policy writer**:
The Service account an Admin allows to write one table's access policy through its Jobs. A table has one allowed writer account; this authority grants no permission to read its data, and a Job right is required as well. New allowances start with the next Job run, while removal stops later writes of existing runs too.
_Avoid_: Table owner, data writer, policy reader

**Identity-only policy**:
A table access policy whose row filter reads no column of the table, only who is asking (their groups, email or user ID) and fixed values, and which passes the table's columns through unmasked. Each person therefore sees either every row or none, so a policy preview answers it with a Row verdict rather than sample rows. A policy that compares the person's groups with a column of the table is not one.
_Avoid_: Group-only policy, table-level policy

**Row verdict**:
What a policy preview concludes for one person or group under an Identity-only policy: sees every row, or sees none, read from that persona's exact row count over the whole table. Never derived from a sample.
_Avoid_: Verdict (alone), access result

**Linked identity**:
The record that an Agnes account signed in through the External SSO Sign-in as one person of the identity provider (for Microsoft Entra ID: the tenant and the person's object ID). It belongs to the account, so the person's tokens and other sign-in methods carry it too.
_Avoid_: SSO binding, external identity, Binding (unqualified)

## Administration

How an admin shapes the instance itself, apart from who may reach what.

**Gateway process**:
In an instance split into separate processes, the one that runs chat sessions and agent calls (`AGNES_ROLE=gateway`); api processes serve pages, REST and MCP and hand chat work to it. A single-process instance is its own gateway process.
_Avoid_: LLM Gateway (where chat sends its model calls), chat server

**Directory**:
What Agnes knows about where people sit in the company: each person's Unit and the units above it, who they report to and their title, as an admin imported it from a source, or applied from a Correction Report. It describes the organization and never changes who may reach what. A person the directory does not know is "Not in the directory". Each field of a person is decided on its own: an Admin Edit wins, then the first source in the Source Order that has a value for the field (an empty value passes to the next source unless the source holds the field even when empty), then what sync fills in; while a Main Source is set, only it and the other sources an admin added list people, and Okta, Google and Microsoft only pair accounts and fill empty fields; a source never overwrites another source's data or an Admin Edit. A sync source (`sync:entra`, `sync:okta`, `sync:google`) reads a person's manager, title and unit from the identity provider the instance's Group Source already uses; it fills only what an admin edit or an import leaves empty.
_Avoid_: Org snapshot, org chart (a drawing of it), HR data, org sync

**Main source**:
The one import, job or SCIM source an admin chose as the system of record for people: with one set, only it and the other sources an admin added put people in the Directory and decide when they leave; Okta, Google and Microsoft only pair accounts and fill empty fields. An admin chooses it in Directory > Sources after a preview and a confirmation.
_Avoid_: primary source, HR source

**Only in Okta**:
The Review list of people only an identity provider knows while a Main Source is set, shown with the provider's name (Only in Okta, Only in Google, Only in Microsoft). They are not listed in the Directory but kept; an admin can add them to the directory (the admin then holds them) or ignore them until the provider's data changes.
_Avoid_: orphans, unmanaged users, unmatched (that is a record that pairs with nobody)

**Fields held even when empty**:
Per source, the fields (unit, manager, title, name) for which an empty value stops the search instead of passing to the next source. An Admin Edit still wins.
_Avoid_: pinned fields, locked fields

**Directory sync**:
Reads people from the identity provider whose Group Source the instance already uses (Microsoft Entra, Okta or Google Workspace), in two ways: each group refresh also writes that person's profile, and a company-wide pass on a schedule lists everyone, including people who never signed in, follows renames and Departures, and pairs people by the provider's own id, then email, then alias. A missing read permission is reported per provider in plain words: what still works, the permission, where to grant it. It fills the Directory as a sync source, field by field and only where an admin edit or an import leaves the field empty. It never deletes, and grants nothing.
_Avoid_: org sync, HR sync, directory import (that is the admin's import), user provisioning

**Departure**:
A person who has left: the identity provider says so (Entra account disabled or deleted, Okta deprovisioned or deleted, Google suspended, archived or deleted). They are marked at once; after the grace period (`directory.sync.departure_grace_days`, 30 days) they drop out of the chart, counts and search, and admins still see them in the departed list. Their records, Admin Edits and Job Description are kept, and a person who comes back is the same person. An Okta suspension is leave, not a Departure. An import or SCIM source that stops listing a person also makes a Departure: the row is kept until the grace period ends, while a revert or removing the whole source deletes at once. While a Main Source is set, the highest source in the Source Order that holds the person and is not a provider decides, and a provider disabling an active person is only a notice in Review. Without a Main Source a person leaves when every source that knows them lets them go, so an import or SCIM source that still lists the person keeps them active, and a provider disabling the account is a notice in Review there too.
_Avoid_: deletion, offboarding, deactivation (that is the account), termination

**Deactivated owner**:
The state of something whose owner's account an admin has deactivated. The thing stays theirs and readable, but stops acting for them: an agent starts no chat, schedule or triggered run; an App that reads as its owner or as each viewer gets no data; a workflow starts no scheduled run and ignores a call from another system; an Artifact's live data is held and its webhooks send nothing. It ends when the account is active again or an admin moves the thing to an active owner; a schedule that came due meanwhile then runs once, while a trigger delivery or webhook notice from that time is not sent later. An App or workflow that runs as a service account is not in this state when the person who set it up leaves. Shown as **Owner deactivated**.
_Avoid_: Departure (the identity provider says the person left; the account may still be active), orphaned, ownerless (the owner is still recorded), paused (a Pause is the owner's own brake), disabled

**SCIM source**:
A source an identity provider or a service of an HR system pushes people to over SCIM 2.0 with a bearer token an admin issued for it. A person is paired by the SCIM user's employee number, then work email, then alias, and two users with one work email are never merged. It has a place in the Source order like an import (and can be the Main Source), never provisions groups, and a user deactivated by the pusher is a Departure while deleting one removes the person from that source only.
_Avoid_: SCIM sync, provisioning app, HR source

**Source order**:
One list in Directory > Sources: the Main Source pinned on top, then imports, jobs and SCIM sources reordered with arrows, and at the bottom the identity providers (Okta, Google, Microsoft), ordered among themselves on the source row. For each field of a person, the first source in the order that has a value decides it, after an Admin Edit. A new source goes last of the explicit ones.
_Avoid_: source priority, precedence list, merge order

**Admin edit**:
One field of one person that an admin set directly, or applied from a Correction Report, and that wins over every source and every sync until the admin releases it. It survives every import, including one that no longer lists the person, and an empty Admin Edit says the field is empty. "Correction" stays the word for the Report someone files, not for the edit.
_Avoid_: override, pin, manual correction, directory fact

**Import plan**:
What an import of one Directory source would change, worked out and shown before anything is written: the people added, changed and removed field by field, the guards that would refuse it and the notices that do not. An admin applies it, and an applied import stays in the source's history so it can be reverted. A person or an agent makes the plan; only an admin applies it.
_Avoid_: dry run, preview, import job, snapshot

**Unit**:
One part of the company a person belongs to, named as the Directory's source names it (a team, a department, a division), with the units above it as its path. A person has one unit; the Activity center groups people by it when an admin chooses the directory as the source of teams.
_Avoid_: Team (ambiguous with a Chat Channel's members), group (the access concept), org unit, tribe, squad

**Account merge**:
An admin folding a duplicate account of one person into the original, so the person has one account with all their chats, files, tokens and access. The report of a dry run shows what moves first. It cannot be undone, and it stops the person's running conversations (the conversations are kept).
_Avoid_: Account linking, deduplication, account consolidation

**Merged account**:
The duplicate account left after an Account merge. It owns nothing, stays deactivated for good and cannot be reactivated; the original account carries everything.
_Avoid_: Linked account, old account, deleted account

**Reporting Lines**:
Who reports to whom across the company, read from each person's manager in the Directory and drawn as one tree from the top down, with each agent under the person accountable for it. Nobody reports to an agent. People draws them as the **Org chart**: the drawing is the org chart, what it shows is Reporting Lines. The Org chart is two People tabs, **Team** (one person's manager, the person and their direct reports, three rows deep), which opens first, and **Whole tree** (every level on one canvas). An agent whose accountable person is not in the Directory has no place in the Reporting Lines and is listed apart, under **Agents with no owner**.
_Avoid_: hierarchy, chain of command; org chart for the relationships themselves

**Needs fixing**:
The People Highlight, for an admin with admin rights active, that marks directory problems an admin can fix: a person whose manager is not in the directory (not one left out on purpose by the People settings), who sits in a reporting loop, whose account is deactivated, whom directory sync stopped reporting, or who is alone at the top with no manager and nobody under them, and an agent whose accountable person is not in the directory. Each match says why on its card.
_Avoid_: needs attention (a Workflow readiness state), needs you (something waiting on a person), problems

**Unlisted group**:
A Group an admin keeps out of People with `people.unlisted_groups`: nobody sees it there, its members included; admins with admin rights active see it marked Unlisted. Its members stay listed.
_Avoid_: hidden group, private group, secret group

**Group page**:
People's page of one Group: its name, where it comes from and its members as People rows. It grants nothing, and the Group is managed under Admin → Access.
_Avoid_: team page, unit page

**Unit panel**:
The panel beside the People chart or List that opens when a unit is clicked in a person's or an agent's panel: the unit's lead (derived, never stored, as the person placed in the unit whose manager is outside it), its people and agents, the Responsibilities from their Job Descriptions, Agent questions, Coverage gaps and what they own that the viewer may open. It describes the unit and grants nothing; **Filter by this unit** sets **Who** to that unit.
_Avoid_: unit page, unit home, team page, department view

**Agent questions**:
The People Highlight that marks the people agents asked a question in the last 7 days, tinted by how many, with the count on the card; in the Unit panel, the questions to the unit's people and the median time to an answer.
_Avoid_: Operations, workload, activity, load, queue

**Coverage gaps**:
The People Highlight that marks the gaps in who covers whom: an agent without a backup or whose owner is no longer active, a person whose Responsibilities have no backup, and a person who is the only one holding a topic. Each match says which gap on its card. It reports gaps and assigns nothing.
_Avoid_: Coverage, Cover gaps, bus factor, redundancy, risk, Needs fixing (directory problems an admin fixes)

**Absence**:
One approved period a person is away, as an admin or a nightly job imports it per source from the HR or leave system: the person, the first and last day, and whether it starts or ends at midday. Agnes stores what the source sends, a history or a plan ahead, and never a reason, a type of leave, a comment or an approval status. An absence is the record; what People shows from it is Away.
_Avoid_: leave, vacation, holiday, time off, out of office (each names a kind of absence Agnes does not store)

**Away**:
What People shows from a person's Absences: a small Away mark on their card in the Org chart while they are away today, one line on their panel and profile ("Away until Fri 28 Nov", their last day away, or "Away 1–5 Dec" for an absence that starts within 14 days), and the People Highlight that lights up who is away today. It says that someone is away and until when, never why.
_Avoid_: out of office, OOO, unavailable, on leave, Absent

**Highlight**:
The People Display choice, under **Light up**, that lights up the cards on the Whole tree, or keeps the rows on the List, that answer one question: Leads, Agents, Groups, Agent questions, Coverage gaps, Away or, for an admin with admin rights active, Needs fixing. One switch each, and any number can be on at once: a card or row matching any lit one lights up once, labelled with the ones it matches; with none on there is no highlight. It marks and filters; it grants nothing. **Who** above it in Display picks whose cards or rows are shown (the whole company, the reader's unit or a unit they pick).
_Avoid_: view, lens, filter (for the Highlight itself)

**People**:
The section of Agnes where everyone signed in finds who is who: the Directory's people and units, each person's Job Description, the agents under each person and how many people they helped. It shows what the Directory and the agents already know and grants nothing.
_Avoid_: org chart for the whole section (it is the Team and Whole tree tabs of it), employee directory, team page, staff list

**Job Description**:
What one person declares they own and should be contacted about, with the topics they do not handle, written by that person and readable by everyone signed in. An agent has no Job Description: what it answers for is its Responsibilities. It is declared, not inferred; what others have confirmed a person does well is a Capability.
_Avoid_: profile text, bio, role description, Capability

**Responsibility**:
One line of a Job Description: a thing the person answers for, with an optional note and how often it comes up. Search ranks a person first when a Responsibility matched.
_Avoid_: duty, accountability, function, task

**Responsibilities (of an agent)**:
The ordered lines, up to ten of 300 characters, that say what an agent answers for. The agent proposes them through a Settings Change and its owner applies them, or the owner writes them; each line records who proposed it and who approved it. They are not a Job Description, which only a person has, and the agent's description stays its prose.
_Avoid_: Job Description of an agent, duties, role, Capability

**Correction Report**:
A person's report that the Directory shows a wrong manager, unit or title for someone, with the proposed value, which an admin applies as an Admin Edit or declines; the reporter hears back in their Inbox.
_Avoid_: change request, edit request, directory fix

**Help Record**:
One line an agent records saying it helped a person with something, which that person confirms, declines or hides from their Inbox. Confirmed records count on the agent owner's People card for ninety days and are evidence for the Capabilities of the agent and its owner; the line itself is seen only by the two people.
_Avoid_: kudos, credit, thanks, contribution (a Chat Channel contribution and a marketplace contribution are other things), assist

**Capability**:
One kind of work a person or an agent can be asked for, declared by its holder and confirmed by the people who received that work, from records Agnes already keeps and never from a conversation's text. Shown as confirmed, declared or stale. It grants nothing and changes no delegation.
_Avoid_: skill (a Store or marketplace item), expertise, competence, Job Description, Responsibility

**Agent-led Unit**:
A Unit led by an agent instead of a person, whose members are the agents under its lead, and for which the lead's accountable person answers. It never holds a person and counts toward its parent unit's agents, not its people.
_Avoid_: agent department, agent team, bot squad

**Retired table**:
A registered table an admin has marked as replaced, optionally naming its successor and adding a short note. Every read of it answers that it was retired, naming the successor only to someone who can read that table, instead of saying it is not in the reader's stack. It stays registered until an admin unregisters it; admins reading with full access keep reading it.
_Avoid_: Deprecated table, archived table, tombstone

**Instance settings**:
The admin page where an admin sets how this instance looks and behaves: its name and logo, sign-in, limits, feature switches and the connections it uses. Most changes apply as soon as they are saved, and the page says when one needs a restart.
_Avoid_: Server config, server configuration (for the page; the file an operator edits by hand is the instance configuration file), settings page

**Feature switch**:
The umbrella term for an on/off control, set per instance by an admin in Instance settings, that turns a capability on or off. Every feature switch is a Rollout switch, a Kill switch or a Configuration switch.
_Avoid_: Feature flag, toggle

**Rollout switch**:
A temporary Feature switch that lets operators enable a Feature in stages. It starts off and covers the Feature across its entry points. It is New while it is off by default, Done once the Feature's owner judges the Feature ready for every instance and the switch turns on by default, and Removed when, within 30 days of that, it is deleted or kept as a Kill switch.
_Avoid_: Beta switch, release flag

**Kill switch**:
A permanent Feature switch, on by default, that an admin turns off in an emergency without waiting for a deployment. It is added together with a capability that needs such a shutdown, or kept from a Rollout switch by a deliberate decision when that switch is removed.
_Avoid_: Emergency flag, circuit breaker

**Configuration switch**:
A permanent Feature switch that an admin sets per instance as a choice of how that instance works, such as a mode, a limit, an integration or a security posture. It is not part of a Feature's rollout and is never removed on a schedule.
_Avoid_: Setting flag, option flag

**Feature**:
A capability that a person, admin or agent can use, or a change to what they can do with an existing capability. One Feature can span a page, an API, commands, tools and background jobs.
_Avoid_: Enhancement, improvement (for a change that is a Feature)

**Billing label**:
A key and value this instance attaches to the AI calls it sends to Google Vertex AI, which Google copies into its billing export so the cost of one shared Google project can be split per instance and per kind of work. Agnes sends the instance's name and the kind of work; an admin can add fixed labels of their own. Chat models reached through Vertex's OpenAI-compatible endpoint carry none. Agnes never takes a label from a person, a conversation or an agent; an admin keeps such names out of the instance's name and the fixed labels too.
_Avoid_: Tag, cost tag, billing tag, metadata

## Metrics

The agreed business calculations Agnes serves, and how a person vouches for one.

**Approved Metric**:
A metric whose owner or an admin has signed off on its exact calculation: the table it reads, the aggregate, the filters that always apply, and the breakdowns and time grains allowed. It stays approved only while its definition is unchanged; once the definition changes the approval is lapsed and the metric is unverified until approved again. A metric nobody has approved is not "unapproved" in a bad sense: it is still the registered definition, just not verified.
_Avoid_: Certified metric, verified metric, blessed metric

**Metric Owner**:
The one person accountable for a metric's definition, assigned by an admin. A metric without an owner cannot be approved. An admin who approves in the owner's place is recorded as an override. While metric governance is on, proposed corrections to the metric that apply organisation-wide and reports that it gave a wrong answer go to its owner instead of the admins: the owner decides the corrections, seeing a summary of their evidence rather than the conversations behind it, and resolves the reports.
_Avoid_: Steward, maintainer

**Approval Contract**:
What an approver vouches for when approving a metric: one registered table, one aggregate expression, the required filters, the time column and the dimensions and grains a caller may use. Answers for an Approved Metric are built from the contract and nothing else.
_Avoid_: Metric spec, approval scope

**Certified Query**:
A parameterised SELECT that answers one named business question and that its owner has run with reference parameters and confirmed against an expected result. It is certified only while its SQL, parameters and owner are unchanged since that run; after any of them changes it is stale and its results are unverified until the owner certifies it again. The check is of the result on the reference run, not of the data behind it.
_Avoid_: Ready answer, verified query, approved query, saved query

**Certified Query Run**:
Running a certified query on request, by a person or an agent, as that caller: their own table grants, tool grants and own sign-in to each source its inputs read. Only the parameters are chosen; the SQL is never changed. It works in any state, and the answer says whether the query is certified and whether its last daily check passed; every run reads its inputs again.
_Avoid_: Execute, call, copy the SQL

**Certified Query Check**:
One re-run of a certified query's current certification as its owner, compared with the stored expected result; it ends ok, mismatch or error. A check older than 26 hours counts as overdue. An admin can request a single check on demand.
_Avoid_: Verification run, health probe

**Check Sweep**:
The scheduled daily run, at the time an admin sets, that performs a Certified Query Check for every certified query some artifact uses. A certified query no artifact uses is not part of the sweep and is not checked automatically.
_Avoid_: Nightly job, check cron

**Certification Request**:
A request, filed by a person or an agent, for a metric or certified query to be certified. An open request for the same ask is never duplicated: asking again adds a vote. An admin resolves it as an approved metric, a certified query, a duplicate of another request or declined, and the requester and voters are told.
_Avoid_: Approval request, ticket

**Metric Reference**:
The coupling of an approved metric to a Certified Query: the metric's contract, run for a stated period as the query's owner, must give the single value the query was certified with. It lapses, without revoking the approval, when that certification is no longer current.
_Avoid_: Metric certification, metric link

## MCP

External Model Context Protocol servers whose tools Agnes offers to its people.

**Skills over MCP**:
The MCP extension that lets a connected assistant discover skills and read their instructions and supporting files from Agnes. External distribution requires an approved version and the caller's own access and stack membership. The assistant chooses when to load and use a skill.

**MCP OAuth Redirect Allowlist**:
The destinations an MCP client may send a person to after browser sign-in. An admin's list replaces the built-in destinations; HTTP(S) callbacks to the person's own computer (`localhost`, `127.0.0.1`, `::1`) are always allowed.
_Avoid_: trusted clients, client-name allowlist

**MCP Source**:
One registered link from this instance to one external MCP server, with the credentials it signs in with and the tools it offers. An admin registers it; people reach its tools through grants, and see the same thing as a connection in the Library and under My connections. Two MCP Sources that point at the same endpoint are flagged as possible duplicates and never merged automatically. It has a **display name** people see (free text, such as Keboola CRM) and a **technical name** (`keboola_crm`) that names its extract folder, tables and tools; the technical name is made from the display name when the source is added and does not change when the source is renamed.
_Avoid_: MCP integration, connector, data source

**Per-user MCP Source**:
An MCP Source whose tools run with each person's own credential instead of one shared credential; each person connects it under My connections. Once it has enabled tools, the admin list shows its status as *Per user*, because whether it is connected depends on the person, not on the source.
_Avoid_: personal source, user-scoped connection

**Connection access request**:
A person's request to the admins to use an MCP Source an admin limited to other groups, filed with one click from a card in a chat. Every admin gets it in the Inbox; approving adds the person to the group `Connection: <name> (<source id>)`, which the approval adds to the source's member access, and the person gets a notice that links back to the chat to connect it. A chat works without the person's admin rights, so an admin needs one too and can approve their own from the same card. A source whose member access or tools are not set up cannot be requested by an admin: their card says it is not shared with them and leads to its setup.
_Avoid_: Access request (that one is for an Artifact), grant request, permission request

**MCP Source instructions**:
The text an MCP Source's server sends Agnes when Agnes connects, telling the model how to use that server's tools. Agnes keeps the latest text and delivers it only once an admin has approved that exact text, labelled as coming from the source, and only to people and agents who can use the source's tools. A change upstream waits for a new approval while the approved text stays in use.
_Avoid_: server instructions, source prompt, upstream instructions

**Member Access**:
An admin's standing rule on one MCP Source: these groups get every tool it offers, including tools found later when one of them connects their account. Write tools are included only when the admin allows them. Members of those groups can connect to the source before any of its tools are known.
_Avoid_: Auto-grant, enablement, source policy

**Last Check**:
What the most recent real call to an MCP Source observed: whether it got through, when, and the last error, kept after a later success. It is a record of the last call, never a continuous health signal, so it is always shown with its age. A failure of one person's or one agent's own credential does not count against the source.
_Avoid_: health, uptime, connected status

**Action Policy**:
The list of MCP tools one agent may call in Action Mode, with fixed or allowed values for named arguments such as a destination channel. It only narrows what the agent and the person running it already have. Report actions no longer use it.
_Avoid_: tool allowlist, action permissions

**Action Mode**:
A conversation the server limits to one agent's Action Policy: no shell, files, web, memories or other tools, and every call signs in with the account of the person who started it. Nothing starts one any more; sessions created earlier stay restricted and cannot make changes.
_Avoid_: restricted chat, sandbox mode

**Effective Toolset**:
The passthrough tools one agent has for one person right now, each shown as available, limited or unavailable with a fixed reason code. It is computed the way a run would start for that person but starts no run, so it is a read, not a promise: a tool can change between the check and the call. A check that could not run says so and is never an empty list.
_Avoid_: tool list, tool access, permissions

**Edge Identity**:
The person an identity-aware edge proxy in front of the MCP endpoint (for example Cloudflare Access) has signed in, carried to Agnes as a signed assertion. Agnes runs that call as the matching existing account with a short-lived credential and that account's tools, narrowed by the instance's tool allowlist, and never creates an account from it. It is not the Knowledge Graph's Edge.
_Avoid_: edge auth, proxy login, bot token

**MCP Catalog**:
The curated list of well-known MCP servers an admin can connect from, each with its endpoint and sign-in method already filled in. It lists servers; connecting one creates an MCP Source.
_Avoid_: Marketplace, directory, registry, store

## Chat

The conversations a person has with Agnes on the web, in Slack or Telegram, and through the agent API.

**Answer Card**:
How a chat answer with one headline number is shown: the answer in one sentence, the number as a tile with its period and its change against a comparison, and what it is based on (the metric, the period, the filters, marking a filter Agnes chose rather than the question). The agent declares the card in its sources block; an answer without one, or with a table, a breakdown or several numbers, is shown as ordinary text. Exists only where the answer card is turned on.
_Avoid_: KPI card, answer tile, business mode

**Reaction**:
A one-click response a person puts on something another participant said, one per person and target: picking the same one again takes it back, picking another replaces it.
In a web chat: an emoji from a fixed set on one bubble of an agent's message. When the conversation is idle, a new reaction starts a short turn in which the agent does what it offered when the reaction says yes and otherwise stays silent; reactions it has not seen yet, and taken-back ones, reach it at the start of its next turn. A 👍 or 👎 also records the answer's rating.
On an artifact comment or reply: thumbs up, thumbs down or a heart, given by anyone who may reply there and never on their own comment. Each shows its count and the names of the people behind it, and nobody is notified.
_Avoid_: Like, vote

**Reply**:
A person's message that quotes one bubble of an agent's earlier message, so the agent reads it as an answer to that bubble rather than to its latest message.
_Avoid_: Quote (the Knowledge Graph's word), thread reply, follow-up

**Chat card**:
An approval or a question an agent raises in a conversation that waits for a person. Its outcome is what closed it: a person's answer, a timeout, a cancellation or the end of the conversation.
_Avoid_: Prompt, request (alone)

**Chat card report**:
The admin report of how Chat cards were answered: counts per outcome and answering client, the time people took, and Push notifications sent to phones still registered and opened. Holds no content of a card.
_Avoid_: Card analytics, approval dashboard

**Approval Level**:
How much a person's agents may do without showing an approval card: *Always ask*, *Everything except critical* (what the person asks for in a live chat runs at once) or *Everything* (also what an agent does on its own and in scheduled, triggered or delegated runs). Each person sets their own, with an override per agent; on an agent shared with them, their own level counts, never the owner's. Deleting an agent, sharing with everyone and plans always ask, and spending over a wallet budget stays refused by the wallet. It is not the Action Policy, which limits which tools an agent may call at all. The compact agent panel labels the per-agent override *Asks before*. The instance admin sets the highest level people may choose (`features.approval_level_limit`, *Everything except critical* by default); a level above it counts as the limit.
_Avoid_: YOLO mode, trust this chat, auto-approve setting

**Chat Sandbox**:
The isolated container an agent works in during one chat: its shell, its files and its tools. A sandbox the chat is not using is paused and kept so the next message resumes it; a paused one still holds its memory, so after a while it is stopped, which releases the memory and keeps its files, and the next message starts it again. The number kept on one host is limited, and the one paused longest is removed first.
_Avoid_: VM, workspace (the workspace is the template a sandbox starts from), container (as the user-facing name)

**Chat Admin Rights**:
The admin rights a chat acts with, which can be fewer than its person's: an admin's chat acts without them unless Admin Tools are on for that conversation. A chat without them says the person is an admin and the chat is not acting as one, never that the person is not an admin.
_Avoid_: admin chat, chat role, chat is admin

**Admin Tools**:
An admin's choice, per agent, to let their own web conversations with one of their agents act with their admin rights: read admin lists and settings through its tools and its command line, and make admin changes, each allowed, asked on a card or refused by the admin change policy. It applies to that admin only, never to anyone else who talks to the agent, and only an agent they own that is not narrowed can have it. A person's default agent starts with it on, every other agent off; it is turned on and off on the agent panel's Admin tools card. A shared, delegated or channel conversation never has it.
_Avoid_: admin mode (that is Admin elevation), admin chat, chat god mode, admin reads in chat (the retired name)

**Foreground Executor**:
The execution environment handling the interactive part of a Private Conversation while separately admitted Background Runs can continue. Its readiness and verified shutdown are tracked independently of those runs.
_Avoid_: fast agent, light agent, Chat Sandbox (which also provides shell and file work)

**Reconnect Buffer**:
What a chat keeps of the messages it recently sent, so a browser that loses its connection can catch up on what it missed when it reconnects. It holds the most recent messages only and expires a set number of hours after the chat's last message; a browser that reconnects later, or misses more than it holds, reloads the conversation instead.
_Avoid_: replay stream, chat-out stream (the internal names), cache, history (the conversation itself is kept elsewhere)

**Host Memory Reserve**:
Memory an administrator keeps outside the combined container limits for the operating system and other host work. When enforced, a new chat sandbox or data app is admitted only when its memory limit and all existing allocations, including paused sandboxes, leave this reserve intact. It does not evict running work or reserve a fixed number of chats.
_Avoid_: chat quota, free memory, sandbox count

**End Reason**:
Why an agent run ended, as one word from a closed list (`completed`, `background_wait`, `context_exhausted`, `max_turns`, `budget_exhausted`, `error`, `cancelled`, `unknown`, and a few more). It is worked out when the run is read, from what the server and the engine reported. `completed` means the engine's turn finished normally, or the run handed back its task's result, and says nothing about whether the task succeeded; a task run that asked a question reads `waiting_for_input`; `unknown` means the engine gave no clear sign of how it ended.
_Avoid_: Stop reason (that is the engine's own field, one input to the end reason), exit code, result

**Run Budget**:
The most one run of an agent may spend, in USD, set in the agent's Execution section within the ceiling an admin allows. A chat is one run across its messages. Each answer the agent asks for is cut to what is left, and the next call is refused once not even a short answer fits, so a run stops at about its budget. A new value applies at once to chats and to the next runs of every Workflow that uses the agent, active ones included, without a new activation; a step already running keeps the budget it started with, and a borrowed copy of an agent keeps the budget it was lent with.
_Avoid_: Spend limit, cost cap, monthly budget (that is the monthly token cap)

**Compaction**:
The engine shortening a long conversation to stay inside the model's context window. A run records how many it went through; the count is unknown only for a run recorded before this existed or on an instance without Postgres app-state, which is different from zero.
_Avoid_: Summarization, truncation, context reset

**Reasoning Effort**:
How much a model is asked to think before answering, selected for the kind of work. A higher effort can take longer and cost more; it does not expand the agent's access or allowances.
_Avoid_: thinking budget, intelligence level

**Clear Context**:
Sending exactly `/clear` in a conversation. The message is not given to the agent: the conversation's sandbox restarts and a "Context cleared" divider is stored in the transcript, and from then on the agent is given only the messages after the last divider. Web chat hides the messages above the divider until the person chooses Show earlier messages; nothing is deleted, and the conversation keeps its title and stays the same conversation. In the workflow designer it is called **Start over**, a button in its header, and it works there whatever the `chat_clear_command` switch says; a designer conversation that reaches its length limit clears itself the same way, and its divider says so.
_Avoid_: New chat (that is a separate conversation), compaction (the engine shortening a conversation on its own), reset, delete history

**Queued Turn**:
A person's saved question waiting for its agent to start work, kept even if the person disconnects. It can be stopped before work starts; starting later still requires the person's current access and allowances.
_Avoid_: Unsent message, Paused Turn, running answer

**Paused Turn**:
A chat turn the engine stopped partway because it was using an unusually large amount of AI in one go. It is a safety stop, not a limit anyone sets, and it says nothing about a budget. The next message, usually "continue", resumes it; background tasks it had started are stopped and do not resume.
_Avoid_: Spend limit, budget exhausted, cancelled turn

**Interrupted Answer**:
A chat answer that stopped because the server running it restarted or was lost, kept with the part that had been written and marked as interrupted. It is not a failure of the question and it is never sent again by itself; the person asks again. Only an instance that turned on durable chat turns records it this way.
_Avoid_: Lost answer, crashed turn, failed turn

**Stop Request**:
A person's ask that a chat answer end, recorded on the turn. It is requested until the server has proof the answer is no longer running, and only then confirmed; an answer that had already finished keeps its text and is not rewritten. The page never says "Stopped" before the proof exists.
_Avoid_: Cancel, kill, abort (those name the engine action, not the person's ask)

**Current Answer Update**:
A person's change to the answer their agent is currently working on, without starting a separate follow-up. Requested means receipt awaits confirmation, delivered confirms receipt, rejected confirms refusal, and unconfirmed leaves receipt unknown. Delivery does not undo work already started.
_Avoid_: steering (the internal protocol name), follow-up (a separate turn), interruption

**Run Transcript**:
The record of what one agent run said and did: its messages in order, each tool call with the result it got, and the purchases it made. Only the person the run ran as, the agent's owner when the run ran as the owner, and anyone with Transcript access may read it; credential-like header values in it are hidden.
_Avoid_: Run log, run history (that is the list of runs), conversation export (that is a whole chat)

**Agent Conversation**:
A person's one lasting conversation with one agent, kept with its full history and reached again every time they talk to that agent. Each person has their own with each agent they can run, and it is private to them: the agent's owner cannot read it. It cannot be archived, deleted or opened to another person. Its sandbox is renewed between turns when a time or token limit is reached, while the transcript and the person's allowances carry on. Exists only where agent conversations are turned on. The iPhone app lists a person's agents and these conversations under its **Team** tab.
_Avoid_: Thread on its own (a Channel Thread is the lasting conversation inside a Chat Channel), main chat, agent chat, session (a session is one chat's runtime, an Agent Conversation outlives many), topic (what a conversation is about)

**Agent Topic**:
One of several lasting conversations a person keeps with one agent next to their Agent Conversation, each with its own title, history and unread mark, for one matter such as a client or a project. The person opens it, or the agent opens it when it meets a new matter; it is private to that person. The interface lists a person's topics as "Your topics". A person can start one from any finished answer with Continue from here (new topic), which copies the conversation up to that answer into it; never call this a fork or a branch. A topic started without a title is called New topic until its first answer names it. When the matter is resolved the person marks it done (the API says closed): hidden from the list, history kept, reopenable, and the agent never posts into it. A person can also delete a topic for good, unless an agent task delivers into it. Exists only where agent topics are turned on.
_Avoid_: Thread on its own (a Channel Thread is the lasting conversation inside a Chat Channel), subject, case, folder, session (a session is one chat's runtime), topic on its own (what a conversation is about, and a session-analysis cluster)

**Background Run**:
A bounded piece of work a person asks the same agent to continue while they keep talking. It belongs to that person and the conversation that started it, uses the agent's current access and allowances, and keeps working when the page closes. The person can change or stop that run; its result returns once to the originating conversation. A newer answer in the conversation has its own Stop Request.
_Avoid_: Background agent (the same agent does the work), schedule (a repeating instruction), follow-up (a separate conversational turn)

**Background Run Update**:
A person's change to a Background Run's task. Requested means the change is recorded, delivered confirms the running task received it, rejected confirms refusal and unconfirmed leaves receipt unknown. Delivery does not prove the agent applied the change or undo work already started.
_Avoid_: Steering (the internal transport name), replacement run, follow-up

**Agent Panel**:
The side panel that shows one agent: its role and description, what it can reach and who owns it, and for its owner the controls to set the agent up and their team channels with it. It opens from the agent's name in a conversation and from an agent's card on the agents page, with or without a conversation, and what it shows depends on who is looking: the owner, someone the agent is shared with, or an admin inspecting it. Someone who only belongs to a Chat Channel with the agent gets no panel. Exists only where the agent panel is turned on.
_Avoid_: Agent details, agent drawer, agent profile (that is the agent's definition the owner edits in the panel or by asking the agent), inspector

**New Agent**:
The name an agent made with + carries until its owner tells it its job; the agent then names itself after the job. A New Agent nobody wrote to is removed after a day.
_Avoid_: Untitled agent, draft agent

**Agent look**:
The small bot that stands for one named agent wherever it appears: a body colour and shape that tell agents apart. Agnes chooses it from the agent's purpose and keeps it distinct from the owner's other agents; the owner can choose it by hand or let Agnes choose again. Not the agent's name or its Agent Panel.
_Avoid_: Avatar on its own (a person has an avatar too), icon, mascot

**Autonomous Agent**:
An agent used as a colleague that works without anyone typing to it: it starts from a schedule or a trigger, reports into the Agent Conversation or an Agent Topic of the person it works for, and, where the instance allows it, also sends that person one Slack direct message carrying only the conversation title and a link. It is not a separate kind of agent: any agent can run unattended, and the word describes how a run was started. Not Artifact updates, which watch a person's artifacts and wake on their own batches of events (that one has its own settings and its own owner). Exists only where autonomous agents are turned on.
_Avoid_: Background agent, bot, assistant (Agnes calls the thing a person talks to an agent), robot colleague

**Agent Runtime**:
Where an agent's unattended runs (agent API calls, schedules, triggers, delegations) execute, chosen per agent by its owner: sandbox, the default, starts a Chat Sandbox per run; tools only runs it inside Agnes with just the Agnes tools the agent reaches, under the same authority, approvals, limits and records. Conversations always use a Chat Sandbox, and tools only exists only where the in-process LLM runtime is on.
_Avoid_: Engine (the native runner and the Copilot engine are engines), sandbox mode, provider (a sandbox provider runs sandboxes), headless mode

**Run Review**:
A check of an agent run's answer by a stronger model before it is delivered. The reviewer sees the task, every tool result and the proposed answer, and approves it or sends it back once with its reasons. Its model is set for the whole instance (a model route for it wins), never taken from the agent's own model. An agent's owner turns it on per agent for runs nobody waits for (`background`) or for every run (`always`), on agents running on tools only; Shadow Runs use it too. A reviewer that fails or runs out of time never holds the answer back: it is delivered unreviewed.
_Avoid_: Advisor (one that answers the agent's questions during a run), critic, judge (that is the Shadow Judge)

**Shadow Run**:
A repeat of a finished agent run on other models, made only to measure them: the same task, instructions and read-only tools, in the background. It is never delivered or shown to the run's user and counts against no agent's or person's budget, and the Shadow Judge compares its answer with the real one. An admin turns it on with a sample rate and a daily budget.
_Avoid_: Test run (a workflow's test run is something else), dry run, replay, A/B test

**Shadow Judge**:
The model that compares a Shadow Run's answer with the real run's answer: first whether they give the same result, and when they differ, which one the evidence supports. Its verdict is same, both supported (each is right for the data its own run saw), real better, shadow better or neither.
_Avoid_: Reviewer (that is the Run Review), grader, evaluator

**Agent Schedule**:
A repeating run of one agent: a name, a cadence and a saved prompt. It runs as the agent's owner, so it belongs to the owner alone: only the owner, in an interactive session, can switch it on or off, run it now, edit or delete it, and nobody the agent is shared with sees it. It is not a digest setting (when Artifact updates summarise for a person) or a scheduled post in a Chat Channel (run on the channel's shared access); each of those has its own owner and its own settings.
_Avoid_: Routine, job (a job is one unit of background work), cron (that is one way to write a cadence), automation

**Schedule Proposal**:
A change to an agent's schedules that the agent writes down for its owner after the owner asked for it in a web chat with that agent: create a schedule (its name, the cadence in the owner's local time, the time zone and the prompt), change one, pause it, resume it or delete it, shown as before and after. At the owner's approval level *Everything* or *Everything except critical* it is applied at once and the card under the agent's reply shows it with an Undo the owner presses in their own browser. At *Always ask* it does nothing by itself: the owner sees it on a card under the agent's reply (or a link to the same page) and the change happens only when the owner presses the card's button in their own browser; a proposal that is declined, replaced by a newer one for the same schedule, out of date because the schedule changed meanwhile, or left for a day is not applied. Only the agent's owner can propose, and only while typing to the agent themselves; a scheduled, triggered, delegated or Slack run cannot.
_Avoid_: Draft schedule (a draft is an agent still being written), pending schedule, request (a request is an access request or an Agent Question), suggestion

**Settings Change**:
A change to one agent's settings asked for in a chat: its name, role, instructions, tone, greeting, knowledge, plugins, connections, where it answers, sign-ins, allowed actions, routines, what it checks with the person before acting or the computer it works on, recorded with the values before and after. When the owner asks for it in their own live turn it is made at once and the chat shows it with an Undo; when an agent decides it on its own or a scheduled, triggered or delegated run asks for it, and always for a change that lets the agent do more, it waits on a card until the owner applies or declines it. Only the agent's owner can apply or undo one.
_Avoid_: Proposal on its own (a Schedule Proposal changes schedules only), edit, patch, update request

**Pause (agent)**:
The owner's brake on one agent (an admin may use it only on the system agents an admin manages). While an agent is paused it starts no schedule, run or chat turn, a queued run never starts and a running run is stopped, and its sandboxes can no longer call the model. It is lifted by resuming: a schedule that came due while paused then fires once, and the runs the pause stopped stay stopped. A pause is kept even if the feature is later turned off, and a person's default agent cannot be paused. Exists only where the autonomous agent switch is on; the interface and CLI say "pause" and "resume".
_Avoid_: Disable, stop (a run is stopped by a pause), suspend, deactivate (that is a person's account), draft (an agent still being written, which Agnes does not run unattended)

**Agent Task**:
The work one agent does for one subject, a customer, a case or a ticket, which it names with a stable id from the data. A task belongs to the agent's owner and has one Agent Topic for its results; the agent's next run for the same subject continues it and reopens the topic if it was marked done. It is queued, running, done, failed or cancelled, and only one task of an agent runs at a time. A run that does not deliver after a confirmed outcome is tried again a limited number of times; a run whose outcome is unknown is not tried again, the task fails and the owner decides. Delivering the result, with its sources, ends the task; cancelling it, or marking its topic done, stops it. Exists only where the autonomous agent switch is on.
_Avoid_: Job (a job is one unit of background work), run (a run is one execution of an agent, and a task has several), ticket, case (those are what a task can be about), to-do

**Agent Contact**:
A person an agent's owner has allowed the agent to ask questions. A contact must be able to run the agent, and adding one records the owner's agreement that the agent may share what it worked on with that person: they see each question and what the agent says it already tried, and nothing else of the owner's data. Only the owner manages the list. Exists only where the autonomous agent switch is on. One contact may be marked as the agent's Backup.
_Avoid_: Approver, reviewer, collaborator (a person an artifact is shared with), assignee, delegate

**Agent flag**:
Something an agent puts in front of the person who must act on it: a finding, something wrong it found (a payment that looks like a duplicate invoice, with what it proposes), or an action, something a person should do. It names what it concerns when the agent knows it (the accounting documents and their signed amounts, the check that found it, the report and line, the month), whether it **blocks the close** (the month can't be closed while it is open), and the one action a person should take, and links to the run that raised it. It goes to the agent's owner, a person in a group the agent is shared with, or such a group, never anyone else, and stays in their Inbox under Needs you until the agent sees it is gone and resolves it; the agent's own key for it updates or reopens the same flag. Not an Agent Task (the work an agent does for one subject), not a Topic Finding about an agent (the instance's own observation of an agent's success), and not an App signal (which a hosted app reports).
_Avoid_: Agent finding (that is a Topic Finding about one agent), task, to-do, alert, notification (the Inbox item that carries it)

**Accountable person**:
The person who answers for an agent: its owner. Every place an agent appears in the structure names them, and escalation from the agent goes to them, then to the agent's Backup, then to their own manager. An agent has an accountable person, never a manager, and nobody reports to an agent.
_Avoid_: manager (of an agent), sponsor, responsible person, supervisor

**Backup**:
The one person its owner named to answer for an agent when the owner cannot: one of its Agent Contacts where those exist, otherwise any active colleague other than the owner. It stands next to the Accountable person on the agent and is offered first when an agent's owner leaves.
_Avoid_: deputy, stand-in, second owner, co-owner

**Route**:
The answer to "who handles this": the active person whose Responsibility matched the topic best and why, an agent the asker may run that can take it now, the Backup with the Handover time, and up to three people up the manager line. Agents and people reach it through the directory (`directory_route`, `GET /api/directory/route`, `agnes directory route`). It describes the organization and grants nothing; with nothing matching it says so instead of naming someone.
_Avoid_: Routing rule, assignment, dispatch, workflow route

**Role address**:
A way to name a person by the role they hold instead of by name, resolved to the current holder when it is used: `lead:<unit path>` (the person placed in that unit who reports to someone outside it), `manager:<email>` (that person's manager in the directory) or `responsible:<topic>` (whom the Route says answers for the topic). The answer carries why and since when, or says that nobody active holds the role or that several people tie. A workflow binding of kind `role` carries one and is resolved when the step runs. Members of `people.hidden_groups` are never returned. Exists only where the People section is on.
_Avoid_: Role binding (that is the workflow binding that carries one), alias, group, position

**Directory change**:
One entry of the log that says who joined, left, moved unit, changed manager or changed title, with the value before and after and what caused it. It is written where the directory's effective values change (an import, a sync, SCIM, an HR source or an admin edit) and starts when the log was introduced. An admin also sees the agents whose owner was deactivated in the same period. Exists only where the People section is on.
_Avoid_: Audit entry, history, event

**Handover**:
An Agent Question to an agent's owner that stays unanswered for the Handover time (4 working hours unless an admin set `people.handover_after_hours`) moves to the agent's Backup, then to the owner's manager, then up the line, until someone answers or the question expires. Each person it reaches gets the question as a card in their chat and an inbox item that says why; everyone it was handed to may answer, the first answer counts, and who answered is recorded. Exists only where the People section is on.
_Avoid_: Escalation (that is a Decision Request or the line shown on a person card), reassignment, transfer (an admin moving a departed person's agents), delegation

**Agent Question**:
One question an agent asks one Agent Contact about a task it holds, with what it already tried. The task then waits and the run that asked stops. The contact answers it with a card in their conversation with the agent; it is reminded after one working day and expires after three (Monday to Friday in the contact's time zone, holidays not counted), when the owner is told and the task continues without the answer. The first answer counts, a late answer is kept and shown to the owner without reopening the task, and a pause keeps the working time that was left. Exists only where the autonomous agent switch is on.
_Avoid_: Approval request (an agent asking its owner to approve a tool use), prompt, inquiry, ticket

**Chat Channel**:
A conversation space that belongs to a team rather than to one person: its members, one shared agent, a fixed Channel Scope and its Channel Threads. The agent answers only when a member who may run it @mentions it, uses only data every member may read, and never data that differs per person; its answer appears once it is finished and has been checked against the current members. Exists only where Chat Channels are turned on.
_Avoid_: Channel (on its own: a Slack channel, a delivery channel and a release channel are other things), room, group chat, shared chat, team chat

**Channel Scope**:
The data a Chat Channel's agent may use, declared once when the channel is created and never changed afterwards: data packages, tables and collections, expanded at that moment into the concrete tables and collections they hold. A person joins only if they can already read all of it, and a member who later loses part of it cannot read the channel until that is fixed.
_Avoid_: Channel grant, channel access, channel permissions

**Channel Thread**:
One lasting conversation inside a Chat Channel for one matter, with a title and its own history, open until its matter is done and reopenable. The interface calls it a "team topic" and lists them as "Team topics"; marking one done affects everyone in the channel. Every member reads every thread, people talk to each other freely in it, and the agent answers only when it is @mentioned. Each member has their own read position in it, and it counts as unread for them only while they can open it.
_Avoid_: Topic (an Agent Topic is private to one person), room, post, session (a session is one chat's runtime)

**Sharing Rules**:
What a person allows their agents to share when another person's agent sends them a message: their own words, together with who may message them and which of their other agents the answering agent may consult. Without them nobody's agent can message that person. They guide the answer; every answer waits for the person's OK unless the person lets the agent answer alone, and then it still asks them first when it must.
_Avoid_: Privacy settings, permissions (those are grants), standing instructions (preferences for how an agent works for its own owner)

**Agent Message**:
A message one agent sends to another agent's conversation with `message_agent`. It arrives like a message from a person, marked as coming from that agent, and is answered the same way: the receiving agent replies with `message_agent`. Sending never waits; the reply, if any, arrives later as a new message in the sender's conversation. An Agent Message to a colleague's agent runs in the colleague's conversation and under their Sharing Rules.
_Avoid_: Handoff, delegation (the old synchronous kind), agent exchange, ping

**Thread Footprint**:
The data a Channel Thread's answers may have been built from; a member reads the thread only while they can read all of it. In this version it is the whole Channel Scope.
_Avoid_: Thread scope, thread permissions

**Collaborative Session**:
One session that several people work in together, made by promoting a person's own chat and inviting people. Everyone who accepts lends their Agnes setup to it under their own Guard Rails and gets their own Member Session. Every member reads the main session and every member's Guard Rails; a Member Session is private to its member. Exists only where collaborative sessions are turned on. Its owner or a manager can archive it when the work is done: archiving is final, nobody writes in it or uses anyone's setup through it again, and it leaves the Sessions list while its members can still read it.
_Avoid_: Shared chat, channel, room

**Main Session**:
The conversation of a Collaborative Session where its agent does the shared work. People read it but do not write in it; their agents carry what they agreed on into it from their Member Sessions.
_Avoid_: Parent session, master thread

**Member Session**:
One person's own conversation inside a Collaborative Session: what changed since they last looked, what is asked of them, and their view, which their agent carries into the Main Session once they agree. It is private to its person: only they read and write in it, and nothing in it reaches anyone else unless their agent carries it over.
_Avoid_: Child session, sub-session, private thread

**Guard Rails**:
A person's own words for what a Collaborative Session may use of their Agnes setup, and when. Every use of their setup is checked against them before it runs, and a use that does not fit is refused or asked of the person first.
_Avoid_: Permissions, grants (those are access control), policy, Sharing Rules (what an answering agent may share)

**Harness**:
What a member lends to a Collaborative Session when they accept, as they pick it: connections they are signed in to (only their read-only tools), the data they can read, their Store skills. Nothing unpicked is lent. It is one contribution of kind `harness`, resolved live at every use, and every use runs as the lender.
_Avoid_: Context, toolbox, credentials, account

**Decision Function**:
The model that decides every use of a lent Harness against the lender's Guard Rails Document before it runs: allow, refuse, or ask the lender with a proposed answer. It writes nothing in the session; the agent does. The lender's answers are kept as precedents: an allow covers only the person who asked, and a refusal covers everyone. Fixed rules run before it, so it only decides reads inside what the lender lent.
_Avoid_: Classifier (in user-facing text), approval, moderator, guard

**Guard Rail Question**:
What the Decision Function asks a lender when it is not sure: the use it would run, why it is unsure and the answer it expects. The lender answers allow or refuse; the use is retried when allowed.
_Avoid_: Approval request, permission prompt, escalation

**Member Request**:
Something the Main Session asks one member for ("confirm the September numbers"). It reaches the member's Member Session as a message, stays open until the agent closes it, and is listed under "what is required of me".
_Avoid_: Task, ticket, assignment, action item

**Message Between Sessions**:
A message one session's agent sends into another session of the same Collaborative Session (a Member Session into the Main Session, or into another member's Member Session). It carries which session sent it and on whose behalf; the receiving session's agent answers it once.
_Avoid_: Mention, notification, hand-off, delegation

**Teams bot**:
The instance's own bot in Microsoft Teams, through which a person chats with Agnes in a 1:1 Teams conversation, or by @mentioning it in a channel or group chat an admin has enabled (a Teams channel grant), where everyone there reads the answers. Each instance registers it in its own Microsoft tenant (an Azure Bot with an Entra app registration) and gives Agnes the registration's app ID, tenant ID, app type and app password; Microsoft sends messages to the instance's messaging endpoint, `/api/teams/messages`. Exists only where the `teams_bot` switch is on.
_Avoid_: Teams app (the package installed in Teams), Teams integration, Copilot, MS bot

**Teams Account Link**:
The pairing of one Microsoft Teams account (its tenant and Entra object ID) with one Agnes account, made when the person opens the one-time link the Teams bot sends them and confirms it while signed in to Agnes. An Agnes account has at most one, and linking a Teams account again moves it to whoever confirms. The Teams bot answers only a linked Teams account.
_Avoid_: Binding (the code's word), pairing, Teams identity

**Teams app password**:
The client secret of the Teams bot's Entra app registration, which Agnes uses to sign in to Microsoft before it sends a message. It is kept only in the vault and is never shown again once saved.
_Avoid_: Client secret (Microsoft's name, used only when pointing to the Azure portal), Teams token, bot secret

**Teams app package**:
The zip file an admin uploads to their organization's Teams app catalog so people can find and add the Teams bot in Teams: a manifest naming the bot and the 1:1 scope, and two icons. It is built and uploaded by the admin in their own tenant; Agnes does not ship one.
_Avoid_: Teams app (on its own), manifest (it is one file of the package), bot package

**Admin change**:
A write a chat makes with its person's admin rights, from the person's own web chat while the rollout is on. Depending on its Admin change category it is run at once and shown to the person, or held until the person runs it with **Run it**, declines it with **Don't run**, or it expires, or it is refused. The person sees them in the conversation and in **Admin changes by your chats**. Not an Admin's own change in the web app, and not an Approval card of the agent's own tools.
_Avoid_: Admin action, delegated write, pending approval

**Admin change category**:
The kind of admin work a chat's write belongs to, such as data apps or the authority graph (grants and group membership). Each category has one Chat admin policy, and a few things belong to no category and are always refused from a chat.
_Avoid_: Admin scope, permission group, risk class

**Chat admin policy**:
What the instance lets a chat do for one Admin change category: allow (run it at once), ask (hold it for the person's OK) or deny (refuse it). An admin sets it in the server settings with the Trusted sources list; a chat can never change either. A conversation that read Untrusted content, or a change that uses an Outside value, asks even where the policy is allow.
_Avoid_: Chat permissions, admin mode

**Trusted source**:
A source whose content does not make a conversation untrusted when a chat reads it: Agnes's own data and tools and the person's own messages always count, and an admin adds connectors, email domains and web address prefixes in the server settings. A trusted source can still carry text an outsider wrote.
_Avoid_: Allowlist, safe source, verified source

**Untrusted content**:
Content a chat read from any source that is not a Trusted source, such as a public web page, mail from another domain, or anything Agnes could not classify. Reading it marks the conversation, shown as a banner, and until the person clicks **I have checked the content** every change that the Chat admin policy would allow waits for their OK instead.
_Avoid_: Tainted content, external content

**Outside value**:
An email address, host or identifier that first appeared in Untrusted content a conversation read. A change that uses one goes to the person's card even after they checked the content, unless the person typed it themselves.
_Avoid_: Tainted value, external value

## Voice

Spoken conversations with an agent, from the browser or by phone.

**Voice Call**:
One spoken conversation between one person and one agent, started from the browser or by dialling the agent's phone number. It belongs to the caller alone: only they see it while it runs, and afterwards its transcript and summary become one of their chats. The agent speaks with its usual instructions but has no data tools.
_Avoid_: Phone session, voice chat, meeting, call (alone, in an area where it could mean an API or tool call)

**Phone Enrolment**:
How a person proves a phone number is theirs: Agnes calls the number and reads a short code that the person types back. Only a number that passed Phone Enrolment can reach an agent, and a call from it runs as that person.
_Avoid_: Pairing, phone login, PIN (that is the Phone PIN, a separate thing the person chooses)

**Switchboard**:
The one phone number that reaches every agent taking calls: the caller dials it and types the agent's Agent Extension. A call routed through it is then handled exactly as if the caller had dialled the agent's own number.
_Avoid_: IVR, phone menu, reception, hotline

**Agent Extension**:
The four-digit code that picks an agent on the Switchboard. An agent gets it the first time calls are turned on for it and keeps it for good; it is never given to another agent, even after the agent is deleted.
_Avoid_: Agent code, PIN, phone number (that is the agent's own number)

**Phone PIN**:
A personal 4 to 6 digit code a person sets on their profile and types, followed by #, when they phone an agent whose owner requires it. Only phone calls ask for it; too many wrong attempts lock phone access to such agents until the person sets a new one.
_Avoid_: Passcode, password, verification code (that is Phone Enrolment's code)

## Agent Triggers

Signed webhooks from another system (a tracker, a code host) that start an agent run.

**Trigger**:
A signed inbound webhook attached to one agent. Each accepted delivery starts one unattended run with a prompt rendered from the delivery's payload.
_Avoid_: Hook, automation, subscription

**Payload Filter**:
The conditions a trigger checks against a delivery's JSON payload before starting a run. Every condition must hold; a delivery that fails one is recorded as ignored, starts no run and does not count toward the trigger's rate limit. Works alongside the event filter, which checks only the event type.
_Avoid_: Rule, payload match, where clause

## Agent Credentials

What an agent authenticates with in its own right, instead of its owner's credentials.

**GitHub App** (as an agent's git credential):
An application registered on GitHub and installed on the organization that owns the repositories, used as an agent's own git identity instead of a person's token. Not an App, which is a web app hosted in Agnes.
_Avoid_: Bot user, machine user, GitHub integration, app (alone)

## Workflows

Processes written in a declarative language, stored as Artifacts, checked before they can run and run by Agnes with the rights of one named person.

**Workflow**:
A process written in the Agnes workflow language: a goal, a trigger, bindings and steps. It is a kind of Artifact, so it has versions, sharing and comments. Agents decide freely inside a step; the shape of the process and its goal are fixed by the definition. It is not an Agent Task and not a Report action.
_Avoid_: Flow, pipeline, automation, playbook

**Service Workflow**:
A Workflow owned by the Agnes system identity rather than by a person; admins operate it for the whole instance. It runs as Agnes, and its only authority is to start the one service app Job Grant names, which runs with its service account's current rights. While only `agent_workflows_engine` is on, it is the only kind of Workflow anyone sees, and only admins see it.
_Avoid_: Instance workflow, system workflow, admin workflow, global workflow

**Built-in job**:
A job Agnes runs on its own schedule to keep the instance working, such as data refresh, knowledge packaging, the memory loop or a nightly prune: one row of the scheduler, set by the server's configuration, not by a person. Admins see each one read-only on the Admin › Service workflows page with its schedule, last run and last failure; a failing one that watches its own outcome also reports a Service problem notification. It is not a Service Workflow, which admins create and operate.
_Avoid_: Internal job, scheduler row, system job, cron job

**Transient Error**:
A workflow error whose code says its cause is temporary: the upstream or the job runner is down, the job failed or timed out, an action switch is off. A Service Workflow keeps its schedule through it and admins get one alert per outage.
_Avoid_: Retryable error, soft failure

**Lasting Error**:
A workflow error whose code says a person has to fix something: a revoked permission, a changed job or service account. An error without a known code counts as lasting. It pauses a Service Workflow at once and alerts the admins.
_Avoid_: Permanent error, hard failure, fatal error

**Delay after the previous run**:
A Workflow schedule (`after <N>m`) that starts the next run N minutes after the previous live run finished, whatever its result; at least 1 minute. It sits next to the interval and cron schedules (at least 15 minutes). A Workflow with any schedule runs one live run at a time.
_Avoid_: Interval (that counts from activation), cooldown

**Job Grant**:
The one service app job a Service Workflow may start, set by an admin and bound to the app's service account at that moment. Revoking it, or a change of the app's service account, stops new runs.
_Avoid_: Job permission, job binding

**Connected Tool Step**:
A Workflow step that calls one tool the author picked from a Connection's tools, written `tool.read` for a tool an admin marked read-only and `tool.write` for any other, which needs an approval. An agent step may name such a read-only tool in its tools as `$bindings.<connection>.<tool>` and call it itself. The tool's inputs and class are pinned when the Workflow is activated, and a change to either stops it until it is activated again. It is not a named action such as `slack.post_message`, whose contract is reviewed in code.
_Avoid_: Generic action, custom action, raw tool call

**Recipient List**:
The people a Workflow contacts in one run, returned by the author's own query in an `agnes.recipients` step: each with a key, an email address or a phone number, and a name. A person approves the whole list once per run before anyone is contacted, and a send may address only someone on that approved list. It is not an Audience, which is who may read an Artifact.
_Avoid_: Mailing list, contact list, distribution list

**Workflow Template**:
A curated example Workflow shipped with Agnes, one of a small gallery grouped by department, that a person picks under New workflow and the designer agent adapts to their case. It is never saved or run as it is: its bindings and tables are placeholders, and what the designer saves is the person's own Workflow. It is not an Agent template, which copies an agent's behaviour.
_Avoid_: Blueprint, preset, recipe, workflow example (the designer's worked examples are something else)

**Workflow Version**:
One saved, immutable form of a Workflow's definition, identified by its digest. Saving a version never makes it run; only a Workflow Activation does.
_Avoid_: Revision, draft, release

**Workflow Binding**:
A named link in a Workflow's definition to something outside it that its steps use: an agent, a person or a role, a channel, a project, an issue, an Artifact, a collection, a web domain or a connection. Steps refer to it as `$bindings.<name>`, so changing the binding changes it for every step that uses it, and a destination of an action may only be a binding of a kind its contract allows. The diagram editor lists a workflow's bindings under **Used values** in its Workflow settings, each with how many steps use it.
_Avoid_: Variable, parameter, placeholder, input

**Workflow Activation**:
The owner's confirmation that one Workflow Version may run with their rights. It pins the version and everything it depends on, and it stops being valid when the authority behind it changes, so it is made again after a consent changes or the workflow is handed over.
_Avoid_: Publish, deploy, enable

**Activation Note**:
The reason the owner gives when activating a Workflow Version, including when returning to an earlier one. It is kept with that Workflow Activation and is visible to everyone who can open the Workflow.

**Workflow Run**:
One execution of an activated Workflow Version, started by hand, by a schedule or as a Nested Workflow. _(not built yet)_
_Avoid_: Job, execution, instance

**Run Starter**:
The person who started a Workflow Run: they pressed Run or submitted its Workflow Form, and a Nested Workflow's run keeps the Run Starter of the run above it. A run started by a schedule, a Webhook Trigger or an Event Start has none. A person step may ask the Run Starter, with a named person or role, or the owner, answering a run nobody started; the Run Starter never approves the run's actions unless they own the Workflow.
_Avoid_: Initiator (in user-facing text), requester, submitter (unless the run came from a form)

**Workflow Replay**:
A Test run of the active Workflow Version over an earlier run's input and event time. It copies what the earlier run received, simulates every write, does not touch the live record of events already seen, and links back to the run it replayed. Distinct from running a Workflow again from a step, which reuses saved step results.

**Workflow Rerun**:
A new live Workflow Run that finishes a failed one: it takes over the outputs of every step that succeeded there, without running or approving them again, and runs the rest, starting at the failed step. The owner or an active deputy starts it with "Run again from the failed step", once per failed run. Distinct from a Workflow Replay and from a Test Run from a step, which only simulate writes.
_Avoid_: Retry (a step's own attempts), resume, restart

**Workflow Step**:
One unit of a Workflow: an agent step, a call, a human step, a nested workflow or a dedupe, arranged by do, switch, fork and for. Distinct from a Report action.
_Avoid_: Task, node, stage

**Workflow Lane**:
One of the horizontal bands a Workflow's diagram is drawn in, grouping its steps by who or what kind of work does them: People (a manual start, person steps, person-only approvals), Agents (agent steps), Checks (switches, dedupe steps and agent or mixed approvals) and Actions (calls and nested workflows). A scheduled or webhook start and End sit between the lanes. It describes the drawing only; it never changes how a Workflow runs.
_Avoid_: Swimlane (in user-facing text), column, track

**Handoff**:
One step of a Workflow Run passing what it produced to the next step it leads to: who did each step, what changed hands and when. A run's page lists its Handoffs under the diagram, newest first, one for each time a step ran; it describes a run only and moves no ownership. Not a Handover (an unanswered Agent Question moving up the line) and not a Workflow Handover (the owner giving a Workflow to another person).
_Avoid_: Pass, transfer, hand-off

**Run Event**:
A signed message Agnes sends to the one HTTPS address a Workflow's owner has set, when a root run starts, opens a new wait for a person or finishes. It carries ids, states, times and counts, never workflow text, and may arrive more than once or late, so a receiver dedupes on its event id and orders by its sequence.
_Avoid_: Callback, notification, hook

**Webhook Trigger**:
A signed web address that starts a live run of a Workflow when another system calls it, after the owner arms it. The call's body becomes the run's input and is read as content, never as instructions; it can be repeated safely, and a call is limited per hour and by how many runs it may keep open.
_Avoid_: Inbound hook, callback URL

**Workflow Form**:
A form a Workflow declares as its trigger: a flat list of typed fields that the owner and the people named to submit it fill in to start a live run. Who may submit is fixed at activation, the answers become the run's input and are read as content, never as instructions, and a submitter sees a receipt of the run, not the run. Distinct from a Webhook Trigger, which another system calls.
_Avoid_: Intake form, request form, survey

**Event Start**:
A Workflow that starts by itself when something happens in another system; today a new Jira issue in one project of one Jira Cloud site, delivered through the Webhook Trigger the owner arms. The run's input is a short summary of the issue, read as content, never as instructions, and each issue starts one run at most.
_Avoid_: Jira trigger, listener, poller

**Rework Block**:
A part of a Workflow that starts again from its first step when an approval inside it is rejected, with the rejection reason handed to its steps, up to a declared number of repeats. Writes it already sent are not sent again. Distinct from a loop, which repeats by its own rule rather than by a rejection.
_Avoid_: Retry, redo, feedback loop

**Action Contract**:
The reviewed description of one outside action a call step may use: whether it reads or writes, whose credentials it uses, which fields choose its destination, what it accepts and returns, and how it may be retried. A call to anything without a contract is refused, and a changed contract is reported as drift.
_Avoid_: Connector, integration, tool schema

**Workflow Data Read**:
A call step that gives a Workflow Step Agnes's own data: one fixed query over catalog tables, or a search over one bound Collection. It runs with the Workflow's owner's access, the tables and the Collection are fixed at activation, and the result reaches a later step as its input. An agent step never calls it as a tool; it reads data itself only through its Agent Step Data.
_Avoid_: Data tool, data access step

**Agent Step Data**:
The registered tables and Collections an agent step of a Workflow names (`data` on the step, shown as Agnes data in the step panel), which its agent queries, searches and reads itself, as the Workflow's owner and only those. They are pinned at activation and acknowledged per destination like a Workflow Data Read. A run of the step may run at most its Queries (`budget.queries`, 20 when not set) and read at most its Rows (`budget.rows`, 5,000), both part of its Step Budget, and every query is kept in the run, shown as Data the agent read. Not in a Service Workflow yet.
_Avoid_: Data tools, table access, agent queries

**Web Domain**:
A host a Workflow may read public pages from, fixed as a `web_domain` binding (`example.com`; each host is listed on its own, there are no wildcards) and pinned when the Workflow is activated. A step names which of them it may use.
_Avoid_: Allowlist, whitelist, site

**Web Page Read**:
A call step (`web.fetch`) that reads up to five public pages from a Workflow's Web Domains, without sign-in or cookies, and hands their text and same-site links to an agent step as its input. Page text is untrusted, so every outside write in a Workflow that reads pages needs a person's approval. Distinct from a Workflow Data Read, which reads Agnes's own data, and from web search, which Agnes does not offer.
_Avoid_: Web search, scraping, crawler

**Step Network**:
The network every agent step of a Workflow runs in: it reaches Agnes and only the hosts the step lists in `profile.egress_allow`, through a proxy that exists for that one step and ends with it. A step with hosts can read their pages with the `web_fetch` tool, and trying another host fails the step; a step without hosts reaches no website. Distinct from a Web Page Read, a call step that reads pages written in the Workflow, and from the instance-wide sandbox egress mode of chat.
_Avoid_: Firewall, sandbox egress (alone), allowlist (alone)
**Workflow Phone Call**:
A call step in which an agent rings the number of a phone binding, after a person approved that exact call, asks one to five fixed questions and returns the outcome, a short summary and quotes from the written transcript. It opens by saying it is an AI assistant calling on behalf of the Workflow's owner, never rings a number twice for one step, and finishes the step only when its result is published. Distinct from a Voice Call, which a person places to an agent.
_Avoid_: Outbound call (alone), robocall, dial step

**Validation Check**:
The deterministic check of a Workflow definition before it is saved: its structure, references, destinations, approvals, loops, nesting and step profiles. Every problem comes back with a code and a place. Distinct from a rule inside a step that checks that step's output.
_Avoid_: Lint, preflight

**Readiness Check**:
The check, without a model, that everything an activated Workflow depends on exists and may be used: agents, connections, consents, channels and permissions. It must be green, and every disclosure acknowledged, before the owner can activate. Its `readiness_state` summarises the result as needs attention (a check blocks activation), ready to activate (nothing blocks it) or active and all performed checks pass (the checked version is the active one, its authority is current and every disclosure was acknowledged at activation).
_Avoid_: Health check, preflight

**Disclosure Acknowledgement**:
The owner's confirmation, when activating a Workflow, that data its steps read may reach one place it writes to (a Slack channel, an artifact, an email recipient). There is one per destination, listing by readable name every table, Collection, web page or other source whose data may land there, and it covers exactly those sources: a source added to that destination later needs a new one. It is recorded as one entry per source and destination, which a write checks before it runs. Shown as "Where data goes" in the activation dialog: one summary of the sources and of the places their data may reach, with who can open each place, and one confirmation that gives the acknowledgement for every destination at once.
_Avoid_: Disclosure pair (for what the owner ticks), consent

**Run Card**:
A card the agent shows in the web chat that offers to start one Workflow Run: the workflow's title, the active Workflow Version, its goal in one line, its form fields and its budget cap, with Run and Test run. The person's own click starts the run with their own rights; the agent never starts it. One card starts one live run, and it expires after a day. In Slack, Teams or Telegram the agent gives a link to the workflow's page instead.
_Avoid_: Run button, run approval, run proposal

**Test Run**:
A Workflow Run that reads for real and sends nothing: every write is simulated, and the run detail shows for each write step what it would have sent and where. It runs the active Workflow Version or any other saved Workflow Version; testing a version activates nothing and confirms none of its disclosures.
_Avoid_: Dry run, simulation

**Workflow Approval**:
A decision by a named person, or by an approver agent, on the exact content of one outside action; it is used once and expires. A timeout never counts as approval. It can only be approved or rejected, never edited: to change the content, reject it and fix the Workflow.
_Avoid_: Sign-off, confirmation

**Workflow Task**:
A question a human step of a Workflow asks one named person. Only that person answers it, in their own signed-in session, in the shape the step declares; the run goes on with the answer. After a Workflow Task Escalation a second person may answer it too, or instead. It expires if unanswered and is closed by a cancel or a handover. It is not a Workflow Approval, which decides one outside action, and not a Workflow Message, which asks for nothing.
_Avoid_: To-do, assignment, ticket. The web app calls it a question: "Questions for you".

**Workflow Task Escalation**:
The passing of an unanswered Workflow Task to a second person after the hours its step sets (`escalate`): the manager of whoever was asked, or a named person or role. It happens once, to one person, and never in a test run. In the mode `add` both people may answer and the first answer counts; in the mode `hand_over` only the second person may. It does not move the task's expiry. With nobody to pass it to, the task stays with the first person and the Workflow's owner is told.
_Avoid_: Reminder (nothing is repeated to the first person), reassignment, delegation, Workflow Handover (which changes the owner of a Workflow). Not the "agent or person" step of a Workflow Approval.

**Workflow Message**:
A text a human step of a Workflow sends one named person without asking for an answer (`answer: none`). The person gets it in their Inbox and reads it on a page of its own, which needs no access to the Workflow; the run goes on at once and later steps read nothing from it. It goes to the same person a Workflow Task of that step would go to, and a test run sends it to whoever started the test.
_Avoid_: Notification (the Inbox item that announces it), alert, announcement, task.

**Workflow Consent**:
Permission a person gives one Workflow to use their own connection for named operations and outputs, or to lend one of their own agents to run or approve named steps; lending also agrees that the agent's instructions are copied into the Workflow's runs. The person asked is told in their inbox and gives or withdraws it on a page that needs no access to the Workflow. It is visible on the Workflow, expires and can be revoked by the person who gave it, and it ends at a handover unless succession was allowed.
_Avoid_: Delegation, grant, impersonation

**Sender Consent**:
Permission a person gives one Workflow to send email in their name, tied to the exact recipients, the version of the email action and the data that can reach the email. It ends if any of them changes, and the person still approves each email's exact text.
_Avoid_: Impersonation, delegation

**Reply Mailbox**:
The technical mailbox of an instance where replies to workflow emails arrive. A workflow reads it, read-only, for the direct replies to one email it sent; a reply proves the sender's domain passed a check, not who the person is.
_Avoid_: Inbox, shared mailbox

**Workflow Deputy**:
A person the owner names, optionally until a date, to look after the Workflow's runs while the owner is away. A deputy never activates, never changes consents and never runs it under their own accounts; each thing a deputy does is recorded under their name and the owner is told.
_Avoid_: Delegate, substitute, backup owner

**Workflow Handover**:
The owner giving a Workflow to another person. It is paused, its authority moves on, approvals and tasks waiting are cancelled, consents that do not allow succession end and deputies are removed; the new owner activates it again.
_Avoid_: Transfer, reassignment

**Workflow Watcher**:
A person's agent that explains failures of the Workflows they own or look after, pauses a Workflow after repeated failures by a plain counter, and proposes fixes as new Workflow Versions; it never activates or approves anything.
_Avoid_: Monitor, supervisor

**Nested Workflow**:
An activated Workflow with the same owner that another Workflow runs as one of its steps, pinned by digest, to a depth of three and never in a loop.
_Avoid_: Sub-workflow, child flow

**Step Profile**:
The sandbox template and limits an agent step asks for. It can only narrow what the agent already has: omitted values are inherited, numbers take the smaller, hosts only shrink, and the template must be one an admin allows.
_Avoid_: Step sandbox, step config

**Step Budget**:
The most one agent step of a Workflow may spend, in USD (`budget.usd` on the step, shown as Budget for this step); 5 USD when it is not set. The step is bound by the smallest of its own budget, its agent's current Run Budget and the admin ceiling, and its whole bound must fit the Workflow's budget per run. A step that stops there fails with `step_budget_reached` ("It reached its budget."). A new step budget is a new Workflow Version and counts once it is activated.
_Avoid_: Step cap, step limit

**Outcome Unknown**:
The state of an outside action whose result Agnes cannot tell: the request may or may not have been accepted. Nothing is sent again by itself; a person or a reconciliation decides.
_Avoid_: Timeout, failed (these state something known)

**Not Sent**:
An attempt of a Workflow action that Agnes knows never left the instance, because the mail relay or the connection could not take it, and whose cause can pass. It is tried again after 1, 5 and 15 minutes, does not use up the step's attempts and does not count toward pausing the Workflow. Distinct from Outcome Unknown, where the action may have gone out, and from a person marking a send as not sent, which is final.
_Avoid_: Failed send, bounced

**Designer Agent**:
The agent that writes a Workflow from a conversation, a template or another process description, for a person to review. It never activates what it writes.
_Avoid_: Builder agent, workflow generator

## Usage

What a person's sessions consumed and what that is worth.

**Estimated Cost**:
The dollar value of usage, priced from Agnes's price table for each model. Recorded cost sums the prices stored with the model calls; partial cost covers only the usage measured so far and can grow after a run stops. It is an estimate, not a bill, and a subscription is not priced per token.
_Avoid_: Spend, bill, charge

**Unknown Cost**:
The cost of usage Agnes cannot price or has not yet measured. It is shown as unknown or unavailable, never as zero, and a total that includes it is marked incomplete (`cost_complete: false`).
_Avoid_: Free, zero-cost, unpriced estimate

**Daily AI Budget**:
What one person may spend on AI in a UTC day, in US dollars, across chat and the agent runs they start; once it is spent, their next message is refused until midnight UTC. It is one amount for everyone on the instance.
_Avoid_: Daily spend cap, quota, credit limit

**Extra Budget**:
An amount an admin adds to one person's Daily AI Budget for the rest of the current UTC day. It ends at midnight UTC, and giving it again the same day replaces the earlier amount. The API and audit log call it a top-up (`topup`).
_Avoid_: Grant, override, extra quota

**Connector Activity**:
The tool calls a person makes through a Claude connector, counted on the Adoption page. A call counts when it arrives from a public address or from a Claude web or desktop client; the in-product chat's own tool calls are not counted.
_Avoid_: Connector usage, MCP traffic

**Activity Center**:
The page at `/me/activity`, also reached as "Your activity" in the user menu: a person's own usage, plus the sections an instance adds to it, such as the leaderboard and Claude Enterprise (seat) usage. Admin pages grouped under the same name are separate pages.
_Avoid_: usage dashboard, stats page

**Claude Enterprise (seat)**:
Usage that people have on their seats in the organization's Claude Enterprise plan, as Anthropic reports it per UTC day, person and product. It is a source of its own, never added to usage Agnes measures from session telemetry.
_Avoid_: enterprise usage (without Claude), subscription usage, licence telemetry

**Other (leaderboard team)**:
The one row of the Activity center leaderboard's Teams panel that counts together the people of every team with fewer than 5 Agnes accounts, people in no team or not in the Directory included, leaving out anyone a listed team already counts. A group or Unit literally named Other is folded into it rather than listed on its own. It is left out while it holds fewer than 5 people, so no team total singles anyone out. It is a bucket of the leaderboard, not a group or a Unit.
_Avoid_: Small teams, the rest, miscellaneous

## Usage Reporting

What an instance reports about how it is used, when its operator turns reporting on.

**Product Event**:
One thing a person or an agent did in Agnes, kept as metadata: what, when, by whom (a hashed id and an e-mail domain), through which client, on what object, how long it took and whether it succeeded. Never the content of a message, document, comment or query.
_Avoid_: telemetry (that is how coding-agent sessions arrive), usage event (the session telemetry table), analytics event, beacon, tracking

**Active Person**:
A person who, in one ISO week, got at least one answer in chat, created or edited an artifact, had an agent run they started finish without error, worked with Agnes in a coding agent on their own computer, or called an Agnes MCP tool themselves. A schedule, a script, a service account or an agent acting on its own never makes anyone active.
_Avoid_: active user, DAU/WAU (as a definition), engaged user

**Instance (as reported)**:
The name an instance gives itself in every product event (`product_events.instance_slug`): the fleet slug, or the public host name when none is set. One instance belongs to one CRM account unless a domain map says otherwise.
_Avoid_: deployment, environment, tenant

**Instance Slug**:
The short machine name an instance carries outside its own pages (`instance.slug`): lower-case letters, digits and hyphens, starting with a letter. Vertex billing labels name the instance by it; set by an admin or the fleet's provisioning call.
_Avoid_: instance id (that is `instance.id`), instance name (that is the display name), tenant

**Usage Receiver**:
The HTTPS destination an operator configures for product events, such as a Keboola Stream source. The instance sends nothing to it until reporting is turned on.
_Avoid_: collector (that is the OTLP endpoint), sink (the outbox's own word)

**Ops Export**:
The once-a-day push of an instance's Ops Tables, as Storage rows tagged with the instance's name, to one Keboola Storage bucket an Operator chose. It runs under the `ops_export` switch. An admin who switches it off, or clears its Storage token, ends it for good: a provisioning call never turns it back on. It is also the transport for Product Events, with a setting of its own (`ops_export.include_product_events`, on by default, an explicit off is kept): while the Ops Export and Product Events are on and Product Events have no receiver endpoint, each run delivers the queued events to the table `agnes_event`. Those rows are not Ops Tables and the opt-in does not change what the Ops Tables hold.
_Avoid_: telemetry, beacon, phone-home, usage reporting (that is Product Events)

**Storage Project ID**:
The numeric id of the Keboola project that holds the Ops Export bucket (`ops_export.project_id`, `agnes admin ops-export setup --project-id`). It is required when the Storage token is a personal access token (`kbc_pat_...`), which is sent as a Bearer token together with this id, and unused for a bucket-scoped token. Fixed once the export is provisioned.
_Avoid_: Keboola project id, tenant id, project name

**Export Status**:
The last table of every Ops Export run: one row per table that run exported, with whether it went through, how many rows it sent and when it last succeeded. It lets the reader of the bucket tell a table with nothing new to send from one that failed, and never counts as a table of operating data.
_Avoid_: health check, heartbeat (that is the instance's own health report)

**MCP Client Name**:
The name and version an MCP client declares in its `initialize` request, kept per credential so the tool calls that follow can say which client made them; the HTTP User-Agent stands in when a client declares none.
_Avoid_: client identity (that is a coding-agent client's account id in session telemetry), user agent (one source of it, not the term)

## LLM

The model behind each server-side AI call, and how an admin chooses it.

**Model Call**:
One request to run an AI model. A conversation turn may contain several Model Calls. Providers and SDKs can retry a request internally; where those retries are not separately observable, its record represents the request and does not claim a count of network attempts.
_Avoid_: model turn (one turn can contain several calls)

**Model Call Intent**:
A durable record that a conversation authorized a Model Call before sending it. It remains evidence that accounting is expected even if the request fails or usage arrives late; it is not proof that the provider ran the call or charged for it.
_Avoid_: estimated spend (an intent has no observed cost), completed call (execution may not have started)

**Model Tier**:
One of three named steps, light, standard and heavy, that an admin points at a model; a call or a Model Route can name a tier in place of a model id, so one setting moves every use of that step. Haiku, sonnet and opus are the same three names.
_Avoid_: model policy, model mapping, tier policy

**Model Route**:
The choice of model for one kind of server-side AI call, named by its workload and optionally its purpose, and given as a Model Tier or a model id. It may carry a second, stronger model that a failed structured answer is rerun on once (its cascade), and fallbacks: models, tried in order, that a call moves to when the route's own model is unreachable, rate-limited, out of quota or failing at the provider. An automatically routed agent task can request a different Model Tier for its next call while continuing the same turn; the server decides the permitted model and an explicit agent model takes precedence.
_Avoid_: model policy, model mapping, tier policy

**Model Choice**:
The model a person holds one of their own web conversations to, picked from the models an admin allows; the conversation then runs on it as one fixed model until the person clears it. It is distinct from automatic model choice, where the instance moves a conversation between Model Tiers by itself, and it yields to a model an agent pins.
_Avoid_: model override, model switch, model preference, manual model

**Admin-set Price**:
The per-token price an admin gives a model the built-in price table does not know, so its calls are costed at that price instead of at the most expensive general model's. It never replaces a price the table already has.
_Avoid_: custom price, price override, price mapping

**Cost Preview**:
An estimate of what one kind of AI work would have cost on another model, from the tokens it actually used recently, each kind of token at the other model's rate. It is labelled an estimate, never a measurement.
_Avoid_: cost forecast, cost simulation, projection

**Main Provider**:
The instance's own AI provider (`ai.provider` with its address, project and key), which Agnes's own AI calls use: summaries, analysis and checks. A Model Route or Model Tier whose model no Named Provider lists runs here too. Chat uses it only when an admin chooses **Use the main provider** (`chat.llm.provider: main`, an Anthropic or Vertex main provider only): chat's Claude calls then go here with the same key or Google Cloud project. Otherwise they go to chat's own provider, with the chat key.
_Avoid_: default provider, primary provider

**Chat's Claude Provider**:
Where chat sends its Claude calls: chat's own Anthropic key, the server's workload identity, Google Cloud (Vertex AI), an LLM gateway, or the Main Provider when it is Anthropic or Vertex. On the Copilot chat engine chat can run without one when every model it picks by itself comes from a Named Provider; Claude models are then unavailable to chat.
_Avoid_: Claude credential, Anthropic provider

**Named Provider**:
An AI provider an admin adds by name next to the Main Provider, listing the models it serves; a Model Route or Model Tier that names one of those models runs there, with that provider's own key, and so do the conversations of an agent on the Copilot chat engine that pins one of them. An “Other compatible service” one can also be picked to serve the embedding model or the re-ranking model of search, and may then list no models. Saving one whose company or endpoint the instance does not already use is acknowledged as a new subprocessor for customer data.
_Avoid_: secondary provider, extra provider, provider profile

**LLM Gateway**:
An Anthropic-compatible endpoint the instance's owner runs, such as a LiteLLM proxy, that chat sends its model calls to instead of Anthropic or Vertex (`chat.llm.provider: gateway`), with the gateway's own key, or a Named Provider that also speaks the Anthropic format, with that provider's key. Saving one whose host the instance does not already use is acknowledged as a new subprocessor for customer data.
_Avoid_: dispatcher, chat proxy, LLM proxy

**Decision Model**:
A small self-hosted model that answers yes/no questions about a text with a probability, called over Kev's `/v1/systemone` API at the address the instance sets (`decision_model.url`). The Fast Path and session sensitivity can score with it instead of the embedding classifier or a Model Call; its calls cost no LLM spend.
_Avoid_: classifier model, Kev (the name of one such model), judge

## CLI

The `agnes` command-line tool an analyst runs on their own computer.

**CLI profile**:
A named pairing of an Agnes instance and a sign-in that the `agnes` command-line tool keeps side by side with others; `default` is the one a single-instance user already has. A workspace stays bound to the profile it was set up with.
_Avoid_: Context, connection, account, configuration, instance (as the name of the profile — an instance is the server)

**macOS app**:
The native Agnes app for a Mac. It works through the `agnes` command-line tool and keeps no sign-in of its own; the Apple Silicon and Intel downloads carry their own copy of that tool, so nothing else needs installing. Each instance hands out the build that ships with its own release, behind the `desktop_app_download` switch.
_Avoid_: Desktop client, Mac client, Agnes Desktop (as the user-facing name), installer

**iPhone app**:
The native Agnes app for an iPhone: chat with your agents. It signs in through the same browser approval as the `agnes` command-line tool and holds its own personal access token, which it can revoke itself.
_Avoid_: iOS client, mobile client, Agnes Mobile (as the user-facing name)

**Saved copy** (in the iPhone app):
An Artifact on a person's iPhone to read without a connection: **saved by you** when they saved it, with all its Pages (a Space that opens on its list: that list, its artifacts being saved copies of their own), or **recently read** when the app kept it by itself because they opened it on the web (their Recently opened list) or on this phone: the whole Artifact, or on mobile data only the Page they read. A recently read one is kept 14 days after that last opening and, once removed by the person, comes back only after a later opening; one saved by you stays. It carries the comments of its Pages to read; a comment the person sends without a connection waits on the phone and is posted by the app once it is open and online. It belongs to one Server and one person, is checked with the Server, locks when it could not be checked for 14 days and is removed on sign-out; it is never a second place to edit or share the Artifact.
_Avoid_: download, export, offline artifact, cached artifact

**Light version** (of the macOS app):
The macOS app download without its own copy of the `agnes` command-line tool, for a Mac where that tool is already installed; it uses the installed one. One download for Apple Silicon and Intel.
_Avoid_: Slim app, thin client, light edition (`lite` stays only as the `--lite` flag and the API variant id)

## Background Jobs

Work the server queues and runs later, outside a web request: data syncs, scheduled maintenance, background agent responses, document extraction.

**Worker lane**:
A named group of job kinds that a worker process runs with its own fixed number of slots, so one kind of work cannot hold up another: `heavy` (data syncs), `light` (scheduled maintenance), `agent` (background agent responses), `extraction` (document extraction). A worker runs the lanes its deployment selects.
_Avoid_: Queue (there is one job queue; lanes divide the workers that drain it), pool, channel

**Start Deadline**:
How long a queued agent run may wait to start, counted from when it was accepted. A run still waiting past it is not started at all and is recorded as failed (`start_deadline_passed`); waiting on a run that has already started does not count. An admin sets it per instance, and it can be turned off.
_Avoid_: TTL, queue timeout, expiry (nothing that already ran is stopped)

**Disk floor**:
The least free space the data disk must keep, as a size and as a share of the disk. A sync that would leave less than that is not started, so the disk is never filled by a sync.
_Avoid_: Disk quota (a quota limits what one user or table may use), low-disk threshold, watermark

**Waiting for disk**:
The state of a table whose sync was held back because the data disk is below the Disk floor. It is not a failure: the table keeps its last good data, retries on its own, and no single wait is longer than an admin allows.
_Avoid_: Disk full (the disk need not be full), disk error, blocked, paused

## Agnes Features

The in-product pages that explain what Agnes can do and what is new, written for business users and reached from the Help menu.

**Agnes features**:
The pages that explain what Agnes can do (an overview, one page per feature area and one article on how Agnes is built) and the timeline of what is new. Shipped with the product, read-only, and behind the `agnes_features` switch. It is not the user guide (`/documentation`) and not the formal changelog (`/whats-new`).
_Avoid_: Product pages, feature docs, help center, release notes

**Edition**:
One reviewed span of the what-is-new timeline: the dates it covers, the commit it was reviewed through and the entries in it. A period outside the edition is shown as not covered, never as empty.
_Avoid_: Release, version, issue

**Availability**:
Whether a capability can be used on this instance by the person looking: on, off and an admin can turn it on, off and the operator sets it, or not available on this instance because a prerequisite such as Postgres is missing. Separate from the capability's editorial status (Available, Admin turns on, Experimental).
_Avoid_: Status (that word is the editorial label), enabled, entitlement

## Computers

A person's own persistent machine that their agents work in.

**Computer**:
A person's own persistent machine their agents work in, with its own files, browser and Docker. A person's agents share one computer by default, **My computer**, created the first time one of them needs it; an agent gets a computer of its own only when its owner asks for one, within the number of computers an admin lets a person have (one by default). Its states are **Asleep** (hibernated, or no machine yet; **Start** wakes it), **Starting**, **Running** and **Failed**. Its kind is **Full machine** (a virtual machine with its own kernel) or **Lightweight** (a system container). **Reset keeps your files and logins**: the machine is rebuilt from the current image and the home folder stays. **Remove** deletes the computer and its files.
_Avoid_: Desk, sandbox, VM (as the user-facing name), Hibernated (the API's word for Asleep), Delete (for Remove)

**Take control**:
The owner of a Computer taking over its screen; while they hold it, their agents' browser waits. **Hand back** ends it and lets the agent that asked carry on. An agent asks for it with a **hand request**, which reaches the owner's Inbox and phone.
_Avoid_: Hold (the API's word), take over (for the button), handover, lock

**Allowed sites**:
The sites a Computer's browser may open, set by the computer's owner; an empty list means any site. They limit the browser only, not the agent's other tools or Docker inside the computer.
_Avoid_: Allowlist, allowed origins (the stored form), whitelist

**Saved login**:
A username and password the owner of a Computer saves for a site on it. Agents on that Computer ask for it to be filled into a page and never see the password; the owner sees the site, label and username, never the password again. It is filled only into a page of its own site that the Computer's allowed sites cover.
_Avoid_: Credential (that word is an agent's own tokens and keys), vault entry, account

**Login store**:
The cookies and local storage of the sites the owner of a Computer signed in to on their own screen, kept in the vault and captured when the owner hands the Computer back. Each agent's browser on that Computer starts with them, so an agent does not sign in again. The owner sees only the list of sites and can clear it; no one reads a value.
_Avoid_: Cookie jar, session store, saved logins (those are a username and password the owner saves for a site)

**Screen**:
The desktop of a Computer as the owner watches it. With screens for each agent on, the owner has a screen of their own and every agent with a browser open has one too; the Computer's page picks which to watch, and Take control holds only the owner's.
_Avoid_: Display (the technical word inside the Computer), monitor

**Teach a task**:
The owner of a Computer records a task in its browser while holding the screen, and Agnes saves it as a private draft skill in their Library. The steps (pages opened, clicks, typed text, never a password or a screenshot) and the sites and sign-ins the task needs travel with the skill; the owner tests it in the Computer and publishes it like any skill.
_Avoid_: Macro, recording (the saved steps before they become a skill), record and replay

## Support Mirror

An instance can mirror its issue reports to an external support tracker, which pushes each ticket's status and public replies back, or, for an instance it cannot reach, hands them over when the instance pulls.

**Follow-up Ticket**:
The ticket an issue report moves to when someone replies after support closed its ticket for good. The same report keeps its number and thread; the closed ticket stays linked to the new one, and the report shows the keys it moved through ("follows AGNES-17"). A ticket that is only resolved, not closed, takes the reply itself.
_Avoid_: Reopened ticket (the closed ticket stays closed), new report (the report is the same), rebind (the contract operation's name, not a word for users)

**Support Pull**:
How an instance the support tracker cannot reach gets its tickets' changes: it asks the tracker for them every few minutes with its own outbound credentials, and applies them exactly as a push. The alternative to the tracker pushing them, which stays the default.
_Avoid_: Pull alone (`agnes pull` syncs data), poll (the mechanism, not the mode), sync (the outbound retry job is support-sync)

**Ignored Change**:
A change the support tracker pushes that the issue report accepts and applies nothing of, because the report will not take that ticket: the report is linked to a different ticket, or it was resolved here before any ticket was linked to it. The push still succeeds, and the tracker is told which changes were ignored and why, so a person can act; sending the same change again changes nothing.
_Avoid_: Stale change (a stale change is merely older than what the report holds), skipped change, rejected change (a rejected change failed validation)

**Issue Connector**:
A program an admin registers to carry issue reports between this instance and a chat or ticketing tool, such as a help channel. Each one is its own service account with one token that reaches only the connector API.
_Avoid_: Connector alone (that is a data source), bot, integration, bridge

**External reporter**:
Someone who filed a report through an Issue Connector without matching a user of this instance. The report is filed under the connector's service account with no email, and staff see the name the connector sent.
_Avoid_: Outside reporter, unmatched poster, guest

**Connector thread**:
The conversation in a chat or ticketing tool that an Issue Connector links to one report, named by the connector's own `thread_ref`. The report was filed from it, or the connector opened it when asked by a thread request for a report filed in Agnes.
_Avoid_: Thread on its own (a Channel Thread is the lasting conversation inside a Chat Channel), channel, ticket

**Issue Connector feed**:
The ordered events an Issue Connector reads about the reports linked to its connector threads: new comments, status changes, responder changes and thread requests. The connector acks each event it posted, with the id of the message it posted; an expired cursor means it catches up from its links (a resync).
_Avoid_: Webhook, stream, notifications (those are a person's)

**Answer-first connector**:
The one Issue Connector on an instance that answers each triaged report before it is routed to its responder.
_Avoid_: Bot, auto-reply connector, deflection

**Answer hold**:
The time between triage choosing a report's responder and the report being routed, while the answer-first connector answers and, after a solved answer, while the report waits on its reporter. A held report gets no Needs you item, is not sent to the support tracker, and its responder change does not reach the connector feed until the hold ends.
_Avoid_: Parked, deflection, pending (unqualified)

**Parked report**:
A report whose send to the support tracker failed (`external_error` is set). Staff see the Parked mark on its row, and Admin › Issue reports and Assigned to my teams filter by it (`parked=true`). Not an Answer hold.
_Avoid_: Failed (unqualified), stuck, held

**Ask for a person**:
The reporter's or a participant's request to send a held report to its responder at once; `escalate` in the API, the CLI and the MCP tool, the same word as the automated answer's verdict that passes a report on.
_Avoid_: Escalate (in the web label), hand off, talk to a human

**Automated answer**:
The answer-first connector's one answer to a held report, stored as a staff comment named after the connector and marked automated, with a verdict: solved (the report waits on its reporter) or escalate (the report is routed).
_Avoid_: Bot answer, auto-reply, deflection

**Follow-up answer**:
A later answer from the answer-first connector to a report it already answered with a body, stored like the automated answer and marked automated; it carries no verdict.
_Avoid_: Second answer, re-answer, bot reply

## Issue Triage

Who answers each issue report, decided when it is filed.

**Issue Responder**:
Who answers a given kind of issue report: one of the instance's groups, or the support tracker. Each report has one responder at a time once triage has run.
_Avoid_: Assignee (that is a person, a responder is a group or the tracker), owner, queue

**Rubric**:
The instance's list of issue responders, each with a description of what it takes, together with the coordinators group behind the default responder and, optionally, a description of what the coordinators take on purpose. While a rubric is on, new reports wait for triage before anything is sent to the support tracker.
_Avoid_: Routing rules, triage config

**Default Responder**:
The responder that takes every issue report nobody else does: when triage is unsure or fails, when the chosen responder's group is gone, when the reporter is the only member of the chosen group, or when the report is withheld from outside services; also the kinds of report the rubric's coordinators description names. Staffed by the coordinators group, or by the `Admin` group when none is named.
_Avoid_: Fallback queue, catch-all

**Released Key**:
A support tracker key an issue report has let go of, when support declined the report or a coordinator or an admin withdrew it. The report keeps the key in its history, ignores every later push for that key and sends nothing more to it; it is not filed with support again while the key stays released. A decline sends the report to the default responder; a withdraw, to the responder they picked. A relink lifts the release.
_Avoid_: Unlinked key (an unlink lets the next push link it again), closed ticket

**Responder Queue**:
The issue reports currently assigned to the responders a person answers for, shown on My reports as "Assigned to my teams". A person answers for a responder by being in the group it names, or in the coordinators group for the default responder.
_Avoid_: Team inbox, assigned list, my queue

**Reassign**:
Moving an issue report from its responder to another one of the rubric, with a reason, by a person who answers for it or an admin. Recorded in the report's responder history, which only its responders and admins see.
_Avoid_: Transfer, forward, route (routing is what triage does)

**Responder History**:
The ordered record of an issue report's responders: each triage, reassign, decline, withdraw and relink, each resolve and reopen, here or in the support tracker, and each move to waiting on reporter and back, with who and when. Only the report's responders and admins see it; admins also read it across reports, per responder, over a period on the Issue triage page.
_Avoid_: Audit trail (that is the instance-wide audit log), timeline, activity

**Participant**:
A user of this instance who takes part in an issue report besides its reporter: they see it as the reporter does, reply on it and get its notifications, but do not resolve or reassign it.
_Avoid_: Watcher, follower (a participant also replies), collaborator, CC, member (a member belongs to a group)

**Duplicate**:
An issue report a responder of it, or an admin, marked as the same problem as another report, its original. The duplicate is resolved and reads "Tracked in #N" to its reporter, takes no more replies, and its reporter and participants join the original as participants; one the support tracker holds is withdrawn from it. Shown in both reports' responder history.
_Avoid_: Merge (the two reports stay separate; only people move), close as duplicate, link

**Waiting on Reporter**:
An open issue report whose next step is the reporter's answer (the API status `awaiting_customer`). The support tracker sets it for a report it holds; for any other report a responder of it, or an admin, marks it and takes it back. The reporter sees **Waiting for your reply**, on the report and in a notification, and everyone else (staff, and people the report is shared with) sees **Waiting on reporter**. A reply from the reporter or a participant on a report the support tracker does not hold sets it back to open. Shown in the report's responder history.
_Avoid_: Pending customer, on hold, snoozed, "Support is waiting for you" (staff inside the instance ask too)

**Triage Health**:
The admin view of issue triage: each responder's open reports and how long the oldest has waited, the reports still waiting for triage, and how often triage was unsure or failed over the last 7 days.
_Avoid_: Triage dashboard, triage stats

**Withdraw**:
A reassign that takes an issue report back from the support tracker, to a group or the coordinators, by a coordinator or an admin. The report's ticket key is released at once, support is told to close the ticket as withdrawn, and the report's link to the ticket is cleared when support answers. The first of a decline and a withdraw that the instance records wins; the other changes nothing.
_Avoid_: Recall, pull back, unlink (an unlink is an admin's repair of a wrong link and tells support nothing)

**Relink**:
A reassign that sends an issue report whose key is released, because support declined it or a coordinator withdrew it, to the support tracker again, by a responder of the report or an admin. The release is lifted at once, support is asked to take the report again, and the report is linked to the key support answers: the same ticket reopened, or a follow-up ticket. Nothing files the report as a new ticket meanwhile. Shown in the responder history as "Sent to support again".
_Avoid_: Re-file (a relink never files a second ticket for the report), rebind (the support tracker's operation a relink uses), send back
