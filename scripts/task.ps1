param(
    [Parameter(Position = 0)]
    [ValidateSet("up", "up-obs", "down", "codegen", "seed", "demo", "test", "eval")]
    [string]$Task = "test",
    [string]$Scale = "small"
)

$ErrorActionPreference = "Stop"
$Py = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

switch ($Task) {
    "up" {
        docker compose up -d postgres redis doris-fe doris-be litellm
        & $Py scripts/bootstrap_doris.py
    }
    "up-obs" {
        docker compose --profile observability up -d
    }
    "down" {
        docker compose --profile observability down
    }
    "codegen" {
        & $Py scripts/codegen_models.py
    }
    "seed" {
        & $Py -m datagen.generate --scale $Scale
        & $Py -m datagen.load --scale $Scale
    }
    "demo" {
        & $Py -m agent.demo --scale $Scale
    }
    "test" {
        & $Py -m pytest
    }
    "eval" {
        & $Py -m eval.runner --scale $Scale
    }
}
