"""Generate Pydantic v2 models from contracts/*.schema.json."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS_DIR = ROOT / "contracts"
OUT_DIR = ROOT / "harness" / "src" / "autoeda_harness" / "models"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # Generate all schemas together so cross-$ref imports resolve cleanly.
    cmd = [
        sys.executable,
        "-m",
        "datamodel_code_generator",
        "--input",
        str(CONTRACTS_DIR),
        "--input-file-type",
        "jsonschema",
        "--output",
        str(OUT_DIR),
        "--output-model-type",
        "pydantic_v2.BaseModel",
        "--target-python-version",
        "3.10",
        "--use-standard-collections",
        "--use-union-operator",
        "--use-schema-description",
        "--field-constraints",
        "--collapse-root-models",
    ]
    print("[codegen]", " ".join(cmd))
    subprocess.run(cmd, check=True)
    print(f"[codegen] models written to {OUT_DIR}")


if __name__ == "__main__":
    main()
