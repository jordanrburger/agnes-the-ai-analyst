def marketplace_id_hint(search: str) -> str:
    return (
        f"No marketplace item you can see has this id. Use the id {search} returns as is "
        "(curated-<marketplace_id>/<plugin> or flea-<uuid>), or <marketplace_id>/<plugin> for a Curated plugin "
        "and <uuid> for a Store item."
    )
