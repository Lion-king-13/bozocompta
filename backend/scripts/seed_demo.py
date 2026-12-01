"""Crée les données de démo. Usage : python -m scripts.seed_demo"""

from app.core.database import SessionLocal
from app.seed import seed_demo


def main() -> None:
    with SessionLocal() as db:
        result = seed_demo(db)
    print("Organisation :", result["organization_id"], "(créée)" if result["created"] else "(déjà présente)")
    for name, uid in result["users"].items():
        print(f"  {name:<14} X-User-Id: {uid}")
    for country, eid in result.get("entities", {}).items():
        print(f"  Entité {country} : {eid}")


if __name__ == "__main__":
    main()
