workspace "Agnes" "C4 model of Agnes and a map of its source: every source file belongs to exactly one element. Edit the DSL, then run python3 scripts/c4.py generate; scripts/dev/render_c4.sh renders the agnes-c4-* figures." {

    properties {
        "codeRoots" "src app cli connectors services web"
        "codeExclude" "**/tests/** **/*.test.ts **/*.test.tsx **/*.spec.ts **/*.stories.tsx web/gates/** web/.storybook/** web/playwright.config.ts web/src/test-setup.ts web/design-system-baseline.json"
    }

    !include model/model.dsl
    !include views/views.dsl

}
