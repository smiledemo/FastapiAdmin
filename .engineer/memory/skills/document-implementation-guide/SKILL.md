---
name: document-implementation-guide
description: Write implementation approach and solution details into a standalone MD document without modifying any source code
---

## Document Implementation Guide (No Code Changes)

When the user asks "how to implement/call/use X in file Y", create a standalone MD document that explains the approach without modifying any source code files.

### Steps

1. **Read the target source file** to understand the current code context (function signatures, class structure, existing imports, call chains)
2. **Identify the integration challenge** — e.g., async vs sync mismatch, missing dependencies, AuthSchema requirements, interface constraints
3. **Read related existing code** — find how similar patterns are already used elsewhere in the project (search for existing CRUD calls, auth usage, service layer patterns)
4. **Formulate solutions** — typically 2+ approaches with trade-offs (recommended vs alternative)
5. **Document detailed usage** — import paths, initialization, method signatures, query syntax, parameter formats
6. **Provide concrete completion suggestions** — specific code snippets showing what the target function should look like after integration
7. **Write the MD document** alongside the target file (e.g., `milvus_models_manager_crud_guide.md` next to `milvus.py`)
8. **Do NOT modify any .py or other source code files** — this is strictly a documentation-only task

### Document Structure

```markdown
# [Topic] Implementation Guide for [Target File]

## 1. Background & Core Problem
- Describe the current code situation and why the integration is non-trivial

## 2. Solutions
- Solution A (recommended): description, pros, cons, code snippet
- Solution B (alternative): description, pros, cons, code snippet

## 3. [Component] Detailed Usage
- Import path, initialization, method list with signatures
- Query syntax examples, parameter format conventions

## 4. Existing Usage Examples in Project
- Reference real code from other files that already use this pattern

## 5. Specific Suggestions for Target File
- Concrete code showing how to fill in the missing/gap parts
```

### Key Principles
- Never modify source code — only create documentation
- Reference real existing code patterns in the project for credibility
- Always address async/sync or auth-related challenges that are common in FastapiAdmin
- Include import paths and exact method signatures for accuracy