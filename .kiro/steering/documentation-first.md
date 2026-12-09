---
inclusion: always
---

# Documentation first

This project uses the Strands Agents SDK and the AgentCore CLI. Both change quickly, so do not rely on prior knowledge of their APIs, CLI flags, or configuration formats.

Before writing or changing code, look up current documentation with the MCP tools:

- Strands Agents SDK: `strands-agents` MCP server (`search_docs`, `fetch_doc`).
- Amazon Bedrock AgentCore (runtime, memory, gateway, identity, policy, CLI): `bedrock-agentcore` MCP server (`search_agentcore_docs`, `fetch_agentcore_doc`, and the `get_*_guide` tools).
- Other AWS services and CLI commands: `aws-documentation` MCP server (`search_documentation`, `read_documentation`).

Rules:

- Search first, then write code that matches what the documentation says.
- If a lookup fails or returns nothing relevant, say so and ask before falling back to memory.
- When code depends on a specific API or flag, name the documentation page it came from in your reply.
