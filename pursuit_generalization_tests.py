from pathlib import Path
from runpy import run_path
_file = str(Path(__file__).resolve().parent / "tests" / 'pursuit_generalization_tests.py')
if __name__ == "__main__":
    run_path(_file, run_name="__main__")
else:
    _results = run_path(_file, run_name=__name__)
    globals().update({k: v for k, v in _results.items() if not k.startswith("__")})
