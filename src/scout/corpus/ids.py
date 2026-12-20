from uuid import UUID, uuid5

DEMO_NAMESPACE = UUID("6f1c7ce2-7f0e-5c1a-9d0e-5c0a7f1c0de1")


def source_id_for(slug: str) -> UUID:
    return uuid5(DEMO_NAMESPACE, f"scout:demo:v1:{slug}")


def version_id_for(slug: str, revision: int) -> UUID:
    return uuid5(DEMO_NAMESPACE, f"scout:demo:v1:{slug}:v{revision}")
