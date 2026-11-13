---
title: "Admin guide: link a dataset to its table"
summary: What to do when a semantic model's dataset is not linked to a registered table, and how to link it.
section: For admins
order: 41
audience: admin
requires: semantic_dataset_links
---

A semantic model describes datasets, and each dataset should point at a table registered in {{ brand }}. That link tells the agent where the data lives, binds the model's metrics to the table and puts the table's column descriptions in the right place. {{ brand }} makes the link on its own when a dataset's source is a table's id or name, or reads as `DATABASE.SCHEMA.TABLE` and matches a registered table's schema and name.

A model imported from a BI tool often does neither: it names the BI tool's own tables in the source, so nothing matches. Those datasets show as **Unmapped**.

## Find unmapped datasets

- On a model's page, the Datasets tab has a **Table** column. An unmapped dataset says why: it names no source, its source is not `DATABASE.SCHEMA.TABLE`, no registered table matches, or the table it was linked to is no longer registered.
- The semantic layer health report lists every unmapped dataset on the instance, and links that point at a dataset a model no longer has.
- The agent sees the same: a dataset with no table is marked as unknown, and the agent does not guess where its data lives.

## Link a dataset

1. Register the table first if it is not registered yet, in **Admin → Tables**. A dataset can only be linked to a registered table.
2. Open the model, go to the Datasets tab and choose **Link table** on the dataset.
3. Pick the table.

The link takes effect at once. The model's metrics bind to the table, its column descriptions are stored for that table, and the table counts as covered by a model.

**Remove link** on a linked dataset returns it to the automatic match, or to unmapped when nothing matches.

From the command line, `agnes admin semantic link list <model-id>`, `agnes admin semantic link set <model-id> <dataset> <table-id>`, `agnes admin semantic link clear <model-id> <dataset>` and `agnes admin semantic link unmapped` do the same.

## Good to know

- A link is kept apart from the model's document. A sync from the source never changes or removes it, and you can link a dataset of a model the source owns without detaching it.
- If the source renames or removes a dataset, its link stays on record and shows in the health report until you link the new name or remove the link.
- Links need the Postgres app-state backend.
- A link is found by the dataset's name without regard to letter case, so two datasets of one model whose names differ only in capitals share one link.
- Deleting a model deletes its links.
