"""Set or change the Closet login password. Run in a real terminal."""
import getpass
import json
import os
import secrets
import sys
from pathlib import Path

from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent.parent
instance = Path(os.environ.get("CLOSET_INSTANCE", BASE_DIR / "instance"))
path = instance / "secrets.json"

pw = getpass.getpass("New Closet password (12+ characters): ")
if len(pw) < 12:
    sys.exit("Too short; use at least 12 characters.")
if getpass.getpass("Repeat it: ") != pw:
    sys.exit("Passwords didn't match.")

data = json.loads(path.read_text()) if path.exists() else {}
data.setdefault("SECRET_KEY", secrets.token_hex(32))
data["PASSWORD_HASH"] = generate_password_hash(pw, method="scrypt")

instance.mkdir(mode=0o700, parents=True, exist_ok=True)
os.chmod(instance, 0o700)
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(data, f, indent=2)
os.chmod(path, 0o600)
print(f"Saved to {path}. Restart the app if it's running.")
