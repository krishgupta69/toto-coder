"""What the coordinator and workers send each other: each message is one of these, as JSON."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from toto.graph import SPECIALISTS, Check, Task
from toto.hardware import Gpu
from toto.sandbox import CheckResult
from toto.worker import JobInput, JobResult

Role = Literal["coder", "test-runner"]
ROLES: tuple[Role, ...] = ("coder", "test-runner")
NAME = r"^[\w .-]{1,40}$"  # a device name: printable in a terminal table, no control characters
CODE = r"^\d{6}$"
ID = r"^[a-z]-[0-9a-f]{12}$"


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PairRequest(_Message):
    """A new device asking to join, with the code shown on the coordinator's screen."""

    code: str = Field(pattern=CODE)
    name: str = Field(pattern=NAME)


class PairReply(_Message):
    """The device's id and key. The key is shared by these two only and never sent again."""

    device_id: str = Field(pattern=ID)
    key: str = Field(pattern=r"^[0-9a-f]{64}$")
    coordinator_id: str = Field(pattern=ID)
    coordinator_name: str = Field(pattern=NAME)
    time: float  # the coordinator's clock, so the device can allow for a difference


class ModelSummary(_Message):
    name: str = Field(max_length=200)
    context: int = Field(ge=0)


class Registration(_Message):
    """What a device can do. Sent after pairing and whenever the worker starts."""

    name: str = Field(pattern=NAME)
    os: str = Field(max_length=100)
    cpu_cores: int = Field(ge=1)
    ram_gb: float = Field(ge=0)
    gpus: list[Gpu] = Field(max_length=16)
    roles: list[Role] = Field(min_length=1, max_length=len(ROLES))
    specialists: list[str] = Field(default=[], max_length=len(SPECIALISTS))  # empty: any
    model: ModelSummary | None = None
    sandbox: Literal["docker", "local"] | None = None
    slots: int = Field(default=1, ge=1, le=8)
    toto_version: str = Field(max_length=40)


class Settings(_Message):
    """The coordinator's timing, sent back on registration."""

    heartbeat_s: float
    lease_timeout_s: float


class CodeJob(_Message):
    """Write the change for one job."""

    kind: Literal["code"] = "code"
    task: Task
    request: str
    files: dict[str, str | None]
    earlier: list[str] = []
    feedback: str = ""
    attempt: int = Field(default=1, ge=1)
    context: str = ""
    profile: bool = False  # use the specialist's profile, which every worker has
    review: str = ""
    past_mistakes: list[str] = Field(default=[], max_length=3)

    def to_input(self) -> JobInput:
        """The job as the worker module takes it."""
        return JobInput(
            self.task,
            self.request,
            self.files,
            self.earlier,
            self.feedback,
            self.attempt,
            profile=self.profile,
            review=self.review,
            past_mistakes=tuple(self.past_mistakes),
        )


class CheckJob(_Message):
    """Run a job's check on a copy of the project, sent as a gzipped tar archive in base64."""

    kind: Literal["check"] = "check"
    check: Check
    files: list[str]
    archive: str


Job = Annotated[CodeJob | CheckJob, Field(discriminator="kind")]


class LeaseRequest(_Message):
    wait_s: float = Field(default=20, ge=0, le=25)


class Lease(_Message):
    """A job, lent to one device until it answers or stops sending heartbeats."""

    lease_id: str = Field(pattern=r"^L-[0-9a-f]{16}$")
    job: Job
    lease_timeout_s: float


class CodeDone(_Message):
    kind: Literal["code"] = "code"
    result: JobResult


class CheckDone(_Message):
    kind: Literal["check"] = "check"
    result: CheckResult


class ResultPost(_Message):
    """A finished job, or `error` when the device couldn't do it (its model or sandbox failed)."""

    lease_id: str = Field(pattern=r"^L-[0-9a-f]{16}$")
    done: Annotated[CodeDone | CheckDone, Field(discriminator="kind")] | None = None
    error: str | None = Field(default=None, max_length=2000)


class Accepted(_Message):
    accepted: bool


class Heartbeat(_Message):
    """Sent every few seconds. Lists the leases the device is still working on."""

    lease_ids: list[str] = Field(default=[], max_length=16)


class HeartbeatReply(_Message):
    drop: list[str]  # leases the coordinator took back: stop working on them


class DeviceView(_Message):
    """One line of `toto devices`."""

    id: str
    name: str
    address: str
    roles: list[Role]
    model: str
    status: Literal["idle", "working", "resting", "lost", "not registered", "offline"]
    jobs: list[str]
    last_seen_s: float | None


class ModelOffer(_Message):
    """How to get one of the coordinator's models: a file it serves, or an Ollama model to pull."""

    name: str
    backend: Literal["ollama", "gguf"]
    model: str = ""  # Ollama's name for it
    repo: str = ""  # where a GGUF file is on Hugging Face, if the coordinator hasn't got it
    file: str = ""
    revision: str = ""
    sha256: str = ""
    size: int = 0
    context: int = 0
    available: bool = False  # the coordinator has the file and can send it
