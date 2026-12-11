# Copilot demo dependencies

Use npm and commit only `package-lock.json`. From the repository root:

```sh
npm --prefix copilot-demo ci
npm --prefix copilot-demo audit --audit-level=moderate
```

When changing dependencies, update `package.json` and `package-lock.json` together
with npm. Do not generate a pnpm, Yarn, or Bun lockfile in this directory.
