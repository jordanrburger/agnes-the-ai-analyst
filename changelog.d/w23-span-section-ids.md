### Added
- **Text spans and composed blocks name the section they belong to.** `agnes artifact outline`, the
  `artifact_outline` tool and `GET /api/artifacts/{id}/versions/{n}/outline` add `section_id` to each span and
  block, the home section it falls in, to read on its own with the page section tools. It is filled only for
  callers who may read the source (Editors and agents with a content grant; Readers always get null) and only
  when the page's headings line up exactly with its section map; a composed block spanning two sections, and the
  generated title and Datasets sections, get none. Behind `artifact_content_and_design_separation` and
  `artifact_knowledge_spaces`.
