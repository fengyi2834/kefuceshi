from pathlib import Path
import sys

from app import _lab_host, _lab_port, app


log_dir = Path(__file__).resolve().parent / "web_runs"
log_dir.mkdir(exist_ok=True)
sys.stdout = (log_dir / "server.out.log").open("a", encoding="utf-8", buffering=1)
sys.stderr = (log_dir / "server.err.log").open("a", encoding="utf-8", buffering=1)

app.run(host=_lab_host(), port=_lab_port(), debug=False)
