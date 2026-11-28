## What changed

<!-- One or two sentences. -->

## Checklist (see CLAUDE.md)

- [ ] Every new tool uses `@read_tool` and only reads data
- [ ] Every outside request has a timeout, uses GET, and keeps credentials out of URLs
- [ ] Error messages shown to the model contain no secrets, URLs or raw response bodies
- [ ] New behaviour has tests, including what happens on bad input and service errors
- [ ] No security test was weakened or deleted, and the sign-in files still match mcp-template-base
- [ ] Touches a security-sensitive file? Say which and why:
