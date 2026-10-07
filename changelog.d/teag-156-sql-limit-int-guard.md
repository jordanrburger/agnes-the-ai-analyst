### Internal

- Cast every SQL `LIMIT` interpolation to `int` and add an AST guard against unsafe `LIMIT` and `OFFSET` f-string interpolations.
