import re
from uuid import UUID, uuid5

from scout.corpus.ids import DEMO_NAMESPACE

QUESTION_ID_RE = re.compile(r"q-?[0-9]{1,6}")
SPAN_ID_RE = re.compile(r"s-?[0-9]{1,6}")
EVALUATION_NAMESPACE = uuid5(DEMO_NAMESPACE, "scout:eval:v1")
EVALUATION_OWNER_ID = uuid5(DEMO_NAMESPACE, "scout:eval:v1:owner")
EVALUATION_WORKSPACE_ID = uuid5(DEMO_NAMESPACE, "scout:eval:v1:workspace")
EVALUATION_WORKSPACE_TITLE = "Scout evaluation workspace"
EVALUATION_TEMPLATE = "custom"


def evaluation_source_id(slug: str) -> UUID:
    return uuid5(EVALUATION_NAMESPACE, f"source:{slug}")


def evaluation_version_id(slug: str, revision: int) -> UUID:
    return uuid5(EVALUATION_NAMESPACE, f"version:{slug}:v{revision}")
