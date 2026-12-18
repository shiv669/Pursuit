from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from pursuit import api_lambda_handler as _implementation
sys.modules[__name__] = _implementation
