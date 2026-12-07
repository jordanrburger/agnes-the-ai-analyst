from src.duckdb_sql_lexer import duckdb_lex
from src.googlesql_lexer import googlesql_hidden_spans


def googlesql_reading_agrees(sql: str) -> bool:
    duckdb_hidden = [(span.start, span.end) for span in duckdb_lex(sql).spans if span.kind != "identifier"]
    if not duckdb_hidden:
        return True
    google_hidden = googlesql_hidden_spans(sql)
    g = 0
    for start, end in duckdb_hidden:
        while g < len(google_hidden) and google_hidden[g][1] <= start:
            g += 1
        if g == len(google_hidden) or google_hidden[g][0] > start or google_hidden[g][1] < end:
            return False
    return True
