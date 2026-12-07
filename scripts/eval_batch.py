"""批量跑 route-llm + assemble。用法：python scripts/eval_batch.py C002,C003"""
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")

for cid in sys.argv[1].split(","):
    cid = cid.strip()
    print("=" * 40, cid)
    for step, args in (
        ("route", ["scripts/tm.py", "route-llm", "--case", cid]),
        ("assemble", ["scripts/tm.py", "assemble", "--route", cid]),
    ):
        r = subprocess.run([PY] + args, cwd=ROOT, capture_output=True)
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        print(f"--- {step} rc={r.returncode} ---")
        if r.returncode != 0:
            print(err[-1500:])
        else:
            print(out[-1200:])
