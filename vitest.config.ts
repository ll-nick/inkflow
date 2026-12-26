import { defineConfig } from "vitest/config";

export default defineConfig({
    test: {
        // Git worktrees below the project root carry their own copy of every test.
        dir: "src/ts",
    },
});
