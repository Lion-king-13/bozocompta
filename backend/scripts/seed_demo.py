"""Crée le jeu de démonstration (le même que la démo du frontend). Usage : python -m scripts.seed_demo"""

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.seed import demo_accounts, seed_demo


def main() -> None:
    with SessionLocal() as db:
        result = seed_demo(db)
    print("Organisation :", result["organization_id"], "(créée)" if result["created"] else "(déjà présente)")
    print(f"Comptes de démo (mot de passe : {get_settings().demo_password!r}) :")
    for email, role, name in demo_accounts():
        print(f"  {role:<8} {name:<16} {email}")


if __name__ == "__main__":
    main()
