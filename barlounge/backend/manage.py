"""Admin helpers.   python manage.py demo-staff    -> creates one account per role with random passwords"""
import sys

from app import create_app, db, security
from app.config import INSTANCE, STAFF_ROLES

app = create_app()


def demo_staff():
    lines = []
    with app.app_context():
        for role in STAFF_ROLES:
            email = f"{role}@velvet.test"
            if db.one("SELECT 1 FROM users WHERE email=?", (email,)):
                continue
            pw = security.temp_password()
            db.run("INSERT INTO users(email,name,role,pw_hash) VALUES(?,?,?,?)", (email, f"Demo {role.title()}", role, security.hash_pw(pw)))
            lines.append(f"{role:12} {email:28} {pw}")
    out = INSTANCE / "demo_credentials.txt"
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines) or "Demo staff already exist.")
    print(f"\nSaved to {out}. Delete that file and these accounts before going live.")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "demo-staff":
        demo_staff()
    else:
        print(__doc__)
