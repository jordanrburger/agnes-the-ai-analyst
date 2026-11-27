FOLDER_ORIGIN = "created_folder"


def collection_is_file(col: dict, file_count: int) -> bool:
    return file_count == 1 and col.get("origin") != FOLDER_ORIGIN


def library_origin(col: dict) -> str:
    origin = col.get("origin") or "uploaded"
    return "uploaded" if origin == FOLDER_ORIGIN else origin
