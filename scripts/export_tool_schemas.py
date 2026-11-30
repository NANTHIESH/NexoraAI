"""Write the agent's tool schemas (generated from the pydantic models) to docs/tool-schemas.json.

Run: python -m scripts.export_tool_schemas
"""

from __future__ import annotations

import json
from pathlib import Path

from nexora.agents.tool_schemas import json_schemas

OUT = Path(__file__).resolve().parents[1] / "docs" / "tool-schemas.json"


def main() -> None:
    schemas = json_schemas()
    OUT.write_text(json.dumps(schemas, indent=2) + "\n", encoding="utf-8")
    for s in schemas:
        print(f"{s['type']:5} {s['name']}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
