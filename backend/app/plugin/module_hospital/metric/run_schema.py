from pydantic import PositiveInt

from ..assessment.schema import Input
from .schema import Text


class RunReason(Input):
    reason: Text


class StartRun(RunReason):
    batch_id: PositiveInt


class BackcastRun(RunReason):
    version_id: PositiveInt | None = None
