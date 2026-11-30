### Fixed
- **The workflow designer no longer proposes a role the editor refuses, and puts a person's approval on the write itself.** A role binding is only `lead:<unit>`, `manager:<email>` or `responsible:<topic>`; a job title such as CFO becomes a person binding or a question, and a proposal with an invalid role is skipped with that reason. When a person must OK what gets published, the approval sits on the write step, so they see the exact content; a person step stays only for a decision that changes the path. TEAG-2881.
- **A used value can change between Person and Role** from **Change…**, keeping its name so steps that use it keep working.
- **A problem in a used value names it.** The save block now reads "Used values › Cfo: fill in a person." and says it is in the workflow settings under Used values, instead of "Fill this in."
- **New workflow titles come from the name you give or a short summary**, not the whole text; the workflow name follows it.
- **After you answer a person step or decide an approval**, the run, the Runs list and the waiting count refresh at once. A person step's question is shown as Markdown.
- **While you edit an unsaved copy**, the readiness notes about the saved version ("no steps yet", "no dollar cap") are no longer shown at the top of the page.
