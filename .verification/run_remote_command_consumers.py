"""Run native checking and cold reader once, retaining both exits."""
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parent
with (root / 'remote-command-final.log').open('w') as log:
    result = subprocess.run((sys.executable, str(root / 'remote_command_application.py')),
                            stdout=log, stderr=subprocess.STDOUT, timeout=120)
(root / 'remote-command-final.exit').write_text(str(result.returncode))
if result.returncode:
    raise SystemExit(result.returncode)
text = (root / 'remote-command-final.log').read_text()
record = json.loads(text[text.index('{'):])
with (root / 'remote-command-reader.log').open('w') as log:
    reader = subprocess.run((sys.executable, str(root / 'remote_command_reader.py'),
                             str(Path(record['root']) / 'scope.json')),
                            stdout=log, stderr=subprocess.STDOUT, timeout=60)
(root / 'remote-command-reader.exit').write_text(str(reader.returncode))
raise SystemExit(reader.returncode)
