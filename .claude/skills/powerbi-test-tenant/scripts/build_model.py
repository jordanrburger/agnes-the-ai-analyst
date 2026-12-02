import json
import os
from pathlib import Path

import spec

if __name__ == "__main__":
    home = Path(os.environ.get("PBI_HOME", Path.home() / ".local/share/agnes-powerbi" / os.environ["TENANT_ID"]))
    out_dir = home / "model"
    out_dir.mkdir(parents=True, exist_ok=True)
    for _, m in spec.models(spec.load()):
        out = out_dir / f"{m['name']}.bim"
        out.write_text(json.dumps(spec.model_bim(m), indent=2) + "\n")
        print(f"wrote {out}")
