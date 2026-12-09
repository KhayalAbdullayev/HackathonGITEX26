---
inclusion: always
---

# Python and Strands conventions

## Python style

- Add type hints to all function parameters and return values.
- Add short comments that explain why a step exists. Do not restate what the code does.
- Keep code minimal and focused on the concept being demonstrated. Leave out extra error handling, configuration layers, abstractions, and features that were not requested.

## Agent tools

- Define every agent tool as a function with the Strands `@tool` decorator.
- Give each tool a clear docstring, because the model reads it to decide when to call the tool.
- Type-hint tool arguments and return values.
- Confirm the current decorator usage in the Strands documentation before writing it (see `documentation-first.md`).

Example shape:

```python
from strands import Agent, tool


@tool
def word_count(text: str) -> int:
    """Count the words in a piece of text."""
    # A simple split is enough to show the tool pattern
    return len(text.split())


agent = Agent(tools=[word_count])
```
