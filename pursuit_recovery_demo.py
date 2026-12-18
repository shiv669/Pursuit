from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from benchmarks.pursuit_recovery_demo import *
if __name__ == "__main__":
    from runpy import run_path
    run_path(str(Path(__file__).resolve().parent / "benchmarks" / "pursuit_recovery_demo.py"), run_name="__main__")
