"""Generate ADMIN_PASSWORD_HASH without storing the plaintext password."""
import base64, getpass, hashlib, secrets
password = getpass.getpass("New Doven owner password (minimum 16 characters): ")
if len(password) < 16:
    raise SystemExit("Password must be at least 16 characters")
salt = secrets.token_bytes(16)
rounds = 600_000
derived = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds)
value = "pbkdf2_sha256$%d$%s$%s" % (rounds, base64.urlsafe_b64encode(salt).decode(), base64.urlsafe_b64encode(derived).decode())
# Single quotes are required: Docker Compose expands "$name" in unquoted .env values and would corrupt the hash.
print("Paste this line into .env exactly as printed (including the single quotes):\n")
print("ADMIN_PASSWORD_HASH='%s'" % value)
