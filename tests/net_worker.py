"""A worker process for the network tests: the real protocol, with a scripted model.

Usage: python tests/net_worker.py <pairing folder> <write|hang>
"write" answers every job at once; "hang" never answers, like a device that freezes mid-job.
"""

import asyncio
import re
import sys
from pathlib import Path
from typing import Any

from toto.models.client import ChatResult, Message
from toto.net.pairing import PairingStore
from toto.net.protocol import ModelSummary, Registration
from toto.net.worker_daemon import CoordinatorClient, WorkerDaemon, http_client


class ScriptedModel:
    """Writes `NAME = '<file>'` into every file a job may change."""

    def __init__(self, hang: bool) -> None:
        self.hang = hang

    async def chat(self, messages: list[Message], **options: Any) -> ChatResult:
        if self.hang:
            await asyncio.sleep(3600)
        prompt = messages[-1]["content"]
        found = re.search(r"only change these files: (.+)", prompt)
        assert found, prompt
        files = found.group(1).split(", ")
        if len(files) == 1:
            text = f"```python\nNAME = {files[0]!r}\n```"
        else:
            text = "\n\n".join(f"{file}\n```python\nNAME = {file!r}\n```" for file in files)
        return ChatResult(text=text, tokens_in=10, tokens_out=5, seconds=0.01)


async def main(folder: str, mode: str) -> None:
    loaded = PairingStore(Path(folder), use_keyring=False).load()
    assert loaded, "pair this worker first"
    pairing, key = loaded
    registration = Registration(
        name=Path(folder).name,
        os="test",
        cpu_cores=1,
        ram_gb=1,
        gpus=[],
        roles=["coder"],
        model=ModelSummary(name="scripted", context=0),
        toto_version="test",
    )
    daemon = WorkerDaemon(registration, ScriptedModel(mode == "hang"), None, print)
    async with http_client(pairing.certificate) as http:
        await daemon.run(CoordinatorClient(pairing.url, pairing.device_id, key, http))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
