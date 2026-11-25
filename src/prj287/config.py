"""Single source of truth for paths and experimental objective weights."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"
FIXTURES_DIR = PROJECT_ROOT / "fixtures"
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
WEIGHTS_PATH = CONFIG_DIR / "objective_weights.json"


@dataclass(frozen=True)
class ObjectiveWeights:
    w_u: float
    w_l: float
    w_e: float
    w_d: float
    raw_config: Dict[str, Any]


def load_objective_weights(path: Path = WEIGHTS_PATH) -> ObjectiveWeights:
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    w = data["weights"]
    return ObjectiveWeights(
        w_u=float(w["w_u"]["value"]),
        w_l=float(w["w_l"]["value"]),
        w_e=float(w["w_e"]["value"]),
        w_d=float(w["w_d"]["value"]),
        raw_config=data,
    )
