from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from pursuit.local_server import *
if __name__ == "__main__":
    main()
