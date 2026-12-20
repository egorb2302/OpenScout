from uuid import UUID, uuid5

DEMO_NAMESPACE = UUID("6f1c7ce2-7f0e-5c1a-9d0e-5c0a7f1c0de1")
LOCAL_OWNER_ID = UUID("b3f0a1c2-4d5e-4f60-8a7b-9c0d1e2f3a4b")
DEMO_WORKSPACE_ID = uuid5(DEMO_NAMESPACE, "scout:demo:v1:workspace:demo")
DEMO_WORKSPACE_TITLE = "Demo workspace"


def source_id_for(slug: str) -> UUID:
    return uuid5(DEMO_NAMESPACE, f"scout:demo:v1:{slug}")


def version_id_for(slug: str, revision: int) -> UUID:
    return uuid5(DEMO_NAMESPACE, f"scout:demo:v1:{slug}:v{revision}")
