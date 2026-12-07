"""用完整 brief 跑 route+assemble，输出带 f 后缀。用法：python scripts/eval_full.py C001,C002"""
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")

for cid in sys.argv[1].split(","):
    cid = cid.strip()
    brief = ROOT / f"data/cases/_full/{cid}.brief.txt"
    print("=" * 30, cid, f"({len(brief.read_text(encoding='utf-8'))} 字)")
    r = subprocess.run([PY, "scripts/tm.py", "route-llm", "--case", cid,
                        "--brief", str(brief), "--out", f"{cid}f"],
                       cwd=ROOT, capture_output=True)
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0:
        print("route 失败:", r.stderr.decode("utf-8", "replace")[-800:])
        continue
    print("\n".join(l for l in out.splitlines() if l.startswith("[")))
    a = subprocess.run([PY, "scripts/tm.py", "assemble", "--route", f"{cid}f"],
                       cwd=ROOT, capture_output=True)
    print("assemble rc =", a.returncode)
